# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""主窗口：米家 APP 风格的深色卡片视图。

顶部为家庭名与房间筛选 tab，中部是设备卡片网格（列数随窗口宽度
自适应）。卡片电源钮提供快速开关：设备列表接口不含开关状态，
首次点击先经详情接口确认能力，再读取当前值取反写入，成功后
把真实状态回填到卡片；点击卡片本体打开详情对话框。
"""

import ctypes
import ctypes.wintypes as wintypes
import logging
import sys
import time
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, QPropertyAnimation, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QGraphicsOpacityEffect, QGraphicsDropShadowEffect
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import qtawesome as qta

from mihomehub.core import cache as device_cache
from mihomehub.core import icon_store
from mihomehub.core.jobs import JobExecutor, PRIORITY_CONTROL
from mihomehub.core.models import DeviceInfo, is_speaker
from mihomehub.core.device_controls import prepare_device_cards
from mihomehub.core.service import MijiaService
from mihomehub.core import name_override_store
from mihomehub.ui.device_card import DeviceCard, _CARD_DENSITY_SIZES
from mihomehub.core.settings_store import get_device_card_density
from mihomehub.ui.device_dialog import DeviceDetailDialog, GenericDeviceDialog
from mihomehub.ui.window_caption import WindowCaption, BRAND_CAPTION_HEIGHT, RESIZE_MARGIN
from mihomehub.ui.glass_button import GlassButton
from mihomehub.ui import floating_tip
from mihomehub.ui.si_theme import SiColors, themed_switch
from mihomehub.ui.room_tabs import RoomTabStrip, RoomTab, build_room_menu
from mihomehub.ui.toast import Toast, VoiceFeedback
from mihomehub.ui.tray import TrayController, TrayManagerDialog
from mihomehub.ui.voice_fab import VoiceFab, BOTTOM_RESERVED_HEIGHT
from mihomehub.ui.footer_bar import FooterBar
from mihomehub.ui.settings_dialog import SettingsDialog
from mihomehub.ui.board_manager import BoardManagerDialog
from mihomehub.ui.board_list_dialog import BoardListDialog
from mihomehub.ui.board_host import BoardHost
from mihomehub.core.boards_store import BoardStoreView
from mihomehub.ui.board_settings_page import BoardSettingsPage

logger = logging.getLogger(__name__)

_ALL_ROOMS = "全屋"
_ALL_HOMES = "全部"
_VOICE_TIMEOUT_MS = 30_000

# 外部（APP/语音）改状态后卡片靠轮询跟随；批量读一次请求
_POLL_INTERVAL_MS = 5_000
_METRICS_INTERVAL_MS = 60 * 1000
_SNAPSHOT_TTL = 150  # 两次轮询周期加 30 秒网络余量
_PRESENCE_INTERVAL_MS = 60 * 1000


def _refresh_summary(total: int, added: int, removed: int) -> str:
    """刷新结果通知文案：有增减报增减，无变化明确告知。"""
    if not added and not removed:
        return f"设备列表无变化（共 {total} 台）"
    if added and removed:
        return f"本次刷新：新增 {added} 台，移除 {removed} 台"
    if added:
        return f"本次刷新：新增 {added} 台设备"
    return f"本次刷新：移除 {removed} 台设备"

# 无边框窗口的边缘拖拽热区宽度（像素）
_RESIZE_MARGIN = RESIZE_MARGIN
_TITLE_BAR_HEIGHT = BRAND_CAPTION_HEIGHT
_GRID_SPACING = 8

# Windows 原生窗口消息与命中测试代码
_WM_NCHITTEST = 0x0084
_WM_NCLBUTTONDBLCLK = 0x00A3
_WM_SYSCOMMAND = 0x0112
_SC_MINIMIZE = 0xF020
_SC_RESTORE = 0xF120
_SC_MAXIMIZE = 0xF030
_GWL_STYLE = -16
_WS_MINIMIZEBOX = 0x00020000
_HTCLIENT = 1
_HTCAPTION = 2
_HTLEFT = 10
_HTRIGHT = 11
_HTTOP = 12
_HTTOPLEFT = 13
_HTTOPRIGHT = 14
_HTBOTTOM = 15
_HTBOTTOMLEFT = 16
_HTBOTTOMRIGHT = 17


# 外观项（背景/圆角/卡片尺寸/强调色/显示项/吸附/毛玻璃/背景图）
# 全部卡片共用：预览与保存都广播到每张卡片窗口。
# 列数/透明度/置顶/锁定/图标尺寸/设备清单仍是各卡片自己的，见上面的 _bind。
#
# 这张表是「新增一个共用外观项」的唯一登记点：设置页发出 <name>_preview
# 信号、这里补一行、WidgetsBoard 提供对应 setter 即可，不必再改
# show_board_manager 里的绑定段。
_APPEARANCE_BINDINGS: tuple[tuple[str, object], ...] = (
    ("background_preview", lambda w, c: w.set_bg(c, persist=False)),
    ("card_size_preview", lambda w, s: w.set_card_size(s, persist=False)),
    ("radius_preview", lambda w, r: w.set_radius(r, persist=False)),
    ("accent_preview", lambda w, a: w.set_accent(a, persist=False)),
    ("fields_preview", lambda w, d: w.set_field_visibility(
        room=d.get("room"), metric=d.get("metric"), status=d.get("status"))),
    ("snap_preview", lambda w, v: w.set_snap(v, persist=False)),
    ("blur_preview", lambda w, v: w.set_blur(v, persist=False)),
    ("bgimage_preview", lambda w, v: w.set_bg_image(v, persist=False)),
)


class MainWindow(QMainWindow):
    _loading_progress = Signal(int, int, str)
    _power_channel_changed = Signal(str)

    def __init__(self):
        super().__init__()
        self._init_services()
        self._init_window()
        self._init_state()
        self._init_timers()
        self._init_voice_and_theme()
        self._init_tray()
        self._init_boards()
        self._build_ui()
        self._init_finalize()

    def _init_services(self) -> None:
        """服务与后台执行器。"""
        self._service = MijiaService()
        self._jobs = JobExecutor(self)
        self._power_channel_changed.connect(self._on_power_channel_change, Qt.QueuedConnection)
        self._power_transport = self._build_power_transport()
        self._jobs.on_worker_stop(self._power_transport.close)

    def _init_window(self) -> None:
        """窗口身份与框架标志。"""
        from mihomehub import APP_NAME, resource_path
        self.setWindowIcon(QIcon(str(resource_path("mihomehub/ui/icon.png"))))
        self.setWindowTitle(APP_NAME)
        # 由 Qt 显式移除系统标题栏，避免 nativeEvent 时序变化时同时出现
        # 系统标题栏和自绘按钮。拖动/边缘命中仍通过 WM_NCHITTEST 交给系统。
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        # 默认窗口尺寸在首次显示时按真实 DPR 应用（见 showEvent）：
        # 构造期窗口未创建，DPR 读数不可靠（曾导致默认尺寸放大一圈）
        self._default_size_applied = False
        self.setMinimumSize(760, 520)

    def _init_state(self) -> None:
        """设备/卡片/筛选/加载/网络等全部运行时状态字段。"""
        self._all_devices: list[DeviceInfo] = []
        self._cards: dict[str, DeviceCard] = {}
        self._homes: list[str] = []
        self._current_home: str = ""
        self._current_room = _ALL_ROOMS
        self._settings_dialog: SettingsDialog | None = None
        # did -> 开关状态记忆；None 表示确认无开关能力。
        # 探测结论是设备的固有属性，跨家庭/房间/刷新复用；
        # 串行队列 FIFO 保证探测与开关写入的回调顺序不会互相覆盖
        self._known_power: dict[str, bool | None] = {}
        # did -> 环境读数文案（温湿度），随轮询更新、随网格重建回填
        self._metrics: dict[str, str | None] = {}
        # did -> {属性名: 原始数值}：温湿度原始值，供顶部/卡片环境展示，
        # 不能从被用户改过的副标题文案里反推
        self._climate: dict[str, dict[str, float]] = {}
        # 刷新防重入：请求在途时忽略再次点击
        self._loading_devices = False
        self._load_generation = 0
        self._load_active = False
        self._load_full_page = False
        self._load_show_footer = False
        self._load_value = 0
        self._load_pending = set()
        self._load_had_failure = False
        self._account_transition = False
        self._logged_out = True
        self._login_dialog = None
        from mihomehub.core.availability import NetworkMonitor
        self._network_monitor = NetworkMonitor(self)
        self._network_online = self._network_monitor.online
        self._reconnecting = False
        self._connection_failed = False
        # 启动自动检查更新每次进程只做一次，避免 start 被重复触发
        self._update_check_done = False
        # 轮询防重入：上一轮批量读取未返回时跳过本轮定时触发
        self._poll_in_flight = False
        # 网格重排防抖：拖动窗口会触发密集 resizeEvent，全部重建
        # 卡片代价太高，等布局稳定且列数变化时才重建
        self._grid_columns = 0
        # 托盘常驻内存优化：窗口隐藏期间不构建卡片网格（数十个
        # 卡片控件 + 样式约占 20-30MB），标记脏位、首次显示时构建
        self._grid_dirty = False
        # 隐藏无可控制功能的设备（设置开关，默认关）
        from mihomehub.core.settings_store import get_hide_no_func_devices
        self._hide_no_func = get_hide_no_func_devices()
        self._tab_device_ids: set[str] = set()
        # 产品页名称回退的异步查询防重入
        self._localize_busy = False
        # DPI 变化时恢复期望逻辑尺寸：Qt 在缩放变化后保持物理尺寸
        # （逻辑尺寸被重算），窗口会显得偏大且底部留白；这里记住
        # 用户视角的逻辑尺寸，变化后恢复，让窗口跟随元素一起缩放
        self._expected_logical: tuple[int, int] | None = None
        self._last_dpr: float | None = None

    def _init_timers(self) -> None:
        """resize 防抖、轮询、指标、在线状态四组定时器。"""
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(110)
        self._resize_timer.timeout.connect(self._on_resize_settled)
        from mihomehub.ui.schedule_controller import ScheduleController
        self._schedules = ScheduleController(self)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(_POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._on_poll_tick)
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(_METRICS_INTERVAL_MS)
        self._metrics_timer.timeout.connect(self._refresh_metrics)
        # 在线状态单独校正：设备断电重连后列表接口的 isOnline 会变，
        # 但卡片只在建列表时读一次；不轮询就会出现「灯都开了还显示离线」
        self._presence_timer = QTimer(self)
        self._presence_timer.setInterval(_PRESENCE_INTERVAL_MS)
        self._presence_timer.timeout.connect(self._refresh_presence)
        self._presence_generation = 0
        self._metrics_revision = 0
        self._presence_received = self._metrics_received = time.monotonic()
        self._presence_in_flight = False

    def _init_voice_and_theme(self) -> None:
        """右下角语音悬浮球与主题控制器。"""
        self._voice_fab = VoiceFab(self)
        self._voice_fab.submitted.connect(self._on_voice_command)

        # 主题控制器：跟随系统模式下监听系统配色变化
        from mihomehub.ui import si_theme as _si_theme_mod
        from mihomehub.ui.theme_service import ThemeController
        self._theme_ctrl = ThemeController(self)
        self._si_theme_mod = _si_theme_mod
        self._theme_ctrl.theme_changed.connect(self._on_theme_changed)
        # 托盘图标跟系统配色（任务栏底色由系统决定），独立于应用主题
        self._theme_ctrl.system_scheme_changed.connect(self._on_system_scheme_changed)

    def _init_tray(self) -> None:
        """系统托盘：左键快捷窗口，默认空需用户自主添加。"""
        self._force_quit = False
        try:
            self._tray = TrayController(
                self._service, self._jobs, self, power_transport=self._power_transport)
            from mihomehub.core.settings_store import get_minimize_to_tray
            self._tray.set_tray_visible(get_minimize_to_tray())
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[Tray] 创建失败: {e}")
            self._tray = None

    def _init_boards(self) -> None:
        """桌面卡片：常驻桌面的设备控制板，与托盘快捷窗口并列的独立入口。

        构造失败不得影响主流程（卡片是增强功能，缺失只少个面板）。
        """
        self._board_dialogs: dict[int, BoardManagerDialog] = {}
        self._board_page: BoardSettingsPage | None = None
        self._status_panel = None
        self._board_host = None
        try:
            self._board_host = BoardHost(self._service, self._jobs, self)
            self._board_host.manage_requested.connect(
                lambda bid: self.show_board_manager(page=0, board_id=bid))
            self._board_host.appearance_requested.connect(
                lambda bid: self.show_board_manager(page=1, board_id=bid))
            self._board_host.manage_devices_requested.connect(
                lambda bid: self.show_board_manager(page=0, board_id=bid))
            self._board_host.open_device_requested.connect(self._on_open_device)
            self._board_host.power_changed.connect(self._on_board_power_changed)
            self._board_host.import_room_requested.connect(self._import_room_into_board)
            self._board = self._board_host.primary()
        except Exception as e:
            logger.warning("桌面卡片创建失败: %s", e)
            self._board = None

    def _build_ui(self) -> None:
        """整窗布局：标题栏 / 顶栏 / 房间行 / 卡片滚动区 / 底栏。"""
        root = QVBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 内嵌标题栏（无边框窗口的拖动/窗口控制区） ----
        root.addWidget(self._build_title_bar())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        content = QVBoxLayout()
        content.setContentsMargins(29, 18, 29, 0)
        content.setSpacing(16)

        # ---- 顶栏：家庭切换器 + 刷新 ----
        top_bar = QHBoxLayout()
        # 家庭名是下拉切换器，多家庭账号按米家 APP 的方式隔离展示
        self._home_btn = QPushButton("我的家庭")
        self._home_btn.setObjectName("homeSwitcher")
        self._home_btn.setLayoutDirection(Qt.RightToLeft)
        self._home_btn.setIconSize(QSize(19, 19))
        self._home_btn.setAccessibleName("切换家庭")
        self._home_btn.setCursor(Qt.PointingHandCursor)
        self._home_btn.clicked.connect(self._show_home_menu)
        top_bar.addWidget(self._home_btn)
        self._board_page_btn = GlassButton()
        self._board_page_btn.setObjectName("boardPageSwitcher")
        self._board_page_btn.setIconSize(QSize(24, 24))
        self._board_page_btn.setFixedSize(38, 38)
        self._board_page_btn.setAccessibleName("桌面卡片设置")
        self._board_page_btn.setToolTip("")
        floating_tip.install(self._board_page_btn, "桌面卡片设置")
        self._board_page_btn.setCursor(Qt.PointingHandCursor)
        self._board_page_btn.clicked.connect(self.show_board_list)
        self._device_summary = QFrame()
        self._device_summary.setObjectName("deviceSummary")
        self._device_summary.installEventFilter(self)
        summary_lay = QHBoxLayout(self._device_summary)
        summary_lay.setContentsMargins(17, 9, 17, 9)
        summary_lay.setSpacing(12)
        self._count_label = QLabel()
        self._count_label.setObjectName("deviceCountLabel")
        summary_lay.addWidget(self._count_label)
        self._summary_divider = QFrame()
        self._summary_divider.setFixedSize(1, 15)
        summary_lay.addWidget(self._summary_divider, alignment=Qt.AlignVCenter)
        self._online_dot = QLabel()
        self._online_dot.setFixedSize(6, 6)
        self._online_glow = QGraphicsDropShadowEffect(self._online_dot)
        self._online_glow.setBlurRadius(10)
        self._online_glow.setOffset(0, 0)
        self._online_dot.setGraphicsEffect(self._online_glow)
        summary_lay.addWidget(self._online_dot)
        self._online_label = QLabel()
        summary_lay.addWidget(self._online_label)
        top_bar.addWidget(self._device_summary)
        top_bar.addStretch(1)
        self._more_menu = QMenu(self)
        self._more_menu.addAction("定时任务").triggered.connect(self._schedules.show_dialog)
        act_diag = self._more_menu.addAction("设备诊断报告")
        act_diag.triggered.connect(self.show_device_diagnostics)
        act_update = self._more_menu.addAction("检查更新")
        act_update.triggered.connect(self._check_update_manual)
        act_about = self._more_menu.addAction("关于 MiHomeHub")
        act_about.triggered.connect(self.show_about)
        self._more_menu.addSeparator()
        act_logout = self._more_menu.addAction("退出登录")
        act_logout.triggered.connect(self._change_account)
        self._refresh_btn = GlassButton()
        self._refresh_btn.setObjectName("refreshBtn")
        self._refresh_btn.setIconSize(QSize(24, 24))
        self._refresh_btn.setFixedSize(38, 38)
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setAccessibleName("刷新")
        self._refresh_btn.setToolTip("")
        floating_tip.install(self._refresh_btn, "刷新")
        self._refresh_btn.clicked.connect(lambda checked=False: self.load_devices(manual=True))
        self._refresh_spin = qta.Spin(self._refresh_btn, interval=16, step=6)
        self._settings_btn = GlassButton()
        self._settings_btn.setObjectName("settingsBtn")
        self._settings_btn.setIconSize(QSize(24, 24))
        self._settings_btn.setFixedSize(38, 38)
        self._settings_btn.setAccessibleName("设置")
        self._settings_btn.setToolTip("")
        floating_tip.install(self._settings_btn, "设置")
        self._settings_btn.setCursor(Qt.PointingHandCursor)
        self._settings_btn.clicked.connect(self.show_settings)
        self._more_btn = GlassButton()
        self._more_btn.setObjectName("moreBtn")
        self._more_btn.setIconSize(QSize(24, 24))
        self._more_btn.setFixedSize(38, 38)
        self._more_btn.setAccessibleName("更多")
        self._more_btn.setToolTip("")
        floating_tip.install(self._more_btn, "更多")
        self._more_btn.setCursor(Qt.PointingHandCursor)
        self._more_btn.clicked.connect(self._show_more_menu)
        btn_wrapper = QWidget()
        btn_wrapper.setStyleSheet("background: transparent;")
        btn_layout = QHBoxLayout(btn_wrapper)
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(8)
        # 桌面卡片开关放在最左（用户要求：在「桌面设置」按钮左侧）
        from mihomehub.core import board_store as _bs
        self._board_switch = themed_switch()
        self._board_switch.setAccessibleName("显示桌面卡片")
        self._board_switch.setChecked(_bs.get_enabled())
        try:
            self._board_switch.progress = 1 if _bs.get_enabled() else 0
            self._board_switch.progress_ani.fromProperty()
        except Exception:
            pass
        floating_tip.install(
            self._board_switch,
            lambda: "桌面卡片：" + ("已显示，点击隐藏"
                                   if _bs.get_enabled() else "已隐藏，点击显示"))
        self._board_switch.toggled.connect(self._on_board_switch_toggled)
        # 总开关已迁移到「桌面管理」窗口，这里不再摆放
        self._board_switch.hide()
        btn_layout.addWidget(self._board_page_btn)
        btn_layout.addWidget(self._refresh_btn)
        btn_layout.addWidget(self._settings_btn)
        btn_layout.addWidget(self._more_btn)
        top_bar.addWidget(btn_wrapper)
        content.addLayout(top_bar)

        # ---- 房间 tab 行 ----
        self._room_strip = RoomTabStrip()
        self._tab_row = self._room_strip.row
        self._tab_buttons: dict[str, RoomTab] = {}
        room_bar = QHBoxLayout()
        room_bar.setContentsMargins(0, 0, 0, 0)
        room_bar.setSpacing(12)
        room_bar.addWidget(self._room_strip, stretch=1)
        self._room_menu_btn = QPushButton()
        self._room_menu_btn.setFixedSize(40, 52)
        self._room_menu_btn.setIconSize(QSize(24, 24))
        self._room_menu_btn.setAccessibleName('房间列表与设备数量')
        self._room_menu_btn.setToolTip('房间列表与设备数量')
        self._room_menu_btn.setCursor(Qt.PointingHandCursor)
        self._room_menu_btn.clicked.connect(self._show_room_menu)
        room_bar.addWidget(self._room_menu_btn)
        room_content = QVBoxLayout()
        room_content.setContentsMargins(0, 0, 0, 0)
        room_content.setSpacing(5)  # Plus the grid's 5px top margin: 10px total.
        room_content.addLayout(room_bar)
        self._access_hint = QLabel()
        self._access_hint.setFont(QFont('Microsoft YaHei UI', 10))
        self._access_hint.setAlignment(Qt.AlignCenter)
        self._access_hint.setWordWrap(True)
        room_content.addWidget(self._access_hint)

        # ---- 卡片滚动区 ----
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll.setMinimumWidth(0)
        self._scroll.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._grid_host = QWidget()
        self._grid_host.setObjectName("gridHost")
        self._grid_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._grid_host.setMinimumWidth(0)
        # 布局只创建一次，重建网格时仅清空条目；反复替换布局会因
        # deleteLater 的延迟执行陷入死循环
        from PySide6.QtWidgets import QGridLayout, QLayout
        self._grid = QGridLayout(self._grid_host)
        self._grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        # 为卡片阴影预留左右空间，避免最右侧阴影贴边裁切。
        self._grid.setContentsMargins(20, 4, 24, 16)
        self._grid.setSpacing(_GRID_SPACING)
        # 行与行之间比列间距略大一点，避免上下两排卡片贴得太紧
        self._grid.setVerticalSpacing(_GRID_SPACING + 2)
        self._scroll.setWidget(self._grid_host)
        # 垂直滚动条显隐会改变视口宽度但不触发窗口 resizeEvent，
        # 监听视口自身尺寸变化，否则列数校验漏掉这类宽度变化
        self._scroll.viewport().installEventFilter(self)
        room_content.addWidget(self._scroll, stretch=1)
        content.addLayout(room_content, stretch=1)

        content_host = QWidget()
        content_host.setObjectName("contentHost")
        content_host.setLayout(content)
        body.addWidget(content_host, stretch=1)
        normal_content = QWidget()
        normal_content.setMinimumWidth(0)
        normal_content.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        normal_content.setLayout(body)
        self._content_stack = QStackedWidget()
        # 各页面（尤其设备网格）的 sizeHint 不应反向撑大整个内容区，
        # 否则窗口缩小时右侧会被裁掉。
        self._content_stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self._content_stack.setMinimumWidth(0)
        self._content_stack.setMinimumSize(0, 0)
        self._content_stack.addWidget(normal_content)
        from mihomehub.ui.loading_page import LoadingPage
        self._loading_page = LoadingPage()
        self._content_stack.addWidget(self._loading_page)
        # 卡片设置改为独立对话框（右上角卡片按钮唯一入口），不再内嵌页面
        self._board_page = None
        root.addWidget(self._content_stack, stretch=1)
        # 设备页从“加载页”切回来时，滚动区此时才真正显示、viewport 才有
        # 真实宽度；不重新结算列数就会沿用加载期的窄视口（1160 宽窗口
        # 只排 2 列、卡片被拉宽、右侧留白），这正是“卡片变小/间距变大”
        # 的观感来源。
        self._content_stack.currentChanged.connect(self._on_page_changed)
        self._footer = FooterBar(BOTTOM_RESERVED_HEIGHT)
        self._footer.check_requested.connect(self._check_footer_update)
        self._footer.update_requested.connect(self._open_footer_update)
        self._footer.account_requested.connect(self._change_account)
        root.addWidget(self._footer)

        container = QWidget()
        container.setLayout(root)
        self.setCentralWidget(container)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def _init_finalize(self) -> None:
        """布局收尾：状态计时器、样式重设、背景恢复、信号连接。"""
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status_hint)

        # 底部黑色状态栏已移除，提示改为内容区内部 3 秒自动消失
        self.setStatusBar(None)

        # 顶栏/标题栏固定控件的内联样式集中在此设置，主题切换时重设
        self._reapply_chrome_styles()
        # 恢复用户上次选定的统一背景色（无则为跟随主题）
        try:
            from mihomehub.core import board_store as _bs_bg
            from mihomehub.ui.si_theme import compatible_background
            self.apply_app_bg(compatible_background(self._theme_ctrl.mode(), _bs_bg.get_bg()))
        except Exception:
            logger.warning("应用自定义背景色失败", exc_info=True)
        self._network_monitor.changed.connect(self._on_network_changed)
        self._loading_progress.connect(self._on_loading_progress)
        self._load_watchdog = QTimer(self)
        self._load_watchdog.setSingleShot(True)
        self._load_watchdog.setInterval(30000)
        self._load_watchdog.timeout.connect(self._on_loading_timeout)
        self._sync_access_ui()

    def _build_power_transport(self):
        """构造开关传输层（M3a 可插拔抽象）；延迟导入避免与 service 循环依赖。

        每次实时读取宿主 self._service，保证测试/运行期替换 _service 后
        传输通道同步跟随（旧行为下界面直接调 self._service，无此耦合）。
        开关优先使用可用的本地 MQTT 通道，缺少数据时回退到云端。
        """
        from mihomehub.core.transports import build_default_transport
        transport = build_default_transport(lambda: self._service)
        # 通道切换（云轮询 <-> 本地 MQTT）时在底部状态栏告知用户当前通道
        cb = getattr(transport, "set_channel_change_callback", None)
        if cb is not None:
            cb(self._power_channel_changed.emit)
        return transport

    def _on_power_channel_change(self, name: str) -> None:
        """开关通道切换时的轻提示；不覆盖正在显示的加载/错误信息。"""
        label = "本地直连" if name == "local-mqtt" else "云端"
        try:
            if not self._load_active:
                self._footer.set_status(f"开关通道：{label}")
                self._status_timer.start(3000)
        except Exception:  # noqa: BLE001 - 诊断展示失败不影响功能
            pass

    def _begin_loading(self, full_page=False, *, show_footer=False):
        self._load_generation += 1
        self._load_active = True
        self._load_full_page = full_page
        self._load_show_footer = show_footer and not full_page
        self._load_had_failure = False
        self._load_value = 0
        self._load_pending = {'list'}
        self._poll_timer.stop()
        self._presence_timer.stop()
        self._presence_generation += 1
        self._presence_in_flight = False
        # 旧代轮询的回调会因 generation 失配直接 return、不再清标志；
        # 这里必须归零，否则刷新后全离线时 _poll_in_flight 永久为 True
        self._poll_in_flight = False
        self._metrics_timer.stop()
        self._footer.setVisible(not full_page)
        if full_page:
            self._voice_fab.collapse()
            self._voice_fab.hide()
            self._content_stack.setCurrentWidget(self._loading_page)
        self._on_loading_progress(self._load_generation, 3, '正在准备设备…')

    def _on_loading_progress(self, generation, value, text):
        if not self._load_active or generation != self._load_generation:
            return
        self._load_watchdog.start()
        self._load_value = max(self._load_value, min(100, value))
        self._loading_page.set_progress(self._load_value, text)
        if not self._load_show_footer:
            self._footer.set_progress(None)
            self._footer.set_status('')
        else:
            self._footer.set_progress(self._load_value, text)

    def _prepare_loading_states(self):
        if self._load_active:
            self._load_pending = {'power', 'metrics'}
            self._on_loading_progress(self._load_generation, 80, '正在读取设备状态…')

    def _load_task_done(self, task, *, generation=None, failed=False):
        if (not self._load_active or task not in self._load_pending
                or (generation is not None and generation != self._load_generation)):
            return
        self._load_pending.remove(task)
        self._load_had_failure |= failed
        if self._load_pending:
            self._on_loading_progress(self._load_generation, 90, '正在同步设备读数…')
        else:
            self._finish_loading()

    def _finish_loading(self, success=True):
        if not self._load_active:
            return
        if success:
            self._on_loading_progress(self._load_generation, 100, '设备已就绪')
        self._load_active = False
        self._load_watchdog.stop()
        self._set_refresh_busy(False)
        self._load_generation += 1
        # 加载期间在途的轮询（ticket 为旧 generation）回调会失配返回，
        # 不复位会让下一次轮询永远被挡在 _poll_in_flight 守卫外
        self._poll_in_flight = False
        self._load_pending.clear()
        self._content_stack.setCurrentIndex(0)
        self._footer.show()
        self._footer.set_progress(None)
        self._clear_status_hint()
        self._update_voice_fab()
        if success and self._access_state() == 'ready':
            self._poll_timer.start()
            self._presence_timer.start()
            self._metrics_timer.start()
        if success and self._load_had_failure:
            self._show_status('设备已载入，部分状态暂未读取', 5000)

    def _on_loading_timeout(self):
        self._invalidate_snapshot()
        if self._reconnecting:
            self._connection_failed = True
            self._sync_access_ui()
        self._show_status('刷新超时，请检查网络后重试。', 8000)

    def _accept_device_list(self, generation, result=None, error=None):
        if not self._load_active or generation != self._load_generation:
            return
        if error is not None:
            self._on_load_error(error)
        else:
            self._on_devices_loaded(result)

    def _access_state(self):
        if not self._network_online:
            return 'offline'
        if self._logged_out:
            return 'signed_out'
        if self._reconnecting:
            return 'unavailable' if self._connection_failed else 'loading'
        return 'ready'

    def _sync_access_ui(self):
        from mihomehub.core.availability import MESSAGES
        state = self._access_state()
        ready = state == 'ready'
        hint = MESSAGES.get(state, '')
        self._access_hint.setText(hint)
        self._access_hint.setVisible(bool(hint))
        self._access_hint.setStyleSheet(
            f'color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 10pt;')
        self._access_hint.setSizePolicy(QSizePolicy.Expanding,
            QSizePolicy.Preferred if ready else QSizePolicy.Expanding)
        self._scroll.setVisible(ready)
        self._home_btn.setVisible(ready)
        self._device_summary.setVisible(ready)
        self._room_strip.setVisible(ready)
        self._room_menu_btn.setVisible(ready)
        self._service.set_control_access(MESSAGES.get(state, ''))
        self._update_voice_fab()
        if self._tray is not None:
            self._tray.set_access_state(state)
        if not ready:
            self._finish_loading(success=False)
            self._poll_timer.stop()
            self._presence_timer.stop()
            self._metrics_timer.stop()

    def _on_network_changed(self, online):
        self._network_online = online
        if not online:
            self._presence_generation += 1
            self._load_generation += 1
            self._apply_presence({})
        if online and not self._logged_out:
            self._reconnecting = True
            self._connection_failed = False
            self._known_power.clear()
            self._metrics.clear()
        self._sync_access_ui()
        if online:
            if self._logged_out:
                self.start()
            else:
                self.load_devices()

    # ---------- 主题 ----------

    def _reapply_chrome_styles(self) -> None:
        """主题相关的固定控件内联样式：主题切换时整体重设。

        卡片网格、托盘行、工作台等可重建结构由 _on_theme_changed
        走各自的重建入口；这里只管不重建的框架件。
        """
        self._title_bar.retheme()
        self._loading_page.retheme()
        self._footer.retheme()
        self._count_label.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 10.2pt;")
        self._summary_divider.setStyleSheet(
            f"background: {SiColors.LINE}; border: none;")
        self._online_label.setStyleSheet(
            f"color: {SiColors.INFO_TEXT}; background: transparent; font-size: 10.2pt;")
        self._style_device_summary()
        self._online_dot.setStyleSheet(
            f"background: {SiColors.ONLINE}; border: none; border-radius: 3px;")
        glow_color = QColor(SiColors.ONLINE)
        glow_color.setAlpha(140)
        self._online_glow.setColor(glow_color)
        self._style_popup_menu(self._more_menu)
        self._more_btn.setIcon(qta.icon('ph.dots-three-bold', color=SiColors.TEXT_SECONDARY))
        self._settings_btn.setIcon(qta.icon('ph.gear-light', color=SiColors.TEXT_SECONDARY))
        self._home_btn.setIcon(qta.icon('mdi.chevron-down', color=SiColors.TEXT_SECONDARY))
        self._board_page_btn.setIcon(
            qta.icon('ph.squares-four-light', color=SiColors.TEXT_SECONDARY))
        self._room_menu_btn.setIcon(qta.icon('mdi.menu', color=SiColors.TEXT_SECONDARY))
        self._room_menu_btn.setStyleSheet('QPushButton { background: transparent; border: none; }')
        for button in (self._refresh_btn, self._settings_btn, self._more_btn, self._board_page_btn):
            button.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; border-radius: 8px; }}"
                f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        self._update_refresh_icon()

    def _style_device_summary(self) -> None:
        # Qt stylesheet radii require integer pixels; a half-pixel radius at
        # odd heights can leave this frame square after a font/layout change.
        radius = max(1, self._device_summary.height() // 2)
        self._device_summary.setStyleSheet(
            f"QFrame#deviceSummary {{ background: {SiColors.SURFACE};"
            f" border: 1px solid {SiColors.LINE}; border-radius: {radius}px; }}")

    def _update_refresh_icon(self) -> None:
        options = dict(color=SiColors.TEXT_SECONDARY, color_disabled=SiColors.TEXT_SECONDARY)
        if self._loading_devices:
            options["animation"] = self._refresh_spin
        self._refresh_btn.setIcon(qta.icon('ph.arrow-clockwise-light', **options))

    def _set_refresh_busy(self, busy: bool) -> None:
        self._loading_devices = busy
        self._refresh_btn.setEnabled(not busy)
        self._refresh_btn.setAccessibleName("正在刷新…" if busy else "刷新设备")
        if busy:
            self._refresh_spin.start()
        else:
            self._refresh_spin.stop()
        self._update_refresh_icon()

    def apply_theme_mode(self, mode: str) -> None:
        self._theme_ctrl.set_mode(mode)

    def apply_theme_color(self, color: str) -> None:
        self._theme_ctrl.set_accent(color)

    def apply_app_bg(self, color, *, mode=None, accent=None) -> None:
        """底色、明暗与可选的强调色一起提交，预览期间不读取旧配置。"""
        from mihomehub.ui import si_theme
        si_theme.set_window_bg_override(color)
        if self._board is not None:
            try:
                # 下面的主题广播统一刷新桌面卡片。
                self._board.set_bg(color, persist=False, refresh=False)
            except Exception:
                logger.warning("卡片底色预览失败", exc_info=True)
        self._theme_ctrl.set_mode(mode or self._theme_ctrl.mode(), accent)

    def preview_density(self, density: str) -> None:
        """设置页「主界面分布」实时预览：落档位并复用现有卡片重排。

        _relayout_grid 在设备集合未变时只调整列数与卡片固定尺寸、
        不销毁重建卡片，配合 resizeEvent 重新省略号截断，切换档位
        即时生效且开销极小。
        """
        from mihomehub.core import settings_store
        settings_store.set_device_card_density(density)
        self._relayout_grid()

    def _on_system_scheme_changed(self, scheme: str) -> None:
        """系统深浅色变化：托盘图标跟随任务栏底色，与应用主题无关。"""
        if self._tray is not None:
            self._tray.apply_system_icon_theme(scheme)

    def _on_theme_changed(self, theme: str) -> None:
        """保留网格与房间选择。主题变化不需要重新探测设备。"""
        self._reapply_chrome_styles()
        for tab in self._tab_buttons.values():
            tab.update()
        for card in self._cards.values():
            card.retheme()
        self._update_count_label()
        self._voice_fab.retheme()
        board = getattr(self, "_board", None)
        if board is not None:
            try:
                board.retheme()
            except Exception:
                logger.warning("卡片主题刷新失败", exc_info=True)
        if self._tray is not None:
            # 托盘快捷窗口整窗重建后，立刻回填设备/开关/读数；
            # 若重建前窗口正显示，set_devices 会自动重新呼出
            self._tray.retheme()
            self._update_tray_devices()
            self._push_tray_metrics()
        # 所有打开中的顶层窗（设置页、详情窗、托盘/卡片管理窗、桌面列表窗等）
        # 统一探测 retheme 方法：手工白名单会漏掉新增窗口导致主题冻结，
        # 鸭子类型探测从架构上消灭「漏刷」类缺陷（board_manager 的 retheme
        # 曾定义完整却无人调用，管理窗颜色停留旧主题）。
        from PySide6.QtWidgets import QApplication
        for w in QApplication.topLevelWidgets():
            if w is not board and w.isVisible() and callable(getattr(w, "retheme", None)):
                try:
                    w.retheme()
                except Exception:
                    logger.warning("顶层窗口主题刷新失败", exc_info=True)
        self._sync_access_ui()

    # ---------- 内嵌标题栏与窗口操作 ----------

    def _build_title_bar(self) -> QWidget:
        bar = WindowCaption(self, show_tooltips=False, brand=True)
        self._title_bar = bar
        self._max_btn = bar.maximize_button
        bar.installEventFilter(self)
        return bar

    def _toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._max_btn.setText("\uE923" if self.isMaximized() else "\uE922")

    # ---------- 原生窗口行为（Windows 消息拦截） ----------
    #
    # Qt 管理无边框客户区；WM_NCHITTEST 负责拖动与边缘缩放命中。

    def nativeEvent(self, eventType, message):  # noqa: N802 (Qt 命名约定)
        if sys.platform == "win32" and eventType == "windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            # FramelessWindowHint 的客户区与最大化边界交给 Qt 平台插件，
            # 不再叠加一套 WM_NCCALCSIZE 补偿，以免产生黑边或双标题栏。
            if msg.message == _WM_NCHITTEST:
                return True, self._hit_test(msg.lParam)
            if msg.message == _WM_NCLBUTTONDBLCLK and msg.wParam == _HTCAPTION:
                # 无边框窗口不依赖默认标题栏行为，显式切换 Qt 窗口状态。
                self._toggle_maximized()
                return True, 0
            if msg.message == _WM_SYSCOMMAND:
                # 无边框窗口没有系统标题栏，但任务栏按钮仍会发
                # SC_MINIMIZE / SC_RESTORE。默认 DefWindowProc 在缺少
                # WS_MINIMIZEBOX 时直接忽略，表现为「任务栏点一下没反应」。
                # 这里显式处理，让任务栏图标可以最小化/还原。
                cmd = msg.wParam & 0xFFF0
                if cmd == _SC_MINIMIZE:
                    from PySide6.QtCore import QTimer as _QTimer
                    _QTimer.singleShot(0, self._minimize_from_taskbar)
                    return True, 0
                if cmd == _SC_RESTORE:
                    from PySide6.QtCore import QTimer as _QTimer
                    _QTimer.singleShot(0, self._restore_from_taskbar)
                    return True, 0
        return False, 0

    def _minimize_from_taskbar(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMaximized)
        self.showMinimized()

    def _restore_from_taskbar(self) -> None:
        # 任务栏反复点击时 SC_RESTORE 可能重复到达：短时间内只处理一次，
        # 否则窗口会“闪一下又自己消失”。
        import time as _time
        now = _time.monotonic()
        if now - getattr(self, "_last_restore_ts", 0.0) < 0.35:
            return
        self._last_restore_ts = now
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        geom = self.geometry()
        self.showNormal()
        if not self.geometry() == geom and not self.isMaximized():
            self.setGeometry(geom)
        self.raise_()
        self.activateWindow()

    def _hit_test(self, lParam: int) -> int:
        """把鼠标位置翻译成系统命中代码：边缘缩放 / 标题栏拖动 / 客户区。"""
        # lParam 低/高 16 位分别是屏幕坐标 x/y（有符号，多显示器可为负）
        x = ctypes.c_short(lParam & 0xFFFF).value
        y = ctypes.c_short((lParam >> 16) & 0xFFFF).value
        pt = wintypes.POINT(x, y)
        hwnd = int(self.winId())
        ctypes.windll.user32.ScreenToClient(hwnd, ctypes.byref(pt))
        # ScreenToClient 返回物理像素，Qt 的尺寸是逻辑像素，需先统一
        dpr = self.devicePixelRatioF() or 1.0
        cx, cy = pt.x / dpr, pt.y / dpr

        if not self.isMaximized():
            m = _RESIZE_MARGIN
            on_left = cx <= m
            on_right = cx >= self.width() - m
            on_top = cy <= m
            on_bottom = cy >= self.height() - m
            if on_top and on_left:
                return _HTTOPLEFT
            if on_top and on_right:
                return _HTTOPRIGHT
            if on_bottom and on_left:
                return _HTBOTTOMLEFT
            if on_bottom and on_right:
                return _HTBOTTOMRIGHT
            if on_left:
                return _HTLEFT
            if on_right:
                return _HTRIGHT
            if on_top:
                return _HTTOP
            if on_bottom:
                return _HTBOTTOM

        # 标题栏区域交给系统（拖动/双击最大化）；窗口控制钮保持 HTCLIENT
        if cy <= _TITLE_BAR_HEIGHT:
            child = self.childAt(int(cx), int(cy))
            if not isinstance(child, QPushButton):
                return _HTCAPTION
        return _HTCLIENT

    # ---------- 启动与数据加载 ----------

    def _show_status(self, text: str, timeout_ms: int = 3000) -> None:
        self._footer.set_status('' if self._load_active and not self._load_show_footer else text)
        self._status_timer.stop()
        if timeout_ms > 0:
            self._status_timer.start(timeout_ms)

    def _clear_status_hint(self) -> None:
        self._footer.set_status('')

    def _check_footer_update(self):
        from mihomehub.ui.update_flow import check_update
        check_update(self, manual=True)

    def _on_update_available(self, info):
        self._footer.set_release(info)

    def _open_footer_update(self):
        info = self._footer._release
        if info is not None:
            from mihomehub.ui.update_flow import prompt_new_version
            prompt_new_version(self, info)

    def start(self) -> None:
        """应用入口第一步：校验登录态，决定拉列表还是弹扫码窗。"""
        if not self._network_online:
            self._sync_access_ui()
            return
        self._show_status("正在检查登录状态…")
        self._jobs.submit(
            self._service.login_status,
            on_success=self._after_login_check,
            # login_status 内部已兜底返回 False；这里只拦「根本没法问」的
            # 意外异常，同样按未登录处理，绝不让启动检查无声卡死
            on_error=lambda exc: (
                logger.warning("登录状态检查失败: %s", exc),
                self._after_login_check(False),
            ),
        )
        self._maybe_check_update()

    def _maybe_check_update(self) -> None:
        """按设置在启动时后台检查一次 GitHub 新版本。

        延迟数秒发起：错开设备列表加载与可能的扫码弹窗，避免多个
        对话框同时抢占；静默启动（托盘常驻）也要查，发现新版时
        对话框独立居中显示。
        """
        if self._update_check_done:
            return
        self._update_check_done = True
        from mihomehub.core.settings_store import get_check_update_enabled
        from mihomehub.core.update_checker import LATEST_API
        if not get_check_update_enabled() or not LATEST_API:
            return
        from PySide6.QtCore import QTimer

        def _run() -> None:
            from mihomehub.ui.update_flow import check_update
            if get_check_update_enabled() and self._network_online:
                check_update(self, manual=False)

        QTimer.singleShot(3000, self, _run)

    def _check_update_manual(self) -> None:
        from mihomehub.ui.update_flow import check_update
        check_update(self, manual=True)

    def _after_login_check(self, logged_in: bool) -> None:
        if logged_in:
            from mihomehub.core import account_store
            try:
                account_store.activate(self._service.account_id())
            except OSError as error:
                self._show_status(f'无法读取账号配置：{error}', 5000)
                return
            self._logged_out = False
            self._sync_access_ui()
            self._footer.set_logged_in(True)
            self._startup_load()
            # 登出时卡片被清空/隐藏，重新登录后按设置恢复
            self._apply_board_enabled()
            return
        self._logged_out = True
        self._sync_access_ui()
        self._footer.set_logged_in(False)
        self._clear_status_hint()
        self._login_account()

    def _startup_load(self) -> None:
        """启动先确认实时列表，磁盘快照不作为在线或开关状态依据。"""
        self.load_devices(full_page=True)

    def _login_account(self):
        from mihomehub.ui.login_dialog import LoginDialog
        if not self._network_online:
            self._sync_access_ui()
            return
        if self._login_dialog is not None:
            self._login_dialog.raise_()
            self._login_dialog.activateWindow()
            return
        dialog = self._login_dialog = LoginDialog(self._service, self._jobs, self)
        try:
            if dialog.exec_and_wait() == LoginDialog.Accepted:
                self._after_login_check(True)
        finally:
            self._login_dialog = None

    def _change_account(self):
        if self._account_transition:
            return
        if self._logged_out:
            self._login_account()
            return
        self._finish_loading(success=False)
        self._account_transition = True
        self._poll_timer.stop()
        self._presence_timer.stop()
        self._metrics_timer.stop()
        self._resize_timer.stop()
        self._voice_fab.collapse()
        self._voice_fab.hide()
        for window in list(getattr(self, '_camera_windows', {}).values()):
            window.setWindowOpacity(0)
            window.close()
        # 泛用设备控制窗同样持有已登出设备的句柄：不关则重登后仍可
        # 对旧设备发指令（与相机窗同因同修）
        for window in list(getattr(self, '_generic_windows', {}).values()):
            window.setWindowOpacity(0)
            window.close()
        # 诊断报告是独立非模态窗，退出登录后旧设备已失效，必须一并关掉，
        # 否则重新登录后仍可对已登出的设备发起“生成报告”
        diag = getattr(self, '_diagnostic_window', None)
        if diag is not None and shiboken6.isValid(diag):
            diag.close()
            self._diagnostic_window = None
        if self._tray is not None:
            self._tray.hide_quick()
            self._tray.set_tray_visible(False)
        self.centralWidget().setEnabled(False)
        self._show_status('正在退出账号…', 0)
        self._jobs.cancel_pending()
        def logout():
            self._power_transport.close()
            self._service.logout()

        self._jobs.submit(logout,
            on_success=lambda _: self._account_signed_out(),
            on_error=self._account_change_failed)

    def _resume_account_ui(self):
        self._account_transition = False
        self.centralWidget().setEnabled(True)
        if self._tray is not None:
            from mihomehub.core.settings_store import get_minimize_to_tray
            self._tray.set_tray_visible(get_minimize_to_tray())

    def _account_change_failed(self, error):
        self._resume_account_ui()
        self._set_refresh_busy(False)
        self._poll_in_flight = False
        self._poll_timer.start()
        self._presence_timer.start()
        self._metrics_timer.start()
        self._update_voice_fab()
        self._show_status(f'退出账号失败：{error}', 5000)

    def _account_signed_out(self):
        self._schedules.timer.stop()
        self._logged_out = True
        self._all_devices = []
        self._presence_generation += 1
        self._load_generation += 1
        self._climate.clear()
        self._known_power.clear()
        self._metrics.clear()
        self._push_tray_metrics()
        if self._board_host is not None:
            for window in self._board_host.instances():
                window.set_devices([], {})
                window.hide()
        self._homes = [_ALL_HOMES]
        self._current_home = _ALL_HOMES
        self._current_room = _ALL_ROOMS
        self._home_btn.setText(_ALL_HOMES)
        self._poll_in_flight = False
        # 登出会 cancel_pending()，在途的在线校正回调被丢弃、永远不会
        # 复位标志；不在这里清掉，重新登录后在线状态就不再刷新
        self._presence_in_flight = False
        self._localize_busy = False
        # 登出后卡片上的设备已全部失效，必须立刻收起；下次登录
        # _apply_board_enabled 会按设置恢复，不能让空卡片留在桌面。
        if getattr(self, "_board", None) is not None:
            self._board.hide()
        self._set_refresh_busy(False)
        self._rebuild_tabs()
        self._rebuild_grid()
        self._update_count_label()
        if self._tray is not None:
            self._tray.retheme()
            self._tray.set_devices([], {})
        board = getattr(self, "_board", None)
        if board is not None:
            try:
                board.set_devices([], {})
                board.hide()
            except Exception:
                logger.warning("登出清理卡片失败", exc_info=True)
        self._footer.set_logged_in(False)
        self._sync_access_ui()
        self._clear_status_hint()
        self._resume_account_ui()

    def load_devices(self, checked=False, *, full_page=False, manual=False) -> None:
        if not self._network_online:
            self._sync_access_ui()
            return
        if self._logged_out:
            self._login_account()
            return
        if self._loading_devices:
            return
        self._begin_loading(full_page=full_page, show_footer=manual)
        self._set_refresh_busy(True)
        self._show_status("正在获取设备列表…", 0)
        generation = self._load_generation
        progress = lambda value, text: self._loading_progress.emit(generation, value, text)
        self._jobs.submit(
            lambda: self._service.list_devices(progress=progress),
            on_success=lambda result: self._accept_device_list(generation, result=result),
            on_error=lambda error: self._accept_device_list(generation, error=error),
            priority=0,
        )

    def _on_devices_loaded(self, devices: list[DeviceInfo]) -> None:
        show_summary = not (self._load_active and self._load_full_page)
        self._reconnecting = False
        self._connection_failed = False
        if self._network_online and not self._logged_out:
            if not self._load_active:
                self._poll_timer.start()
                self._presence_timer.start()
                self._metrics_timer.start()
            self._service.set_control_access()
        # 对比要在替换前做：added/removed 以旧列表为基准
        added, removed = self._diff_devices(devices)
        self._prepare_loading_states()
        self._apply_devices(devices)
        self._schedules.start()
        device_cache.save(devices, self._known_power, self._metrics)
        self._set_refresh_busy(False)
        self._status_timer.stop()
        self._clear_status_hint()
        if show_summary and (self._all_devices or added or removed):
            Toast.info(self, _refresh_summary(len(devices), added, removed))

    def _diff_devices(self, devices: list[DeviceInfo]) -> tuple[int, int]:
        old = {d.did for d in self._all_devices}
        new = {d.did for d in devices}
        return len(new - old), len(old - new)

    def _apply_devices(self, devices: list[DeviceInfo]) -> None:
        self._known_power.clear()
        self._metrics.clear()
        self._climate.clear()
        online = {d.did for d in devices if d.online}
        for did, dialog in list(getattr(self, "_generic_windows", {}).items()):
            if did not in online:
                dialog.reject()
        self._push_tray_metrics()
        prepare_device_cards(devices)
        from mihomehub.core.device_controls import prune_tray_selection, supports_card_power
        prune_tray_selection(devices)
        for device in devices:
            if not supports_card_power(device) or not device.online:
                self._known_power[device.did] = None
        self._all_devices = devices
        self._presence_received = time.monotonic()
        if getattr(self, "_board_page", None) is not None:
            self._board_page.update_devices(devices)
        self._apply_custom_names()
        homes = sorted(
            {d.home_name for d in devices},
            key=lambda h: (h == "未知", h),
        )
        self._homes = [_ALL_HOMES] + homes
        if self._current_home not in self._homes:
            self._current_home = self._homes[0] if self._homes else _ALL_HOMES
        self._current_room = _ALL_ROOMS
        self._home_btn.setText(self._current_home)
        self._rebuild_tabs()
        self._rebuild_grid()
        self._update_count_label()
        self._refresh_power_states(force=False)
        # Classify live power capabilities first; then read sensor values only
        # for the remaining devices. Otherwise a cold refresh queries every
        # switch/split channel's incidental properties as well.
        if not (self._load_active and 'power' in self._load_pending):
            self._refresh_metrics()
        self._update_voice_fab()
        self._update_tray_devices()
        self._update_board_devices()
        self._apply_board_enabled()
        self._load_card_icons()
        self._sync_access_ui()

    # ---------- 设备图标 ----------

    def _load_card_icons(self) -> None:
        """增量拉取设备图标：只对缓存里没有的型号调接口。

        已下载图片的卡片回填由 _rebuild_grid 负责（建卡即查本地文件），
        本方法只处理缺失部分：拉 URL、缺图下发下载；图标 URL 与图片
        都落本地缓存（见 icon_store），设备列表不变时不会重复调接口。
        """
        if not self._network_online or self._logged_out:
            return
        models = sorted({d.model for d in self._all_devices if d.model})
        if not models:
            return
        # One model per task lets a manual refresh run between network lookups.
        for model in models:
            if icon_store.icon_path(model).is_file():
                continue
            self._jobs.submit(
                lambda m=model: self._service.icon_urls([m]),
                on_success=self._on_icons_ready,
                priority=20,
            )

    def _on_icons_ready(self, urls: dict[str, str | None]) -> None:
        """图标 URL 就绪：缺图的下发后台下载，下载完成回填当前可见卡片。"""
        for model, url in urls.items():
            if not url:
                continue
            if icon_store.icon_path(model).is_file():
                continue
            self._jobs.submit(
                lambda m=model, u=url: self._service.icon_file(m, u),
                on_success=lambda p, m=model: self._apply_card_icon(m, str(p))
                if p else None,
                priority=20,
            )

    def _apply_card_icon(self, model: str, path: str) -> None:
        """同一型号的所有卡片共用一份图标图片。"""
        if not path:
            return
        for card in self._cards.values():
            if card.device.model == model:
                card.set_icon(Path(path))
        board = getattr(self, "_board", None)
        if board is not None:
            try:
                board.set_device_icon(model, Path(path))
            except Exception:
                logger.debug("同步卡片图标失败", exc_info=True)

    def _apply_custom_names(self) -> None:
        """用本地自定义名称覆盖设备显示名。

        顺手把云端原始名留一份到 cloud_name：用户恢复默认时直接取回，
        不必等下次刷新设备列表。
        """
        from mihomehub.core.models import display_name_from

        overrides = name_override_store.load_all()
        for device in self._all_devices:
            # cloud_name 可能是 "Xiaomi_FA8A" 这类纯英文内部名，而 name
            # 已被缓存/产品页汉化；优先保留含中文的候选，避免旧缓存
            # 把界面重新打回英文。
            device.cloud_name = display_name_from(device.cloud_name, device.name)
            device.name = overrides.get(device.did) or device.cloud_name

    def _maybe_localize_names(self) -> None:
        """未改名英文设备用中文名替换显示名（两个来源按序兜底）。

        ① spec 缓存里的产品名（多数设备有，零网络开销）；
        ② miot-spec 产品页（/p/<model>）的中文商品名——无公开 spec
          的设备（如仅蓝牙类）只有这里有，经后台线程抓取并缓存
          （含“确认无中文名”的结果，不重复查询）。
        改名设备与中文名设备不受影响；spec 产品名相同的设备
        （同型号多台）追加 did 尾号以区分。
        """
        if not self._all_devices:
            return
        try:
            overrides = name_override_store.load_all()
            # 用户改过名的设备（即便改成了英文）不参与自动汉化，
            # 否则会和详情页显示的名字不一致
            ascii_devices = [d for d in self._all_devices
                             if d.name.isascii() and d.model
                             and d.did not in overrides]
            if not ascii_devices:
                return
            names_now = {d.did: d.name for d in ascii_devices}
            replacements = self._service.localized_product_names(
                list(names_now), names_now)
            # 同一型号可能有多台设备：必须映射回全部 did，否则只替换最后一台，
            # 其余同型号设备仍显示英文名
            model_to_dids: dict[str, list[str]] = {}
            for d in ascii_devices:
                model_to_dids.setdefault(d.model, []).append(d.did)
            models = sorted(model_to_dids)
            if models:
                # 产品页名称按型号缓存，需映射回 did 再并入替换表
                for model, product_name in self._service.cached_product_page_names(models).items():
                    for did in model_to_dids.get(model, ()):
                        replacements[did] = product_name
        except Exception:
            logger.exception("本地化设备名失败")
            return
        if replacements:
            if self._apply_display_names(replacements):
                return  # 已重建并同步托盘
        # 仍有未解析的型号 → 提交一次后台查询（防重入）
        pending = sorted({d.model for d in ascii_devices
                          if not self._service.has_product_page_name(d.model)})
        if pending and not self._localize_busy:
            self._localize_busy = True
            remaining = set(pending)
            def completed(model, error=None):
                remaining.discard(model)
                if error is not None:
                    logger.warning('产品页名称查询失败: %s', error)
                if not remaining:
                    self._on_product_names_fetched()
            for model in pending:
                self._jobs.submit(
                    lambda m=model: self._service.product_page_name(m),
                    on_success=lambda _, m=model: completed(m),
                    on_error=lambda error, m=model: completed(m, error),
                    priority=20,
                )

    def _apply_display_names(self, replacements: dict[str, str]) -> bool:
        """把替换名写入设备对象并重建展示；返回是否有实际变化。"""
        from mihomehub.core.models import humanize_device_name

        changed = False
        for d in self._all_devices:
            new_name = humanize_device_name(replacements.get(d.did) or "")
            if new_name and new_name != d.name:
                d.name = new_name
                changed = True
        if not changed:
            return False
        # 同型号多台替换后同名：追加 did 尾号区分（如 ·468）
        by_name: dict[str, int] = {}
        for d in self._all_devices:
            by_name[d.name] = by_name.get(d.name, 0) + 1
        for d in self._all_devices:
            if by_name.get(d.name, 0) > 1 and d.did in replacements:
                d.name = f"{d.name}·{d.did[-3:]}"
        self._rebuild_grid()
        self._update_count_label()
        self._update_tray_devices()
        # 卡片是常驻面板，汉化完成后必须同步重建，否则首帧停留在英文原名，
        # 要等用户拖动宽度触发 rebuild 才变中文（用户实测反馈的 bug）
        self._update_board_devices()
        self._refresh_open_panel_titles()
        return True

    def _refresh_open_panel_titles(self) -> None:
        """设备名本地化后，同步已打开的详情面板标题。

        详情面板在打开瞬间拿的是设备对象快照；产品页中文名是异步获取的，
        若用户在汉化完成前打开面板，标题会停留在英文旧名。本地化落定后
        主动刷新所有已打开的通用详情面板标题，保证与卡片一致。
        """
        windows = getattr(self, '_generic_windows', None) or {}
        for dialog in list(windows.values()):
            if not shiboken6.isValid(dialog):
                continue
            panel = getattr(dialog, 'panel', None)
            if panel is None or not shiboken6.isValid(panel):
                continue
            try:
                panel._apply_display_name()
            except Exception:
                logger.exception("刷新详情面板标题失败")

    def _on_product_names_fetched(self) -> None:
        self._localize_busy = False
        self._maybe_localize_names()

    def _on_product_names_failed(self, error: Exception) -> None:
        # service 层已把查询失败按「无中文名」缓存（避免反复重试堵队列），
        # 这里只会收到罕见意外；记录后等下次轮询再走完整流程
        self._localize_busy = False
        logger.warning("产品页名称查询失败: %s", error)

    def _update_tray_devices(self) -> None:
        if self._tray is not None:
            self._tray.set_devices(self._displayed_devices(), self._known_power)

    def _show_more_menu(self) -> None:
        """在更多按钮左下方弹出菜单，右边缘与按钮右边缘对齐。"""
        self._refresh_board_menu_items()
        self._more_menu.adjustSize()
        pos = self._more_btn.mapToGlobal(self._more_btn.rect().bottomRight())
        menu_w = self._more_menu.sizeHint().width()
        self._more_menu.exec(QPoint(pos.x() - menu_w, pos.y() + 8))

    # ---------- 桌面卡片 ----------

    def _wire_board_page(self) -> None:
        page = self._board_page
        if page is None:
            return
        page.back_requested.connect(lambda: self._content_stack.setCurrentIndex(0))
        page.content_changed.connect(self._on_board_content_changed)
        page.enable_changed.connect(self._on_board_enable_changed)
        page.opacity_changed.connect(self._on_board_opacity_preview)
        page.columns_changed.connect(self._on_board_columns_preview)
        page.background_changed.connect(self._on_board_background_preview)
        page.topmost_changed.connect(self._on_board_topmost_preview)
        page.locked_changed.connect(self._on_board_lock_preview)
        page.card_size_changed.connect(self._on_board_card_size_preview)
        page.radius_changed.connect(self._on_board_radius_preview)
        page.accent_changed.connect(self._on_board_accent_preview)
        page.snap_changed.connect(self._on_board_snap_preview)
        page.blur_changed.connect(self._on_board_blur_preview)
        page.bgimage_changed.connect(self._on_board_bgimage_preview)
        page.icon_size_changed.connect(self._on_board_icon_size_preview)

    def _on_board_content_changed(self) -> None:
        self._update_board_devices()
        if getattr(self, "_board", None) is not None:
            self._board.set_devices(self._all_devices, self._known_power)
        self._refresh_board_menu_items()

    def _on_board_enable_changed(self, enabled: bool) -> None:
        if getattr(self, "_board", None) is None:
            return
        if enabled:
            self.show_board(force=True, raise_to_front=False)
        else:
            self.hide_board()
        self._refresh_board_menu_items()

    def _update_board_devices(self) -> None:
        """设备列表 / 开关状态变化后同步桌面卡片。

        卡片用全量列表而非当前房间筛选后的列表：它是常驻面板，
        不该随主界面的房间切换而增删卡片。
        """
        host = getattr(self, "_board_host", None)
        try:
            if host is not None:
                host.set_devices(self._all_devices, self._known_power, self._metrics)
            elif getattr(self, "_board", None) is not None:
                self._board.set_devices(self._all_devices, self._known_power)
                self._board.set_metrics(self._metrics)
        except Exception:
            logger.warning("同步卡片设备失败", exc_info=True)

    def show_board(self, *, force: bool = False, raise_to_front: bool = False) -> None:
        """显示已启用的桌面卡片（所有板）。force=True 表示用户主动打开。"""
        host = getattr(self, "_board_host", None)
        if host is None:
            b = getattr(self, "_board", None)
            if b is None:
                return
            from mihomehub.core import board_store
            if force:
                board_store.set_enabled(True)
                b._hidden_by_user = False
            if board_store.get_enabled() and not getattr(b, "_hidden_by_user", False):
                b.show(); b.apply_z_order()
                if raise_to_front:
                    b.raise_board()
            return
        from mihomehub.core import board_store
        if force:
            board_store.set_enabled(True)
            for w in host.instances():
                w._hidden_by_user = False
        host.apply_visibility()
        if raise_to_front:
            p = host.primary()
            if p is not None:
                try:
                    p.raise_board()
                except Exception:
                    pass

    def hide_board(self) -> None:
        """隐藏全部卡片（总开关关闭）。"""
        host = getattr(self, "_board_host", None)
        from mihomehub.core import board_store
        if host is None:
            b = getattr(self, "_board", None)
            board_store.set_enabled(False)
            if b is not None:
                b.hide_by_user()
            return
        board_store.set_enabled(False)
        host.apply_visibility()

    def toggle_board_visible(self) -> None:
        """托盘/菜单「显示/隐藏桌面卡片」总开关。"""
        host = getattr(self, "_board_host", None)
        from mihomehub.core import board_store
        if host is None:
            b = getattr(self, "_board", None)
            if b is None:
                return
            shown = (b.isVisible() and not getattr(b, "_hidden_by_user", False)
                     and board_store.get_enabled())
            if shown:
                board_store.set_enabled(False); b.hide_by_user()
            else:
                board_store.set_enabled(True); b._hidden_by_user = False; b.show()
            self._refresh_board_menu_items()
            return
        board_store.set_enabled(not board_store.get_enabled())
        host.apply_visibility()
        self._refresh_board_menu_items()

    def _on_board_switch_toggled(self, checked: bool) -> None:
        """设置页「桌面卡片」总开关。"""
        host = getattr(self, "_board_host", None)
        from mihomehub.core import board_store
        board_store.set_enabled(bool(checked))
        # apply_visibility 会同步 show/hide 多个带磨砂的无边框窗口，主线程
        # 会卡几百毫秒——开关的动画/重绘被堵在后面，表现为「第一次点击没
        # 反应」。先把持久化写完（很快），窗口显隐推迟到下一轮事件循环，
        # 让开关先把视觉状态画出来。
        def _apply() -> None:
            if host is not None:
                host.apply_visibility()
            else:
                b = getattr(self, "_board", None)
                if b is not None:
                    if checked:
                        b._hidden_by_user = False; b.show()
                    else:
                        b.hide_by_user()
            self._refresh_board_menu_items()

        # 注意不能用 singleShot(0)：零延时 posted event 在 Qt 事件循环里
        # 先于动画定时器（QAbstractAnimation 统一计时器，约 16ms 一帧），
        # 冻结依旧挡在动画第一帧之前。延迟 200ms 让 1/4 系数指数动画
        # 先走到 ~0.05（视觉上已完成），再执行窗口显隐冻结。
        from PySide6.QtCore import QTimer
        QTimer.singleShot(200, _apply)

    def _refresh_board_menu_items(self) -> None:
        """按卡片当前可见性同步"显示/隐藏桌面卡片"菜单项文案。"""
        from mihomehub.core import board_store
        enabled = board_store.get_enabled()
        toggle = getattr(self, "_board_toggle_action", None)
        if toggle is not None:
            toggle.setVisible(getattr(self, "_board_host", None) is not None)
            toggle.setText("隐藏桌面卡片" if enabled else "显示桌面卡片")
        manage = getattr(self, "_board_manage_action", None)
        if manage is not None:
            manage.setVisible(getattr(self, "_board_host", None) is not None)

    def _apply_board_enabled(self) -> None:
        """按设置里的「桌面卡片」开关显示/隐藏卡片。"""
        from mihomehub.core import board_store
        enabled = board_store.get_enabled()
        if getattr(self, "_board", None) is not None:
            if enabled:
                self.show_board()
            else:
                self.hide_board()
        # 右上角开关与持久设置保持一致（别处改了设置也会反映过来）
        sw = getattr(self, "_board_switch", None)
        if sw is not None and sw.isChecked() != enabled:
            sw.blockSignals(True)
            sw.setChecked(enabled)
            sw.blockSignals(False)
            try:
                sw.progress = 1 if enabled else 0
                sw.progress_ani.fromProperty()
            except Exception:
                pass
        host = getattr(self, "_board_host", None)
        if host is not None:
            try:
                host.apply_visibility()
            except Exception:
                logger.warning("应用卡片可见性失败", exc_info=True)
        self._refresh_board_menu_items()

    def request_force_quit(self) -> None:
        """托盘菜单「退出」调用：closeEvent 跳过隐藏到托盘，直接退出。"""
        self._force_quit = True

    def devices(self) -> list[DeviceInfo]:
        """当前全量设备列表（托盘快捷窗口打开详情用）。"""
        return self._all_devices

    def show_tray_manager(self) -> None:
        """打开托盘快捷项管理对话框（托盘菜单与主界面菜单共用入口）。"""
        if not self._all_devices:
            Toast.info(self, "请先刷新获取设备列表", 2500)
            return
        # 不再收起快捷窗口：点「编辑卡片」时托盘面板保持在原处。之前先 hide
        # 再恢复，但焦点丢失后 is_quick_visible() 已为 False，恢复逻辑失效，
        # 表现为「点编辑卡片，托盘窗口就自己关了」；was_quick_visible 捕获+
        # 恢复的残留代码还会在管理窗期间用户手动收起后把快捷窗重新弹出来。
        # 主窗口可能已隐藏到托盘，管理对话框需独立显示
        parent = None if self.isHidden() else self
        dlg = TrayManagerDialog(self._all_devices, parent)
        # 非模态：不阻塞主窗口的关闭/最小化（用户反馈：不关掉它就无法关闭
        # 或最小化主窗口）。结果在 finished 回调里处理，语义与 exec 一致。
        dlg.setWindowModality(Qt.WindowModality.NonModal)

        def _on_manager_finished(result: int) -> None:
            # 数据须在 deleteLater 前取出
            order = dlg.selected_order()
            if result == int(QDialog.DialogCode.Accepted):
                from mihomehub.core import tray_store as _ts
                # 两处写入保持同一展示顺序：order 为准，devices 按它排序落盘
                dids = [it["id"] for it in order if it["type"] == "device"]
                _ts.save(dids)
                _ts.save_order(order)
                self._update_tray_devices()
                Toast.info(self, "托盘项目已更新", 2000)
            dlg.deleteLater()

        dlg.finished.connect(_on_manager_finished)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _build_device_tray_menu(self, did):
        from mihomehub.core import tray_store
        from mihomehub.core.device_controls import tray_eligible
        device = next((d for d in self._all_devices if d.did == did), None)
        if device is None or not tray_eligible(device):
            return None
        menu = QMenu(self)
        self._style_popup_menu(menu)
        selected = tray_store.contains(did)
        action = menu.addAction('从托盘窗口移除' if selected else '添加到托盘窗口')
        action.triggered.connect(lambda _: self._set_device_tray_membership(did, not selected))
        return menu

    def _show_device_tray_menu(self, did, position):
        menu = self._build_device_tray_menu(did)
        if menu is not None:
            menu.exec(position)
            menu.deleteLater()

    def _set_device_tray_membership(self, did, selected):
        from mihomehub.core import tray_store
        from mihomehub.core.device_controls import tray_eligible
        device = next((d for d in self._all_devices if d.did == did), None)
        if device is None or not tray_eligible(device):
            return
        tray_store.set_device_selected(did, selected)
        self._update_tray_devices()
        Toast.info(self, '已添加到托盘窗口' if selected else '已从托盘窗口移除', 1600)

    def _remove_tray_item(self, kind, item_id):
        from mihomehub.core import tray_store
        if kind != 'device':
            return
        tray_store.remove_item(kind, item_id)
        self._update_tray_devices()

    def show_about(self) -> None:
        """打开关于对话框（即用即建）。"""
        from mihomehub.ui.about_dialog import AboutDialog
        dlg = AboutDialog(self, api_version=self._service.api_version())
        dlg.exec()
        dlg.deleteLater()

    def show_settings(self, initial_tab: int | None = None) -> None:
        """打开设置对话框（托盘菜单与主界面菜单共用入口）。"""
        # 弹出期间置顶已有实例，避免托盘与主界面重复弹出
        dlg = self._settings_dialog
        if dlg is not None and dlg.isVisible():
            if initial_tab is not None:
                dlg.show_tab(initial_tab)
            dlg.raise_()
            dlg.activateWindow()
            return
        dlg = SettingsDialog(self, devices=self._all_devices)
        self._settings_dialog = dlg
        if initial_tab is not None:
            dlg.show_tab(initial_tab)
        # 诊断/检查更新统一收进设置页：点击后先关设置，再在主窗口上执行，
        # 避免两个模态层叠导致焦点与遮罩互相抢。
        dlg.diagnostics_requested.connect(
            lambda: (dlg.accept(), QTimer.singleShot(0, self.show_device_diagnostics)))
        dlg.update_check_requested.connect(
            lambda: (dlg.accept(), QTimer.singleShot(0, self._check_footer_update)))
        dlg.about_requested.connect(
            lambda: (dlg.accept(), QTimer.singleShot(0, self.show_about)))
        dlg.exec()
        scale_changed = getattr(dlg, "_scale_changed", False)
        density_changed = getattr(dlg, "_density_changed", False)
        dlg.deleteLater()
        self._settings_dialog = None
        # 界面缩放改动需重启应用生效：提供一键重启（常驻托盘时关窗口
        # 只是隐藏到托盘、进程仍在，仅提示会让用户以为没生效）
        if scale_changed:
            from mihomehub.ui.restart import restart_app
            ret = QMessageBox.question(
                self, "界面缩放已保存",
                "界面缩放需重启应用后生效。\n是否立即重启？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes)
            if ret == QMessageBox.Yes:
                self._force_quit = True
                restart_app()
        # 主界面分布（卡片密度档位）改动：立即按新档位重排网格
        if density_changed:
            self._rebuild_grid()
            self._update_count_label()
        # 设置可能变了，同步托盘图标显隐
        from mihomehub.core.settings_store import get_minimize_to_tray
        if self._tray is not None:
            self._tray.set_tray_visible(get_minimize_to_tray())
        # “隐藏无可控制功能的设备”开关可能变化：重载并刷新展示
        from mihomehub.core.settings_store import get_hide_no_func_devices
        new_hide = get_hide_no_func_devices()
        if new_hide != self._hide_no_func:
            self._hide_no_func = new_hide
            self._rebuild_tabs()
            self._rebuild_grid()
            self._update_count_label()
            self._update_tray_devices()
        # 同步本地助手悬浮按钮显隐
        self._update_voice_fab()

    def _update_voice_fab(self) -> None:
        from mihomehub.core.settings_store import get_voice_fab_enabled
        show = (self._access_state() == 'ready' and get_voice_fab_enabled()
                and not (self._load_active and self._load_full_page))
        self._voice_fab.setVisible(show)
        if not show:
            self._voice_fab.collapse()

    def _on_voice_command(self, text: str, source=None, home=None) -> None:
        from mihomehub.core.voice_command import CommandError, execute_command, parse_command

        if not text.strip():
            return
        host = source if source is not None else self
        if getattr(self, "_voice_busy", False):
            VoiceFeedback.show_message(host, "上一条指令正在执行，请稍候…", busy=True)
            self._voice_hosts.add(host)
            return

        self._voice_busy = True
        for previous in getattr(self, "_voice_hosts", ()):
            feedback = getattr(previous, "_voice_feedback", None)
            if feedback is not None and shiboken6.isValid(feedback):
                feedback.hide()
                feedback.deleteLater()
        self._voice_hosts = {host}
        ticket = self._voice_ticket = getattr(self, "_voice_ticket", 0) + 1
        started = time.monotonic()
        VoiceFeedback.show_message(host, "正在理解指令…", busy=True)
        watchdog = QTimer(self)
        watchdog.setSingleShot(True)

        def active():
            return shiboken6.isValid(self) and self._voice_busy and ticket == self._voice_ticket

        def finish(message):
            if not active():
                return
            watchdog.stop()
            watchdog.deleteLater()
            self._voice_busy = False
            hosts = self._voice_hosts

            def display():
                if ticket != self._voice_ticket:
                    return
                for target in hosts:
                    if shiboken6.isValid(target):
                        VoiceFeedback.show_message(target, message)

            # 快速解析失败也留出一帧以上的反馈，避免执行提示一闪而过。
            delay = max(0, 350 - int((time.monotonic() - started) * 1000))
            QTimer.singleShot(delay, self, display)

        def failed(error):
            if isinstance(error, CommandError):
                finish(str(error))
            elif isinstance(error, TimeoutError):
                finish("执行超时，请检查设备实际状态")
            else:
                finish("执行失败，请检查网络和设备状态后重试")

        watchdog.timeout.connect(lambda: finish("执行超时，状态未确认，请检查设备后再试"))
        watchdog.start(_VOICE_TIMEOUT_MS)
        try:
            if (self._account_transition or self._access_state() != 'ready'
                    or (self._load_active and self._load_full_page)):
                finish("当前无法控制设备，请检查登录和网络状态")
                return
            room = None
            if source is None:
                home = None if self._current_home == _ALL_HOMES else self._current_home
                room = None if self._current_room == _ALL_ROOMS else self._current_room
            command = parse_command(text, self._all_devices, home=home, room=room)
        except Exception as exc:
            failed(exc)
            return

        service = self._service

        def current():
            return (self._service is service and not self._account_transition
                    and self._access_state() == 'ready' and any(d is command.device for d in self._all_devices))

        def run():
            if not active() or not current():
                raise CommandError("指令已过期或账号、设备列表已变化，请重新输入")
            return execute_command(command, service)

        def done(result):
            if not active():
                return
            try:
                if not current():
                    finish("账号或设备列表已变化，请检查设备实际状态")
                    return
                message, state = result
                finish(message)
                if command.kind == 'power':
                    self._publish_power({command.device.did: state})
                else:
                    # 只重读目标设备，避免全屋刷新排队或使加载中的全量读数失效。
                    from mihomehub.core.settings_store import get_metrics_selection
                    did = command.device.did
                    selections = get_metrics_selection()

                    def publish(metrics):
                        if shiboken6.isValid(self) and current() and ticket == self._voice_ticket:
                            self._on_detail_metrics(did, metrics.get(did))

                    self._jobs.submit(lambda: service.read_metrics([did], selections),
                                      on_success=publish, priority=PRIORITY_CONTROL)
                self._refresh_control_detail(command.device.did)
            except Exception as exc:
                logger.exception("处理助手执行结果失败")
                failed(exc)

        VoiceFeedback.show_message(host, f"正在执行「{command.device.name}」的指令…", busy=True)
        try:
            self._jobs.submit(run, on_success=done, priority=PRIORITY_CONTROL, on_error=failed)
        except Exception as exc:
            failed(exc)

    def _refresh_control_detail(self, did):
        quick = getattr(self._tray, "_quick", None)
        light = getattr(quick, "_light_control", None)
        if light is not None and light.device.did == did:
            light.refresh()
        dialog = getattr(self, "_generic_windows", {}).get(did)
        if dialog is not None and shiboken6.isValid(dialog) and dialog.isVisible():
            dialog.panel._reload_readings(force=True)

    def _update_count_label(self) -> None:
        subset = self._visible_devices() if self._current_home == _ALL_HOMES else [
            d for d in self._visible_devices() if d.home_name == self._current_home
        ]
        total = len(subset)
        online = sum(1 for d in subset if d.online)
        self._count_label.setText(f"共 {total} 台设备")
        unknown = sum(d.online is None for d in subset)
        suffix = f" · {unknown} 台状态未知" if unknown else ""
        self._online_label.setText(f"<b>{online}</b> 台设备在线{suffix}")
        self._summary_divider.show()
        self._online_dot.show()
        self._online_label.show()

    def _on_poll_tick(self) -> None:
        now = time.monotonic()
        if self._all_devices and now - self._presence_received > _SNAPSHOT_TTL:
            self._presence_generation += 1
            self._apply_presence({})
            self._refresh_presence()
        if (self._metrics or self._climate) and now - self._metrics_received > _SNAPSHOT_TTL:
            self._apply_metrics({}, {})
        if self._poll_in_flight or not self._all_devices:
            return
        self._refresh_power_states(force=True)

    # ---------- 在线状态校正 ----------

    def _refresh_presence(self) -> None:
        """定时校正设备的在线状态（60s 一次，两次轻量接口）。"""
        if self._presence_in_flight or not self._all_devices:
            return
        if not getattr(self, '_network_online', True) or getattr(self, '_logged_out', False):
            return
        if self._load_active:
            return
        self._presence_in_flight = True
        generation = getattr(self, '_presence_generation', 0) + 1
        self._presence_generation = generation
        self._jobs.submit(
            self._service.refresh_online_flags,
            on_success=lambda flags: self._apply_presence(flags, generation=generation),
            on_error=lambda error: self._on_presence_error(error, generation=generation),
            priority=15,
        )

    def _on_presence_error(self, error: Exception, *, generation: int | None = None) -> None:
        if generation is not None and generation != getattr(self, '_presence_generation', 0):
            return
        self._presence_in_flight = False
        self._apply_presence({})
        logger.warning("刷新设备在线状态失败: %s", error)

    def _apply_presence(self, flags: dict[str, bool | None], *, generation: int | None = None,
                        clear_inflight: bool = True) -> None:
        # 旧代请求晚到不能覆盖新状态，也不能替新请求清 in-flight 标志
        if generation is not None and generation != getattr(self, '_presence_generation', 0):
            return
        if clear_inflight:
            self._presence_in_flight = False
        self._presence_received = time.monotonic()
        changed: list[DeviceInfo] = []
        for device in self._all_devices:
            online = flags.get(device.did)
            if online == device.online:
                continue
            device.online = online
            changed.append(device)
        if not changed:
            return
        for device in changed:
            card = self._cards.get(device.did)
            if card is not None:
                card.set_online(device.online)
            if not device.online:
                dialog = getattr(self, "_generic_windows", {}).get(device.did)
                if dialog is not None:
                    dialog.reject()
                self._known_power[device.did] = None
                self._metrics.pop(device.did, None)
                self._climate.pop(device.did, None)
        self._metrics_revision += 1
        self._update_panel_cards()
        self._push_tray_metrics()
        self._update_voice_fab()
        self._update_count_label()
        self._update_tray_devices()
        self._update_board_devices()
        if any(d.online for d in changed):
            self._refresh_power_states(force=False)
            self._refresh_metrics()

    def _refresh_power_states(self, force: bool) -> None:
        """统一读取各房间及挂件的在线设备开关状态。

        force=False 探测还没有读到状态的设备（首次/新设备/上次失败）；
        force=True 忽略记忆全量重读（定时轮询）。
        离线设备的云端返回值是最后一次在线时的缓存，不可信，跳过。
        """
        if not getattr(self, '_network_online', True) or getattr(self, '_logged_out', False):
            return
        if getattr(self, '_poll_in_flight', False) and not getattr(self, '_load_active', False):
            return
        # 以 DeviceInfo.online 为准：离线设备的云端开关值不可信
        devices = self._all_devices if hasattr(self, "_all_devices") else self._visible_devices()
        dids = [d.did for d in devices if d.online and not is_speaker(d)]
        if not dids:
            if getattr(self, '_load_active', False):
                self._load_task_done('power')
            return
        if not force and not getattr(self, '_load_active', False):
            dids = [d for d in dids if self._known_power.get(d) is None]
            if not dids:
                return
        # None can mean a transient read failure, not just no capability.
        # The service uses cached specs to skip devices without a switch;
        # retry online devices so a missing button can recover automatically.
        self._poll_in_flight = True
        generation = getattr(self, '_load_generation', None)
        self._jobs.submit(
            lambda: self._power_transport.read_states(dids),
            on_success=lambda states: self._apply_power_states(states, load_ticket=generation),
            on_error=lambda error: self._on_poll_error(error, load_ticket=generation),
            priority=1 if getattr(self, '_load_active', False) else 10,
        )

    def _on_poll_error(self, error: Exception, *, load_ticket=None) -> None:
        # 轮询失败不打断界面，但必须留痕：持续失败意味着网络/凭据异常
        if load_ticket is not None and load_ticket != getattr(self, '_load_generation', None):
            return
        self._poll_in_flight = False
        self._publish_power(dict.fromkeys(self._known_power))
        logger.warning("轮询设备开关状态失败: %s", error)
        self._load_task_done('power', generation=load_ticket, failed=True)
        if self._load_active and load_ticket == self._load_generation:
            self._refresh_metrics()

    def _apply_power_states(self, states: dict[str, bool | None], *, load_ticket=None) -> None:
        if load_ticket is not None and load_ticket != getattr(self, '_load_generation', None):
            return
        self._poll_in_flight = False
        self._publish_power(states)
        self._load_task_done('power', generation=load_ticket)
        if self._load_active and load_ticket == self._load_generation:
            self._refresh_metrics()

    def _publish_power(self, states):
        online = {d.did for d in self._all_devices if d.online}
        states = {did: state if did in online else None for did, state in states.items()}
        for did, state in states.items():
            self._apply_power_state(did, state)
        self._refresh_spec_filter()
        self._maybe_localize_names()
        # 只刷新托盘行的按钮状态：设备清单没变就不整表重建，
        # 否则快捷窗开着时每 5 秒滚回顶部、悬停行被替换
        tray = getattr(self, "_tray", None)
        if tray is not None and states:
            try:
                tray.update_power_states(dict(states))
            except Exception:
                logger.warning("同步托盘开关状态失败", exc_info=True)
        board = self._board_host or self._board
        if board is not None and states:
            board.apply_power_states(states)

    def _apply_power_state(self, did: str, state: bool | None) -> None:
        # 离线设备的开关值不落记忆，避免云端缓存的旧值覆盖灰置状态
        dev = next((d for d in self._all_devices if d.did == did), None)
        if dev is not None and not dev.online:
            self._known_power[did] = None
            return
        self._known_power[did] = state
        card = self._cards.get(did)
        if card is not None:
            card.set_power_state(state)
        self._update_panel_cards()

    def _update_panel_cards(self):
        for device in self._all_devices:
            card = self._cards.get(device.did)
            if device.switch_channels and card is not None:
                card.set_panel_states(self._known_power)

    def _refresh_metrics(self) -> None:
        """一次读取全部在线设备，覆盖隐藏房间、所有挂件和托盘。"""
        if not self._network_online or self._logged_out:
            return
        from mihomehub.core import settings_store, boards_store, tray_store
        from mihomehub.core.device_controls import is_light, is_direct_power
        selections = settings_store.get_metrics_selection()
        pinned = set(boards_store.owner_map()) | set(tray_store.load())
        pinned.update(getattr(self, "_generic_windows", {}))
        dids = [d.did for d in self._all_devices if d.online and not is_speaker(d) and (
            d.did in selections or d.did in pinned or self._known_power.get(d.did) is None
            or not (is_light(d) or is_direct_power(d)))]
        self._metrics_revision += 1
        if not dids:
            self._apply_metrics({}, {})
            return
        generation = self._load_generation
        # 温湿度原始值单独收集：环境展示固定展示它们，不能从被用户
        # 改过的副标题文案里反推。候选集取整个可见范围，规格里没有
        # 温湿度属性的会被服务层跳过，不会带来额外请求
        climate: dict[str, dict[str, float]] = {}
        revision = self._metrics_revision
        self._jobs.submit(
            lambda: self._service.read_metrics(dids, selections, climate),
            on_success=lambda metrics: self._apply_metrics(
                metrics, climate, load_ticket=generation, revision=revision),
            on_error=lambda error: self._on_metrics_error(error, generation, revision),
            priority=1 if self._load_active else 10,
        )

    def _apply_metrics(self, metrics: dict[str, str | None],
                       climate: dict[str, dict[str, float]] | None = None,
                       *, load_ticket=None, revision=None) -> None:
        if revision is not None and revision != self._metrics_revision:
            return
        if load_ticket is not None and load_ticket != self._load_generation:
            return
        online = {d.did for d in self._all_devices if d.online}
        if climate is not None:
            self._climate = {d: v for d, v in climate.items() if d in online}
        self._metrics_received = time.monotonic()
        metrics = dict(metrics)
        for did in self._metrics.keys() - metrics.keys():
            metrics[did] = None
        for did, text in metrics.items():
            if did not in online:
                text = None
            if text:
                self._metrics[did] = text
            else:
                self._metrics.pop(did, None)
            card = self._cards.get(did)
            if card is not None and shiboken6.isValid(card):
                card.set_metrics(text)
            dialog = getattr(self, "_generic_windows", {}).get(did)
            if dialog is not None:
                dialog.panel.set_metrics_banner(text)
        self._refresh_spec_filter()
        self._maybe_localize_names()
        self._push_tray_metrics()
        self._load_task_done('metrics', generation=load_ticket)

    def _on_metrics_error(self, error, generation, revision=None):
        if revision is not None and revision != self._metrics_revision:
            return
        if generation is not None and generation != self._load_generation:
            return
        logger.warning('拉取温湿度读数失败: %s', error)
        self._load_had_failure = True
        self._apply_metrics({}, {}, load_ticket=generation)

    def _push_tray_metrics(self) -> None:
        """把温湿度读数同步给托盘快捷窗口与桌面卡片（副标题展示）。"""
        if self._tray is not None:
            try:
                self._tray.set_metrics(self._metrics)
            except Exception:
                # 托盘行可能在重建间隙销毁，同步失败可安全忽略
                logger.debug("同步托盘读数失败", exc_info=True)
        board = self._board_host or self._board
        if board is not None:
            try:
                board.set_metrics(self._metrics)
            except Exception:
                logger.warning("同步卡片读数失败", exc_info=True)

    def _on_metrics_config_changed(self, did: str) -> None:
        """详情页改了卡片外显：清掉旧文案并按新选择重读一次。"""
        if self._metrics.pop(did, None) is not None:
            card = self._cards.get(did)
            if card is not None and shiboken6.isValid(card):
                card.set_metrics(None)
        self._push_tray_metrics()
        self._refresh_metrics()

    def _on_workbench_functions_changed(self, did: str) -> None:
        """编辑功能增删/排序后的同步槽。

        独立灯页窗口（_open_light_window/_light_windows）已随死代码删除，
        灯控面板现内嵌于托盘快捷窗（quick_window）并随其整窗重建，无独立
        窗口需要同步；保留空槽以维持既有信号连接。
        """

    def _on_device_name_changed(self, did: str) -> None:
        """详情页改完设备名后同步主界面卡片、托盘与桌面卡片。"""
        from mihomehub.core.models import display_name_from

        device = next((d for d in self._all_devices if d.did == did), None)
        if device is None:
            return
        custom = name_override_store.get(did)
        if not device.cloud_name:
            device.cloud_name = device.name
        device.name = custom or display_name_from(device.cloud_name, device.name)
        card = self._cards.get(did)
        if card is not None and shiboken6.isValid(card):
            card.set_display_name(device.name)
        self._update_tray_devices()
        self._update_board_devices()
        if self._all_devices:
            device_cache.save(self._all_devices, self._known_power, self._metrics)
    def _on_detail_metrics(self, did: str, text: str) -> None:
        """详情页按统一规格和用户选择回读后，立即同步所有视图。"""
        if not any(d.did == did and d.online for d in self._all_devices):
            return
        if not self._metrics:
            self._metrics_received = time.monotonic()
        if self._metrics.get(did) == text:
            return
        if text:
            self._metrics[did] = text
        else:
            self._metrics.pop(did, None)
        card = self._cards.get(did)
        if card is not None:
            card.set_metrics(text)
        # 详情页手动刷新也应立即同步托盘/卡片，而不是等下一次批量刷新
        self._push_tray_metrics()

    def _on_detail_ready_refresh(self, _did: str = "") -> None:
        """详情异步加载完成后补拉一次读数，校正卡片与详情页的数值偏差。"""
        try:
            self._refresh_metrics()
        except Exception:
            logger.debug("详情就绪后补拉读数失败", exc_info=True)

    def _visible_devices(self) -> list[DeviceInfo]:
        return [
            d for d in self._all_devices
            if (self._current_home == _ALL_HOMES or d.home_name == self._current_home)
            and (self._current_room == _ALL_ROOMS or d.room_name == self._current_room)
            and (not self._hide_no_func or self._device_has_functions(d))
        ]

    def _device_has_functions(self, device: DeviceInfo) -> bool:
        """None（spec 未拉取）视为有——等首轮轮询证实后再隐藏。"""
        if is_speaker(device):
            return False
        state = self._service.spec_has_published_functions(device.spec_type)
        return state is not False

    def _refresh_spec_filter(self) -> None:
        # 首次构建时规格可能还没返回。仅成员变化时重排，避免轮询打断操作。
        if not self._hide_no_func:
            return
        if {d.did for d in self._displayed_devices()} != self._tab_device_ids:
            self._rebuild_tabs()
            self._rebuild_grid()
            self._update_count_label()
            self._update_tray_devices()

    def _displayed_devices(self) -> list[DeviceInfo]:
        """主页/托盘共享的功能过滤结果，尚未按家庭和房间筛选。"""
        if not self._hide_no_func:
            return self._all_devices
        return [d for d in self._all_devices if self._device_has_functions(d)]

    def _style_popup_menu(self, menu: QMenu) -> None:
        from mihomehub.ui.popup_menu import style_popup_menu
        style_popup_menu(menu)

    def _build_home_menu(self) -> QMenu:
        """紧凑的家庭菜单，字号独立于大标题，去掉原生方形投影。"""
        menu = QMenu(self)
        menu.setObjectName("homeMenu")
        self._style_popup_menu(menu)
        font = menu.font()
        for home in self._homes:
            action = menu.addAction(home)
            action.setFont(font)
            if home == self._current_home:
                action.setIcon(qta.icon('mdi.check', color=SiColors.THEME_DIM))
            action.triggered.connect(lambda _, h=home: self._select_home(h))
        return menu

    def _show_home_menu(self) -> None:
        if not self._homes:
            return
        menu = self._build_home_menu()
        menu.exec(self._home_btn.mapToGlobal(
            self._home_btn.rect().bottomLeft()) + QPoint(0, 6))
        menu.deleteLater()

    def _select_home(self, home: str) -> None:
        if home == self._current_home:
            return
        self._current_home = home
        self._current_room = _ALL_ROOMS
        self._home_btn.setText(home)
        self._rebuild_tabs()
        self._rebuild_grid()
        self._animate_grid_in()
        self._update_count_label()
        self._refresh_power_states(force=False)
        self._refresh_metrics()

    def _animate_grid_in(self) -> None:
        """切换家庭/房间后卡片网格整体淡入（160ms），结束即移除效果。"""
        effect = QGraphicsOpacityEffect(self._grid_host)
        effect.setOpacity(0.0)
        self._grid_host.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(160)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        def _cleanup() -> None:
            # 快速连续切换时旧动画的 finished 会迟到，只清理仍属
            # 自己的效果，避免误删新一轮动画的透明度效果
            if self._grid_host.graphicsEffect() is effect:
                self._grid_host.setGraphicsEffect(None)

        anim.finished.connect(_cleanup)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def _invalidate_snapshot(self):
        self._finish_loading(success=False)
        self._apply_presence({})
        if self._all_devices and self._access_state() == "ready":
            self._presence_timer.start()
            self._poll_timer.start()
            self._metrics_timer.start()

    def _on_load_error(self, error: Exception) -> None:
        self._invalidate_snapshot()
        self._set_refresh_busy(False)
        if not self._network_online or self._reconnecting:
            self._connection_failed = True
            self._sync_access_ui()
            return
        self._show_status("加载失败", 4000)
        QMessageBox.critical(self, "加载失败", str(error))

    # ---------- 房间 tab ----------

    def _rebuild_tabs(self) -> None:
        # 彻底清空布局条目（含 stretch）：只删按钮会残留 stretch 项，
        # 每次切换家庭都会把新按钮往右推一格
        while self._tab_row.count():
            item = self._tab_row.takeAt(0)
            if widget := item.widget():
                widget.deleteLater()
        self._tab_buttons.clear()

        displayed = self._displayed_devices()
        self._tab_device_ids = {d.did for d in displayed}
        rooms = [_ALL_ROOMS] + sorted({
            d.room_name for d in displayed
            if (self._current_home == _ALL_HOMES or d.home_name == self._current_home)
            and d.room_name and d.room_name != "未知"
        })
        if self._current_room not in rooms:
            self._current_room = _ALL_ROOMS
        for room in rooms:
            btn = RoomTab(room)
            btn.clicked.connect(lambda _, r=room: self._select_room(r))
            self._tab_row.addWidget(btn)
            btn.show()
            self._room_strip.watch_button(btn)
            self._tab_buttons[room] = btn
        self._tab_row.addStretch(1)
        self._room_strip.refresh()
        self._sync_tab_style()

    def _select_room(self, room: str) -> None:
        self._current_room = room
        self._sync_tab_style()
        self._rebuild_grid()
        self._animate_grid_in()
        self._refresh_power_states(force=False)
        self._update_count_label()

    def _sync_tab_style(self) -> None:
        for room, btn in self._tab_buttons.items():
            selected = room == self._current_room
            if btn.isChecked() != (room == self._current_room):
                btn.setChecked(room == self._current_room)
            if selected:
                self._room_strip.ensureWidgetVisible(btn, 16, 0)

    def _build_room_menu(self):
        devices = [d for d in self._displayed_devices()
                   if self._current_home == _ALL_HOMES or d.home_name == self._current_home]
        entries = []
        for room in self._tab_buttons:
            count = (len(devices) if room == _ALL_ROOMS
                     else sum(d.room_name == room for d in devices))
            entries.append((room, count))
        return build_room_menu(self, entries, self._current_room, self._select_room)

    def _show_room_menu(self):
        menu = self._build_room_menu()
        menu.ensurePolished()
        point = self._room_menu_btn.mapToGlobal(self._room_menu_btn.rect().bottomRight())
        point.setX(point.x() - menu.sizeHint().width() + 1)
        menu.exec(point + QPoint(0, 6))
        menu.deleteLater()

    # ---------- 卡片网格 ----------

    def _rebuild_grid(self) -> None:
        # 窗口不可见时跳过实际构建（尺寸也尚未确定），留待 showEvent
        if not self.isVisible():
            self._grid_dirty = True
            self._grid_columns = 0
            return
        self._grid_dirty = False
        # 切换家庭/房间时旧卡片已从布局移除并排队销毁，若不清引用，
        # 下次重建会对已销毁的 C++ 对象再次 deleteLater 抛 RuntimeError
        for card in self._cards.values():
            card.deleteLater()
        self._cards.clear()
        # takeAt 会移除条目，count 随之递减，循环必然终止
        while self._grid.count():
            if widget := self._grid.takeAt(0).widget():
                widget.deleteLater()

        visible = sorted(
            self._visible_devices(),
            key=lambda d: (0 if d.online else 1, d.name),
        )
        cols = self._columns_for_width(self._available_grid_width())
        self._grid_columns = cols
        rows = (len(visible) + cols - 1) // cols
        for index, device in enumerate(visible):
            card = DeviceCard(device)
            card.set_panel_states(self._known_power)
            # 卡片尺寸已在 DeviceCard.__init__ 固定为密度档位尺寸；
            # 此处不再用 sizeHint 覆盖（那是宽度被反复改写的旧根源）。
            # 记忆里的开关状态与读数立即回显，重建卡片不丢状态
            known = self._known_power.get(device.did)
            if known is not None:
                card.set_power_state(known)
            if device.did in self._metrics:
                card.set_metrics(self._metrics.get(device.did))
            # 已下载的图标从本地文件回填：主题/tab 切换重建卡片后
            # 图标不消失；未下载的由 _load_card_icons 后台补齐
            path = icon_store.icon_path(device.model)
            if path.is_file():
                card.set_icon(path)
            card.power_clicked.connect(self._on_power_clicked)
            card.open_requested.connect(self._on_open_device)
            card.tray_menu_requested.connect(self._show_device_tray_menu)
            self._cards[device.did] = card
            self._grid.addWidget(card, index // cols, index % cols)
        self._finalize_grid(cols, rows)

    def _finalize_grid(self, cols: int, rows: int) -> None:
        # 剩余空间分配给卡片本身，间距固定；清理历史 stretch，避免
        # 减少列数后旧列仍占用宽度。最后不足一排时保持左对齐。
        # 有效列统一拉伸权重 1：卡片宽度由布局按视口精确均分，
        # 不再依赖「反算固定宽度」，从根上避免最右列被裁。
        total_cols = max(cols, self._grid.columnCount())
        for col in range(total_cols):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignLeft)
        # 多余垂直空间全部推到最后一行之后，避免行距被均分拉大
        for row in range(max(rows, self._grid.rowCount())):
            self._grid.setRowStretch(row, 0)
        self._grid.setRowStretch(rows, 1)
        # 行距加大后内容高度可能超过视口：grid_host 若一直等于视口高度，
        # 超出的那一排会被直接裁掉（滚动条也不会出现）。用布局的实际
        # sizeHint 作为最小高度，让滚动区接管溢出内容。
        self._grid.activate()
        # 将宿主限制在实际 viewport 宽度内。_available_grid_width 在首次
        # 布局时可能回退到估算值，不能用于固定宿主宽度，否则估算偏大时
        # 网格会超出 viewport，而水平滚动条已禁用，超出部分会直接被裁掉。
        try:
            self._grid_host.setMinimumWidth(0)
            self._grid_host.setMaximumWidth(16777215)
            self._grid_host.setFixedWidth(
                max(1, self._scroll.viewport().width()))
        except Exception:
            pass
        needed = self._grid.sizeHint().height()
        if needed > 0:
            self._grid_host.setMinimumHeight(needed)

    def _available_grid_width(self) -> int:
        """计算网格可用宽度。

        取滚动区 viewport 的真实宽度；首次布局未完成时 viewport 可能
        仍是旧的窄尺寸（曾导致 1160 宽窗口只排 2 列、卡片被拉得很胖、
        每行间距显得很大），此时回退到“窗口宽度 - 左右内边距”。
        不再取 _content_stack.width()：它在页面栈切换后会停留在旧值，
        把列数永久压小。
        """
        hard = max(1, self.width() - 58)
        try:
            vp = self._scroll.viewport().width()
        except RuntimeError:
            vp = 0
        if vp < 400 or vp > hard:
            return hard
        return vp

    def _columns_for_width(self, width: int) -> int:
        # 卡片尺寸固定死（参考桌面卡片）：列数由「可用宽度 ÷ 固定卡宽」
        # 决定，卡片宽度永远等于密度档位尺寸，不拉伸不压缩——从根上
        # 杜绝「列拉伸把内容裁掉」这类问题。
        spacing = self._grid.spacing()
        margins_getter = getattr(self._grid, "contentsMargins", None)
        if callable(margins_getter):
            margins = margins_getter()
            horizontal_margins = margins.left() + margins.right()
        else:
            horizontal_margins = 0
        eff = max(0, width - horizontal_margins)
        card_w = _CARD_DENSITY_SIZES[get_device_card_density()][0]
        if eff <= 0:
            return 1
        cols = (eff + spacing) // (card_w + spacing)
        # 不设单排上限——宽屏下应自然补列而不是拉开卡片间距
        return max(1, cols)

    def _grid_card_width(self, cols: int, column: int = 0) -> int:
        """卡片宽度固定为密度档位尺寸（不随列数/视口变化）。"""
        return _CARD_DENSITY_SIZES[get_device_card_density()][0]

    def _apply_dwm_rounded_corners(self) -> None:
        """给无边框主窗口加轻微圆角（DWM 合成器负责，裁剪客户区外缘）。"""
        if sys.platform != "win32":
            return
        try:
            from ctypes import wintypes
            dwm = ctypes.windll.dwmapi
            pref = ctypes.c_int(3)  # DWMWCP_ROUNDSMALL
            dwm.DwmSetWindowAttribute(
                wintypes.HWND(int(self.winId())), 33,
                ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:
            pass

    def showEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        super().showEvent(event)
        # 无边框主窗口默认是直角：交给 DWM 画一点点圆角（Win11 22000+，
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33，3 = ROUNDSMALL）。
        self._apply_dwm_rounded_corners()
        # 卡片是常驻桌面面板：主窗口打开时不再把它收起（旧逻辑导致
        # 「卡片一直无法显示」——启动即被 showEvent 隐藏，托盘/开关再
        # 点也常被后续 showEvent 覆盖）。仅在用户已开启且未被手动 × 时
        # 确保它处于显示状态。
        self._ensure_board_shown_with_main()
        self._network_monitor.check_now()
        # 统一使用逻辑尺寸：200% 系统缩放时对应 2320×1480 物理像素。
        # 首次显示居中；后续托盘唤出保留用户调整的位置和大小。
        if not self._default_size_applied:
            self._default_size_applied = True
            self.resize(1160, 740)
            from PySide6.QtGui import QGuiApplication
            screen = self.screen() or QGuiApplication.primaryScreen()
            avail = screen.availableGeometry()
            self.move(avail.center().x() - self.width() // 2,
                      avail.center().y() - self.height() // 2)
            # 无边框窗口默认不带 WS_MINIMIZEBOX，任务栏按钮就不知道
            # 「这个窗口可以最小化」。补上最小化/最大化位，任务栏左键
            # 点击才能正常最小化与还原。
            if sys.platform == "win32":
                try:
                    hwnd = int(self.winId())
                    user32 = ctypes.windll.user32
                    style = user32.GetWindowLongW(hwnd, _GWL_STYLE)
                    user32.SetWindowLongW(
                        hwnd, _GWL_STYLE, style | _WS_MINIMIZEBOX | 0x00010000)
                    user32.SetWindowPos(
                        hwnd, 0, 0, 0, 0, 0,
                        0x0001 | 0x0002 | 0x0004 | 0x0020)  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED
                except Exception:
                    logger.debug("设置最小化样式失败", exc_info=True)
        # 托盘常驻启动/唤出：隐藏期间积压的网格重建在此执行
        if self._grid_dirty:
            self._rebuild_grid()
        # 首次显示时滚动区布局尚未稳定，此刻算出的列数可能基于旧视口；
        # 布局完成后再同步一次，避免窗口恢复后右侧留白/末列被裁。
        self._resize_timer.start()
        QTimer.singleShot(0, self, self._on_resize_settled)
        QTimer.singleShot(220, self, self._on_resize_settled)

    def _on_page_changed(self, index: int) -> None:
        """设备页显示后重新结算列数（视口宽度此时才有效）。"""
        if index != 0 or not self._cards:
            return
        QTimer.singleShot(0, self._on_resize_settled)
        QTimer.singleShot(120, self._on_resize_settled)

    def _hide_board_for_main(self) -> None:
        board = getattr(self, "_board", None)
        if board is None:
            return
        try:
            if board.property("previewing"):
                return
        except Exception:
            pass
        self._board_hidden_by_main = bool(board.isVisible())
        if self._board_hidden_by_main:
            board.hide()

    def _ensure_board_shown_with_main(self) -> None:
        """主窗口显示时确保卡片按设置一起显示，而不是反向把它藏起来。"""
        board = getattr(self, "_board", None)
        if board is None:
            return
        try:
            from mihomehub.core import board_store
            enabled = board_store.get_enabled()
        except Exception:
            enabled = True
        if not enabled or getattr(board, "_hidden_by_user", False):
            return
        if not board.isVisible():
            board.set_devices(self._all_devices, self._known_power)
            board.set_metrics(self._metrics)
            board.show()
            # 只有真的重新显示时才压回桌面层；此前每次 showEvent 都调用，
            # 用户点任务栏激活主窗口时卡片会跟着被重排/闪到最前。
            settle = getattr(board, "settle_desktop_level", None)
            if callable(settle):
                settle()

    def _restore_board_after_main(self) -> None:
        board = getattr(self, "_board", None)
        if board is None or not getattr(self, "_board_hidden_by_main", False):
            return
        self._board_hidden_by_main = False
        if getattr(self, "_force_quit", False) or self._tray is None:
            return
        from mihomehub.core import board_store
        if board_store.get_enabled():
            try:
                board.show()
            except Exception:
                pass

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        super().hideEvent(event)
        self._restore_board_after_main()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        super().resizeEvent(event)
        # 系统缩放切换时 Qt 对无边框窗口的尺寸重算可能失控（窗口被
        # 成倍放大超出屏幕），每次尺寸变化都钳制回所在屏幕的可用区域
        self._clamp_to_screen()
        # 缩放（DPR）变化：Qt 保持物理尺寸导致逻辑尺寸被重算——恢复
        # 变化前的逻辑尺寸，让窗口与界面元素同步缩放
        dpr = self.devicePixelRatioF() or 1.0
        if (self._last_dpr is not None and self._expected_logical is not None
                and abs(dpr - self._last_dpr) > 1e-9
                and not self.isMaximized() and not self.isMinimized()):
            w, h = self._expected_logical
            self._expected_logical = None
            QTimer.singleShot(0, lambda: (self.resize(w, h), self._clamp_to_screen()))
            self._last_dpr = dpr
        else:
            self._expected_logical = (self.width(), self.height())
            self._last_dpr = dpr
        # 拖动窗口时 resizeEvent 每秒触发几十次，全部重建卡片网格代价
        # 太高；防抖等布局稳定，列数真的变化时才重建
        self._resize_timer.start()
        self._voice_fab.reposition()

    def _clamp_to_screen(self) -> None:
        """把窗口尺寸/位置钳制回所在屏幕的可用工作区。

        覆盖两类异常：系统缩放切换后窗口异常放大；分辨率切换后窗口
        大半落在屏幕外。最大化/最小化状态不干预。
        """
        if self.isMaximized() or self.isMinimized():
            return
        screen = self.screen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        w, h = self.width(), self.height()
        if w > avail.width() or h > avail.height():
            self.resize(min(w, avail.width()), min(h, avail.height()))
        # 位置 sanity：窗口完全落在屏幕外时拉回可见区域
        g = self.geometry()
        if (g.right() < avail.left() or g.left() > avail.right()
                or g.bottom() < avail.top() or g.top() > avail.bottom()):
            self.move(avail.left() + 12, avail.top() + 12)

    def _on_resize_settled(self) -> None:
        # 空态（无卡片）无需重排
        cards = self._cards
        if not cards:
            return
        cols = self._columns_for_width(self._available_grid_width())
        if cols != self._grid_columns:
            # 列数变了只重排、不重建：重建要销毁并重新创建全部卡片
            # （含阴影特效/图标解码），拖动窗口时会明显卡顿且残留重影。
            self._relayout_grid()
        else:
            # 卡片尺寸固定：视口变化若不改变列数则无需重排，
            # 多余空间由列拉伸自动吸收，卡片本身不动。
            self._repaint_cards()
    def _repaint_cards(self) -> None:
        """重排后强制刷新卡片和视口，抹掉拖动过程中留下的旧像素。"""
        for card in self._cards.values():
            card.update()
        viewport = self._scroll.viewport()
        if viewport is not None:
            viewport.update()

    def _relayout_grid(self) -> None:
        """列数变化时复用现有卡片重排，避免整块销毁重建的开销。"""
        visible = sorted(
            self._visible_devices(),
            key=lambda d: (0 if d.online else 1, d.name),
        )
        if [d.did for d in visible] != list(self._cards.keys()):
            self._rebuild_grid()
            return
        cols = self._columns_for_width(self._available_grid_width())
        while self._grid.count():
            self._grid.takeAt(0)
        self._grid_columns = cols
        rows = (len(visible) + cols - 1) // cols
        for index, device in enumerate(visible):
            card = self._cards[device.did]
            # 重新钉回当前密度档位的固定尺寸：窗口变窄只会改变列数，
            # 卡片本身永不变形（内容按档位尺寸排版，不可能被裁）。
            card.setFixedSize(*_CARD_DENSITY_SIZES[get_device_card_density()])
            self._grid.addWidget(card, index // cols, index % cols)
        self._finalize_grid(cols, rows)
        self._repaint_cards()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt 命名约定)
        if (obj is getattr(self, "_device_summary", None)
                and event.type() == QEvent.Type.Resize):
            self._style_device_summary()
        if (obj is getattr(self, "_title_bar", None)
                and event.type() == QEvent.MouseButtonDblClick
                and event.button() == Qt.LeftButton):
            self._toggle_maximized()
            return True
        # 视口宽度变化的第二信号源（第一是窗口 resizeEvent）：滚动条
        # 显隐、布局瀑布等因素会让视口宽度晚于窗口稳定，此时复用同一
        # 防抖与列数校验，保证网格列数与最终视口宽度一致
        if (hasattr(self, "_scroll") and obj is self._scroll.viewport()
                and event.type() == QEvent.Type.Resize
                and self.isVisible()):
            self._resize_timer.start()
        return super().eventFilter(obj, event)

    # ---------- 快速开关 ----------

    def _on_board_power_changed(self, did: str, on) -> None:
        """桌面卡片内直接开关成功后，把状态写回主界面/托盘/其它卡片。"""
        self._publish_power({did: on})

    def _on_power_clicked(self, did: str) -> None:
        card = self._cards.get(did)
        if card is None:
            return
        card.set_busy(True)
        self._jobs.submit(
            lambda: self._power_transport.toggle(did),
            on_success=lambda new_state, c=card, d=did:
                self._on_power_done(c, d, new_state),
            on_error=lambda err, c=card: self._on_power_failed(c, err),
        )

    def _on_power_done(self, card: DeviceCard, did: str, new_state: bool) -> None:
        # 卡片可能随网格重建被销毁，但开关结果仍必须写回全局状态，
        # 否则托盘/卡片会一直停在旧值；存活判断只围住控件操作。
        self._publish_power({did: new_state})
        name = next((d.name for d in self._all_devices if d.did == did), "设备")
        if shiboken6.isValid(card):
            card.set_busy(False)
        Toast.info(self, f"已{'打开' if new_state else '关闭'}「{name}」", 2500)

    def _on_power_failed(self, card: DeviceCard, error: Exception) -> None:
        QMessageBox.warning(self, "操作失败", str(error))
        if shiboken6.isValid(card):
            card.set_busy(False)

    # ---------- 详情 ----------

    def show_board_manager(self, page: int = 0, board_id: str | None = None) -> None:
        """打开某块卡片（默认主卡片）的设备/外观编辑窗。"""
        host = getattr(self, "_board_host", None)
        if host is None:
            return
        bid = board_id or getattr(host.primary(), "board_id", None)
        if not bid:
            return
        meta = host.meta(bid) or {"name": "桌面卡片"}
        board = host.board(bid)
        key = (bid, 1 if page else 0)
        existing = self._board_dialogs.get(key)
        if existing is not None:
            try:
                existing.show(); existing.raise_(); existing.activateWindow()
            except Exception:
                pass
            return
        # parent 必须传主窗口：OverlayDialog 依赖 parent 继承置顶标志，
        # 传 None 时设置窗可能开在置顶卡片下面（看起来像"点了没反应"）
        dlg = BoardManagerDialog(
            self._all_devices, self, initial_page=page,
            store=BoardStoreView(bid), board_id=bid,
            title=("卡片外观 · 全部卡片共用" if page
                   else f"{meta.get('name', '桌面卡片')} · 设备"))
        dlg.setModal(False)
        try:
            dlg.setWindowModality(Qt.WindowModality.NonModal)
        except Exception:
            pass
        self._board_dialogs[key] = dlg

        def _bind(signal, fn):
            signal.connect(lambda *a, b=board: fn(b, *a) if b is not None else None)

        # 外观项（背景/圆角/卡片尺寸/强调色/显示项/吸附/毛玻璃/背景图）
        # 全部卡片共用：预览与保存广播到每张卡片窗口。
        # 列数/透明度/置顶/锁定/图标尺寸/设备清单仍是各卡片自己的。
        _host = getattr(self, "_board_host", None)

        def _bind_all(signal, fn):
            def _apply(*a):
                if _host is None:
                    return
                for w in _host.instances():
                    try:
                        fn(w, *a)
                    except Exception:
                        pass
            signal.connect(_apply)

        if board is not None:
            _bind(dlg.opacity_preview, lambda b, v: b.set_opacity(v, persist=False))
            _bind(dlg.columns_preview, lambda b, v: b.set_columns(v))
            _bind(dlg.topmost_preview, lambda b, t: b.set_topmost(t))
            _bind(dlg.lock_preview, lambda b, l: b.set_locked(l))
            _bind(dlg.icon_size_preview, lambda b, did, px: b.set_device_icon_size(did, px))
            for signal_name, apply_fn in _APPEARANCE_BINDINGS:
                _bind_all(getattr(dlg, signal_name), apply_fn)
            for w in _host.instances() if _host is not None else []:
                try:
                    w.set_previewing(True)
                except Exception:
                    pass

        def _finished(result) -> None:
            try:
                if page == 0 and result == QDialog.Accepted:
                    from mihomehub.core import boards_store
                    skipped = boards_store.set_devices(bid, dlg.selected_dids())
                    BoardStoreView(bid).save_order(dlg.ordered_items())
                    self._update_board_devices()
                    if getattr(self, "_board_host", None) is not None:
                        self._board_host.apply_visibility()
                    if skipped:
                        Toast.info(self, f"{len(skipped)} 台设备已属于其它卡片，已跳过", 2600)
                    else:
                        Toast.info(self, "卡片内容已更新", 2000)
            finally:
                if board is not None:
                    for w in self._board_host.instances():
                        try:
                            w.set_previewing(False)
                        except Exception:
                            pass
                self._board_dialogs.pop(key, None)
                dlg.deleteLater()

        dlg.finished.connect(_finished)
        dlg.show(); dlg.raise_(); dlg.activateWindow()

    def _import_room_into_board(self, bid: str) -> None:
        """卡片右键「绑定房间」：卡片内容绑定该房间（room_binding），并同名。

        历史 bug：曾调 host.set_devices(bid, merged)——BoardHost.set_devices
        的签名是 (devices, known_power, metrics)，bid 被当成设备列表传入，
        内部 reconcile(字符串) 抛异常又被外层 except 吞掉，绑定毫无效果。
        现在写 boards_store.set_binding 走 room_binding 一等公民机制，
        卡片名跟随房间名；设备清单由 reconcile 按房间自动增删。
        """
        from mihomehub.core import boards_store as _bs
        from mihomehub.ui.board_list_dialog import _RoomPickDialog
        rooms = sorted({(d.room_name or "").strip() for d in self._all_devices
                        if (d.room_name or "").strip()})
        if not rooms:
            Toast.info(self, "设备都没有房间归属，先在米家 App 里分好房间", 2600)
            return
        dlg = _RoomPickDialog(self, rooms)
        if not dlg.exec() or not dlg.room:
            return
        room_devs = [d for d in self._all_devices
                     if (d.room_name or "").strip() == dlg.room]
        if not room_devs:
            Toast.info(self, f"「{dlg.room}」下没有可用设备", 2600)
            return
        # 绑定 = room_binding 一等公民机制：写绑定后 reconcile 立即同步
        # 板设备（后续设备刷新也会自动跟随房间增删），卡片名改成房间名
        home = next((d.home_name for d in room_devs if d.home_name), "")
        _bs.set_binding(bid, {"home": home, "room": dlg.room})
        _bs.reconcile(self._all_devices)
        _bs.rename(bid, dlg.room)
        host = getattr(self, "_board_host", None)
        if host is not None:
            host.reload()  # invalidate + ensure(改名/新卡) + refresh(重推设备)
        Toast.info(self, f"已绑定房间「{dlg.room}」：{len(room_devs)} 台设备，卡片改名「{dlg.room}」", 2600)

    def show_board_list(self) -> None:
        """桌面管理：多卡片列表 / 新建 / 重命名 / 删除 / 显隐。"""
        host = getattr(self, "_board_host", None)
        if host is None:
            return
        dlg = getattr(self, "_board_list_dialog", None)
        if dlg is not None:
            try:
                dlg.close()
            except Exception:
                pass
        from mihomehub.core import board_store as _bs
        dlg = BoardListDialog(
            host, self._all_devices, None,
            edit_devices_cb=lambda bid: self.show_board_manager(page=0, board_id=bid),
            edit_appearance_cb=lambda bid: self.show_board_manager(page=1, board_id=bid),
            get_all=_bs.get_enabled,
            set_all=self._on_board_switch_toggled)
        self._board_list_dialog = dlg
        dlg.show(); dlg.raise_(); dlg.activateWindow()

    def _on_open_device(self, did: str) -> None:
        logger.info("open device requested: %s", did)
        device = next((d for d in self._all_devices if d.did == did), None)
        if device is None:
            return
        if is_speaker(device):
            Toast.info(self, "实体音箱仅展示列表信息，不提供控制")
            return
        if not device.online:
            # 列表里的 online 只是快照：设备可能刚上电。打开前先按云端
            # 复核一次，避免「灯已经开了却因为旧快照打不开」。
            self._recheck_online_then_open(did)
            return
        if '.camera.' in device.model:
            self._open_camera_window(device)
            return
        # 主界面卡片、托盘快捷面板、桌面卡片统一走同一个通用控制页。
        # 灯不再单独弹另一套灯窗——两套窗口的遮罩/边框不一致，用户会以为
        # 是不同功能；通用 WorkbenchPanel 已能按规格渲染开关、亮度、色温等。
        logger.info("open unified control window: %s", did)
        self._open_generic_window(device)

    def _recheck_online_then_open(self, did: str) -> None:
        device = next((d for d in self._all_devices if d.did == did), None)
        if device is None:
            return
        Toast.info(self, f"正在确认「{device.name}」状态…", 1200)
        generation = getattr(self, '_presence_generation', 0)

        def _done(flags: dict[str, bool]) -> None:
            if generation != self._presence_generation:
                return
            self._apply_presence(flags, generation=generation, clear_inflight=False)
            if not device.online:
                status = "状态未知" if device.online is None else "当前离线"
                Toast.info(self, f"「{device.name}」{status}，无法打开控制页", 2500)
                return
            self._on_open_device(did)

        def _fail(error: Exception) -> None:
            logger.warning("确认设备在线状态失败: %s", error)
            # 在线复查本身失败不等于设备离线：沿用列表快照，避免网络
            # 抖动时把本来能打开的详情页挡在门外
            if device.online:
                self._on_open_device(did)
            else:
                Toast.info(self, f"「{device.name}」当前离线，无法打开控制页", 2500)

        self._jobs.submit(
            self._service.refresh_online_flags,
            on_success=_done,
            on_error=_fail,
            priority=5,
        )

    def _open_generic_window(self, device, start_manage: bool = False):
        if not hasattr(self, '_generic_windows'):
            self._generic_windows = {}
        current = self._generic_windows.get(device.did)
        if current is not None and shiboken6.isValid(current):
            current.show()
            current.raise_()
            current.activateWindow()
            if start_manage:
                current.panel._set_mode('manage')
            return
        # 始终用顶层窗口：主窗口/卡片/托盘三个入口必须是同一个无边框控制页。
        # 挂在可见父窗口上时 Windows 会给子窗口加一层淡黑边框，观感不一致。
        dialog = GenericDeviceDialog(self._service, self._jobs, device, None,
                                     overlay=False)
        # 桌面卡片/主窗口可能是原生置顶；详情窗必须同样置顶再 raise，
        # 否则窗口虽然已 show，仍会藏在卡片下面，表现为“点卡片没反应”。
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._generic_windows[device.did] = dialog
        # 详情面板回读的温湿度、外显改动实时回写卡片
        dialog.panel.metrics_updated.connect(self._on_detail_metrics)
        dialog.panel.metrics_config_changed.connect(self._on_metrics_config_changed)
        dialog.panel.name_changed.connect(self._on_device_name_changed)
        dialog.panel.functions_changed.connect(self._on_workbench_functions_changed)
        # 详情页刚打开时补一次批量回读：列表页缓存值可能比详情页旧几秒，
        # 表现为「卡片 18.0 / 详情 22.0」两个数不一致（用户实测反馈）。
        dialog.panel.detail_ready.connect(self._on_detail_ready_refresh)
        def closed(_):
            try:
                dialog.panel.metrics_updated.disconnect(self._on_detail_metrics)
                dialog.panel.metrics_config_changed.disconnect(
                    self._on_metrics_config_changed)
                dialog.panel.name_changed.disconnect(self._on_device_name_changed)
                dialog.panel.functions_changed.disconnect(
                    self._on_workbench_functions_changed)
                dialog.panel.detail_ready.disconnect(self._on_detail_ready_refresh)
            except (TypeError, RuntimeError):
                pass
            self._generic_windows.pop(device.did, None)
            self._refresh_closed_detail(device.did)
            dialog.deleteLater()
        dialog.finished.connect(closed)
        dialog.show()
        dialog.load()
        if start_manage:
            # 灯页“编辑”直接进入编辑态：详情还在异步加载，等加载完再切，
            # 避免 _on_detail_loaded 把“外显值设置”重新隐藏。
            def _enter_manage(_detail=None):
                try:
                    if shiboken6.isValid(dialog):
                        dialog.panel._set_mode('manage')
                except RuntimeError:
                    pass
            dialog.panel.detail_ready.connect(_enter_manage)
        dialog.activateWindow()

    def show_device_diagnostics(self):
        from mihomehub.ui.diagnostic_dialog import show_device_diagnostics
        show_device_diagnostics(self, self._service, self._jobs, self._all_devices)

    def _open_camera_window(self, device):
        if not hasattr(self, '_camera_windows'):
            self._camera_windows = {}
        current = self._camera_windows.get(device.did)
        if current is not None and shiboken6.isValid(current):
            if current.isMinimized():
                current.showNormal()
            current.show()
            current.raise_()
            current.activateWindow()
            return
        dialog = DeviceDetailDialog(self._service, self._jobs, device)
        # 摄像头预览是独立窗口；桌面卡片置顶时它也必须置顶，否则被卡片盖住。
        # 主窗口的置顶位在原生层（WS_EX_TOPMOST），Qt flags 未必反映；无条件置顶。
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._camera_windows[device.did] = dialog
        def closed(_):
            self._camera_windows.pop(device.did, None)
            self._refresh_closed_detail(device.did)
            dialog.deleteLater()
        dialog.finished.connect(closed)
        dialog.load()
        dialog.show()
        dialog.activateWindow()

    def _refresh_closed_detail(self, did):
        if did in self._cards and any(d.did == did and d.online for d in self._all_devices):
            self._jobs.submit(
                lambda: self._power_transport.read_states([did])[did],
                on_success=lambda state, d=did: self._publish_power({d: state}),
                on_error=lambda exc: logger.warning("详情关闭后回读开关失败: %s", exc),
            )

    # ---------- 资源 ----------

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        # 托盘常驻时关闭窗口仅隐藏到托盘，不退出（除非走托盘"退出"）
        # 用户可在设置中关闭此行为，此时直接退出
        from mihomehub.core.settings_store import get_minimize_to_tray
        if (get_minimize_to_tray() and not self._force_quit
                and self._tray is not None and self._tray.is_available()):
            event.ignore()
            self.hide()
            self._restore_board_after_main()
            # 常驻托盘态把物理页交还系统，任务管理器占用显著下降
            from mihomehub import trim_working_set
            trim_working_set()
            return
        self._schedules.timer.stop()
        # 真正退出
        if self._all_devices:
            device_cache.save(self._all_devices, self._known_power, self._metrics)
        board = getattr(self, "_board", None)
        if board is not None:
            try:
                board.hide()
                board.close()
            except Exception:
                pass
        if self._tray is not None:
            try:
                self._tray.hide_quick()
                self._tray._tray.hide()
            except Exception:
                pass
        self._jobs.shutdown()
        super().closeEvent(event)
        # quitOnLastWindowClosed 为 False（托盘常驻需要），关闭窗口不会自动
        # 退出事件循环；关闭托盘设置时需显式退出让进程真正结束
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.quit()
