# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""托盘左键快捷窗口：设备/场景行、音频栏、小爱语音条。"""

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

import qtawesome as qta

from mihomehub.core import settings_store, tray_store
from mihomehub.core.jobs import JobExecutor
from mihomehub.core.models import DeviceInfo, is_speaker
from mihomehub.core.device_controls import device_title, device_subtitle, has_device_details, supports_card_power, tray_eligible, is_camera as is_camera_device, is_light
from mihomehub.ui.camera_play_button import CameraPlayButton
from mihomehub.core.service import MijiaService
from mihomehub.ui.power_button import PowerButton
from mihomehub.ui.si_theme import SiColors
from mihomehub.ui.toast import Toast
from mihomehub.ui.tray.audio_bar import _TrayAudioBar
from mihomehub.ui.typewriter import TypewriterPlaceholder

_SHADOW_PAD = 6
_PANEL_WIDTH = 400
_CARD_HEIGHT = 58
_LIST_HEIGHT = 310  # Keep the viewport size independent of individual card heights.


def _svg_icon(filename: str, original_color: str) -> QIcon:
    from mihomehub import resource_path
    svg = resource_path(f"mihomehub/ui/icons/{filename}").read_bytes()
    svg = svg.replace(original_color.encode("ascii"), SiColors.TEXT_SECONDARY.encode("ascii"))
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg).render(painter, QRectF(0, 0, 64, 64))
    painter.end()
    faded = QPixmap(pixmap.size())
    faded.fill(Qt.transparent)
    painter = QPainter(faded)
    painter.setOpacity(.65)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    return QIcon(faded)


class TrayQuickWindow(QDialog):
    """托盘左键弹出的快捷操作面板。"""

    manage_requested = Signal()
    speaker_changed = Signal()
    open_device_requested = Signal(str)  # did
    remove_tray_item_requested = Signal(str, str)  # kind, id

    def __init__(self, service: MijiaService, jobs: JobExecutor, parent=None, power_transport=None):
        super().__init__(parent)
        self._service = service
        self._jobs = jobs
        # 开关读写走可插拔传输层（与主窗一致）：未注入时回退到默认云轮询，
        # 保证托盘与主窗共享同一套传输，将来叠加本地 MQTT 时行为统一
        from mihomehub.core.transports import build_default_transport
        self._power_transport = power_transport or build_default_transport(service)
        self._devices: list[DeviceInfo] = []
        self._all_tray_devices: list[DeviceInfo] = []
        # 音箱池：与卡片列表分开。音频栏/语音栏代表「输出音箱」这一全局
        # 偏好（settings_store.get_default_speaker_did），不属于某个家庭的
        # 卡片集合。若跟着 _devices 一起被家庭过滤，切到没有音箱的家庭时
        # 两条栏会一起隐藏、面板高度骤减 139px，布局重排，用户看到的就是
        # 「切换家庭，整条快捷栏跳一下」。这里独立保存全部设备。
        self._all_devices: list[DeviceInfo] = []
        self._filter_home: str | None = None
        self._access_state = 'ready'
        self._known_power: dict[str, bool | None] = {}
        self._metrics: dict[str, str | None] = {}
        self._sub_labels: dict[str, QLabel] = {}
        self._sub_widths: dict[str, int] = {}
        self._columns: int = settings_store.get_tray_columns()
        self._light_control = None

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(False)
        self.hide()

        # 保存引用：retheme 必须对控件自身重设样式——子控件自身样式表
        # 优先于窗口级样式表，只设窗口级会被构造时的旧样式盖住
        self._root = QFrame(self)
        self._root.setObjectName("trayQuickPanel")
        self._root.setStyleSheet(
            "QFrame#trayQuickPanel { background: transparent; border: none; }")
        lay = QVBoxLayout(self._root)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(8)

        # 标题栏：单双列切换 + 编辑卡片
        self._drag_header = QWidget()
        self._drag_header.setStyleSheet('background: transparent;')
        self._drag_header.setCursor(Qt.ArrowCursor)
        self._drag_header.installEventFilter(self)
        header = QHBoxLayout(self._drag_header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        title = QLabel("快捷控制")
        title.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
        title.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        title.setCursor(Qt.ArrowCursor)
        title.installEventFilter(self)
        self._drag_title = title
        header.addWidget(title)
        header.addStretch(1)
        # 家庭筛选：仅一个家庭时隐藏，多家庭时点开选择
        self._home_btn = QPushButton("全部家庭")
        self._home_btn.setCursor(Qt.PointingHandCursor)
        self._home_btn.setFixedHeight(20)
        self._home_btn.setFocusPolicy(Qt.NoFocus)
        self._home_btn.setStyleSheet(
            "QPushButton { background: transparent; border: 1px solid %s;"
            " border-radius: 6px; padding: 0 6px; font-size: 8pt; color: %s; }"
            "QPushButton:hover { background: %s; }"
            "QPushButton::menu-indicator { width: 0; }"
            % (SiColors.LINE, SiColors.TEXT_SECONDARY, SiColors.BTN_HOVER))
        self._home_menu = QMenu(self._home_btn)
        self._home_menu.setFont(QFont("Microsoft YaHei UI", 10))
        self._home_menu.setMinimumWidth(160)
        self._home_menu.setStyleSheet(
            f"QMenu {{ background: {SiColors.CARD}; border: 1px solid {SiColors.LINE};"
            " border-radius: 10px; padding: 6px; font-size: 10pt; }"
            f"QMenu::item {{ color: {SiColors.TEXT_PRIMARY}; padding: 8px 16px 8px 10px;"
            " border-radius: 6px; }"
            f"QMenu::item:selected {{ background: {SiColors.BTN_HOVER}; }}")
        self._home_btn.setMenu(self._home_menu)
        self._home_btn.hide()
        header.addWidget(self._home_btn)
        # 单双列切换：图标表示当前列数，点击切换
        self._cols_btn = QPushButton()
        self._cols_btn.setFixedSize(22, 22)
        self._cols_btn.setCursor(Qt.PointingHandCursor)
        self._cols_btn.setIconSize(QSize(14, 14))
        self._cols_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 6px; }"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        self._cols_btn.setAutoDefault(False)
        self._cols_btn.setDefault(False)
        self._cols_btn.clicked.connect(self._toggle_columns)
        self._refresh_cols_btn()
        header.addWidget(self._cols_btn)
        # 编辑快捷项：与空态文案「点击右上角编辑图标添加」对应；点击打开
        # 托盘快捷项管理（勾选设备/场景），此前这个入口被漏掉了。
        self._edit_btn = QPushButton()
        self._edit_btn.setFixedSize(22, 22)
        self._edit_btn.setCursor(Qt.PointingHandCursor)
        self._edit_btn.setIconSize(QSize(14, 14))
        self._edit_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 6px; }"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        self._edit_btn.setAutoDefault(False)
        self._edit_btn.setDefault(False)
        self._refresh_edit_btn()
        self._edit_btn.clicked.connect(self.manage_requested.emit)
        header.addWidget(self._edit_btn)
        lay.addWidget(self._drag_header)

        # 滚动列表：列数可切换（1/2），可见行数固定 4 行
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        # Keep card/icon proportions while giving the expanded panel more room.
        self._scroll.setFixedHeight(_LIST_HEIGHT)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: transparent; width: 6px; margin: 0 2px 0 0; }"
            f"QScrollBar::handle:vertical {{ background: {SiColors.SCROLLBAR}; border-radius: 3px; min-height: 30px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {SiColors.SCROLLBAR_HOVER}; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }")
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._host = QWidget()
        self._host.setStyleSheet("background: transparent;")
        self._list_lay = QVBoxLayout(self._host)
        self._list_lay.setContentsMargins(0, 0, 0, 0)
        self._list_lay.setSpacing(6)
        self._scroll.setWidget(self._host)
        lay.addWidget(self._scroll, stretch=1)

        self._empty = QLabel("暂无卡片\n点击右上角编辑图标添加")
        self._empty.setFont(QFont('Microsoft YaHei UI', 9))
        self._empty.setWordWrap(True)
        self._empty.setAlignment(Qt.AlignCenter)
        self._empty.setStyleSheet(f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        self._empty.hide()
        # 空状态提示放进滚动区内部，而不是与滚动区互斥显隐：
        # 此前 _scroll.hide() 会把固定 310px 的列表空间整个收回，
        # stretch=1 的伸展空间转给空状态标签，把「快捷控制」行和
        # 下面的音频栏/语音栏整体推下去——用户看到的就是切换家庭后
        # 内容整体下移（窗口几何冻结拦不住内部布局重排）。
        # 滚动区改为常驻占位后，空间分配恒定，切换家庭只有内容变化。
        self._list_lay.addWidget(self._empty, stretch=1)
        self._speaker_hint = QLabel()
        self._speaker_hint.setFont(QFont('Microsoft YaHei UI', 9))
        self._speaker_hint.setWordWrap(True)
        self._speaker_hint.setAlignment(Qt.AlignCenter)
        self._speaker_hint.setStyleSheet(f'color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;')
        self._speaker_hint.hide()
        lay.addWidget(self._speaker_hint)

        # 底部小爱输入条：有小爱音箱才显示，复用主页悬浮球同款交互
        self._voice_frame = QFrame()
        self._voice_frame.setObjectName("voiceInputBar")
        self._voice_frame.setFixedHeight(36)
        self._voice_frame.setStyleSheet(
            f"QFrame#voiceInputBar {{ background: {SiColors.FLOAT_SURFACE}; border: 1px solid {SiColors.FLOAT_BORDER}; border-radius: 18px; }}")
        voice_lay = QHBoxLayout(self._voice_frame)
        voice_lay.setContentsMargins(10, 4, 10, 4)
        self._voice_edit = QLineEdit()
        self._voice_edit.setFont(QFont("Microsoft YaHei UI", 9))
        self._voice_edit.setStyleSheet(f"QLineEdit {{ background: transparent; border: none; color: {SiColors.TEXT_PRIMARY}; }}")
        self._voice_edit.installEventFilter(self)
        self._voice_edit.returnPressed.connect(self._emit_voice)
        voice_lay.addWidget(self._voice_edit)
        send_btn = QPushButton()
        send_btn.setFixedSize(28, 28)
        send_btn.setIcon(qta.icon('mdi.keyboard-outline', color=SiColors.ON_THEME_TEXT))
        send_btn.setIconSize(QSize(24, 24))
        send_btn.setAccessibleName("发送小爱指令")
        send_btn.setCursor(Qt.PointingHandCursor)
        send_btn.setAutoDefault(False)
        send_btn.setStyleSheet(
            f"QPushButton {{ background: {SiColors.THEME}; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {SiColors.THEME_HOVER}; }}"
            f"QPushButton:pressed {{ background: {SiColors.THEME_PRESSED}; }}")
        send_btn.clicked.connect(self._emit_voice)
        voice_lay.addWidget(send_btn)
        self._voice_frame.hide()
        # 占位打字机与主页悬浮球共用同一实现：常量、节奏、停留
        self._hint_full = "对小爱输入“打开卧室灯”，回车执行"
        self._typewriter = TypewriterPlaceholder(self._voice_edit, self._hint_full)

        # 底部输入框：占满宽度
        lay.addWidget(self._voice_frame)

        # 音箱音频控制栏：不放在设备卡片内，顶部单独界面
        self._audio_bar = _TrayAudioBar(service, jobs, self)
        self._audio_bar.speaker_requested.connect(self._show_speaker_menu)

        self._panel = QFrame(self)
        self._panel.setObjectName("trayUnifiedPanel")
        self._panel.setStyleSheet(
            f"QFrame#trayUnifiedPanel {{ background: {SiColors.CARD}; border: 1px solid {SiColors.LINE}; border-radius: 14px; }}")
        # Paint the window shadow ourselves. A graphics effect on this whole
        # live subtree caches its children and can retain the light scrim when
        # pages switch in a Windows translucent tool window.
        self._separator = QFrame()
        self._separator.setFixedHeight(1)
        self._separator.setStyleSheet("background: transparent; border: none;")
        self._separator.hide()
        divider_row = QHBoxLayout()
        divider_row.setContentsMargins(14, 0, 14, 0)
        divider_row.addStretch(3)
        divider_row.addWidget(self._separator, 14)
        divider_row.addStretch(3)
        self._overview_page = QWidget(self._panel)
        self._overview_page.setAttribute(Qt.WA_TranslucentBackground)
        self._page_stack = QStackedLayout(self._panel)
        self._page_stack.setContentsMargins(0, 0, 0, 0)
        self._page_stack.addWidget(self._overview_page)
        self._outer_lay = QVBoxLayout(self._overview_page)
        self._outer_lay.setContentsMargins(0, 0, 0, 0)
        self._outer_lay.setSpacing(0)
        self._outer_lay.addWidget(self._audio_bar)
        self._outer_lay.addLayout(divider_row)
        self._outer_lay.addWidget(self._root)
        window_lay = QVBoxLayout(self)
        window_lay.setContentsMargins(_SHADOW_PAD, _SHADOW_PAD, _SHADOW_PAD, _SHADOW_PAD)
        window_lay.addWidget(self._panel)
        self.resize(_PANEL_WIDTH + 2 * _SHADOW_PAD, 480 + 2 * _SHADOW_PAD)
        self.setMinimumSize(280 + 2 * _SHADOW_PAD, 280 + 2 * _SHADOW_PAD)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._tray_dids: list[str] = tray_store.load()
        # 设备顺序缓存：呼出时从 tray_store 刷新（见 _rebuild / show_near_tray）
        self._tray_order: list[dict] | None = None
        # 弹窗位置与点击外部隐藏
        self._target_pos: QPoint | None = None
        self._pointer_has_entered = False
        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(300)
        self._leave_timer.timeout.connect(self._hide_after_pointer_leave)
        self._outside_filter_installed = False
        self._tray_visible: bool = False  # 显式呼出状态（Tool 窗口失焦时 isVisible 会误报 False）
        self._drag_start_global = None
        self._drag_start_pos = None
        self._dragging = False
        self._audio_drag_handle = self._make_drag_handle(self._audio_bar)
        self._audio_bar._drag_header.layout().addSpacing(16)
        self._quick_drag_handle = self._make_drag_handle(self._drag_header)
        header.insertWidget(2, self._quick_drag_handle)
        self._drag_surfaces = (self._drag_header, self._drag_title,
                               self._audio_bar._drag_header,
                               self._audio_drag_handle, self._quick_drag_handle)
        for surface in self._drag_surfaces:
            surface.setCursor(Qt.ArrowCursor)
            surface.installEventFilter(self)
        # Include the padding above the audio header: it is the visual top bar.
        for surface in (self, self._panel, self._audio_bar):
            surface.installEventFilter(self)

    def _make_drag_handle(self, parent):
        handle = QLabel(parent)
        handle.setFixedSize(16, 16)
        handle.setPixmap(_svg_icon('tray-move.svg', '#666666').pixmap(16, 16))
        handle.setStyleSheet('background: transparent; border: none;')
        handle.setAccessibleName('拖动调整浮窗位置')
        return handle

    def paintEvent(self, event):
        painter = QPainter(self)
        # Clear the layered window backing store, including transparent gaps.
        # Child-only updates are insufficient when returning from the scrim.
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        panel = QRectF(self._panel.geometry())
        # 双层自然影：外层大而极淡，内层贴近收边，避免塑料硬边
        for spread in range(_SHADOW_PAD, 0, -1):
            painter.setBrush(QColor(0, 0, 0, 2 + _SHADOW_PAD - spread))
            painter.drawRoundedRect(panel.adjusted(-spread, -spread, spread, spread),
                                    14 + spread, 14 + spread)
        painter.setBrush(QColor(0, 0, 0, 18))
        painter.drawRoundedRect(panel.adjusted(-1, 2, 1, 3), 15, 15)
        painter.setBrush(QColor(SiColors.CARD))
        painter.drawRoundedRect(panel, 14, 14)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QColor(SiColors.LINE))
        painter.drawRoundedRect(panel.adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        painter.end()

    def is_explicitly_visible(self) -> bool:
        """显式呼出状态（Tool 窗口失焦时 isVisible 会误报 False）。"""
        return self._tray_visible

    def _refresh_cols_btn(self) -> None:
        """图标与提示跟随当前列数：单列=竖排列表图标，双列=格子图标。"""
        if self._columns == 1:
            icon_file = "tray-single-column.svg"
            tip = "当前：列表（单列）显示，点击切换格子（双列）"
        else:
            icon_file = "tray-layout.svg"
            tip = "当前：格子（双列）显示，点击切换列表（单列）"
        self._cols_btn.setIcon(_svg_icon(icon_file, SiColors.TEXT_PRIMARY))
        self._cols_btn.setAccessibleName(tip)

    def _toggle_columns(self) -> None:
        # 明确在「单列(列表) / 双列(格子)」间循环，并以当前列数为准：配置里残留
        # 3 列等异常值时，旧写法会算成 1/2，按钮看起来怎么点都停在列表态。
        self._columns = 2 if self._columns == 1 else 1
        settings_store.set_tray_columns(self._columns)
        self._refresh_cols_btn()
        self._rebuild()
        self._sync_tray_height()
        self._panel.update()

    def _refresh_home_menu(self) -> None:
        """按全量设备重建家庭下拉；只有一个家庭时隐藏按钮。"""
        homes = sorted({d.home_name for d in self._all_tray_devices if d.home_name})
        if len(homes) <= 1:
            self._filter_home = None
            self._home_btn.hide()
            self._home_btn.setText("全部家庭")
            return
        self._home_menu.clear()
        act = self._home_menu.addAction("全部家庭")
        act.triggered.connect(lambda _c=False: self._set_home_filter(None))
        self._home_menu.addSeparator()
        for h in homes:
            a = self._home_menu.addAction(h)
            a.triggered.connect(lambda _c=False, v=h: self._set_home_filter(v))
        self._home_btn.setText(self._filter_home or "全部家庭")
        self._home_btn.show()

    def _set_home_filter(self, home: str | None) -> None:
        # 过滤只应改变列表内容：整个面板的位置/高度必须冻结。
        # 此前虽然跳过了本方法末尾的 _sync_tray_height，但 _update_audio_bar /
        # _update_voice_bar 内部仍会调用它；高度一变（音箱栏显示/隐藏）就会
        # 保持底边贴托盘、把顶边往下推 —— 用户看到的就是「切换家庭，快捷
        # 控制栏整体向下移动」。这里用抑制标志彻底挡掉重叠的高度重算。
        was_open = bool(self.isVisible() or getattr(self, "_tray_visible", False))
        frozen = self.geometry()
        self._filter_home = home
        self._devices = [d for d in self._all_tray_devices
                         if home is None or d.home_name == home]
        self._suppress_height_sync = True
        try:
            self._refresh_home_menu()
            self._rebuild()
            self._update_audio_bar()
            self._update_voice_bar()
        finally:
            self._suppress_height_sync = False
        # 已呼出：恢复原几何，位置与尺寸完全不动；未呼出：按常规预算高度
        if was_open:
            self.setGeometry(frozen)
        else:
            self._sync_tray_height()
        self._panel.update()

    def set_devices(self, devices: list[DeviceInfo], known_power: dict[str, bool | None]) -> None:
        """由主窗口在设备列表刷新后调用，传入全量设备与开关记忆。"""
        self._all_devices = list(devices)
        self._all_tray_devices = [d for d in devices if tray_eligible(d)]
        self._refresh_home_menu()
        self._devices = [d for d in self._all_tray_devices
                         if self._filter_home is None or d.home_name == self._filter_home]
        if self._light_control is not None and not any(
                d.did == self._light_control.device.did and d.online for d in self._devices):
            self._light_control.reject()
        self._known_power = dict(known_power)
        self._tray_dids = tray_store.load()
        self._tray_order = tray_store.load_order()
        self._update_audio_bar()
        self._update_voice_bar()
        if self.isVisible():
            self._rebuild()
            # 不再 adjustSize——它会按 sizeHint 漏算语音条/音频栏，导致窗口逐次缩短

    def set_access_state(self, state):
        self._access_state = state
        if state != 'ready' and self._light_control is not None:
            self._light_control.reject()
        self._drag_header.setVisible(state == 'ready')
        self._update_audio_bar()
        self._update_voice_bar()
        self._rebuild()

    def set_metrics(self, metrics: dict[str, str | None]) -> None:
        """主窗口温湿度读数同步：更新内存并就地刷新可见行副标题。"""
        import shiboken6

        if not shiboken6.isValid(self):
            return
        self._metrics = dict(metrics)
        if not self.isVisible():
            return
        for did, text in metrics.items():
            sub = self._sub_labels.get(did)
            if sub is None or not shiboken6.isValid(sub):
                continue
            dev = next((d for d in self._devices if d.did == did), None)
            if dev is None:
                continue
            sub_text = self._sub_for(dev, text)
            self._set_elided(sub, sub_text, self._sub_widths.get(did))

    def _sub_for(self, dev, metrics) -> str:
        """按桌面卡片显示项设置生成副标题（房间/指标/状态同源）。"""
        from mihomehub.core import board_store
        return device_subtitle(
            dev, metrics, self._known_power,
            show_room=board_store.get_show_room(),
            show_metric=board_store.get_show_metric(),
            show_status=board_store.get_show_status())

    def _update_voice_bar(self) -> None:
        from mihomehub.core.availability import speaker_hint
        ready = self._access_state == 'ready'
        has_speaker = ready and any(is_speaker(d) and d.online for d in self._all_devices)
        hint = speaker_hint(self._all_devices) if ready else ''
        self._speaker_hint.setText(hint)
        self._speaker_hint.setVisible(bool(hint))
        was_visible = self._voice_frame.isVisible()
        self._voice_frame.setVisible(has_speaker)
        if has_speaker and self.isVisible():
            # 仅在由隐藏变显示或尚未启动时才开跑，避免轮询 set_devices 每 5s 重置打字
            if not was_visible or not self._typewriter.is_active():
                # 若正处于 1.8s 停留期（timer 已停但占位为全句），不打断
                if self._voice_edit.placeholderText() != self._hint_full:
                    self._typewriter.start()
        else:
            self._typewriter.stop(clear=True)
        self._sync_tray_height()

    def _pick_speaker(self) -> DeviceInfo | None:
        """输出音箱：设置的默认音箱（在线时）优先，否则第一个在线音箱。"""
        if self._access_state != 'ready':
            return None
        pref = settings_store.get_default_speaker_did()
        if pref:
            for d in self._all_devices:
                if d.did == pref and is_speaker(d) and d.online:
                    return d
        return next((d for d in self._all_devices if is_speaker(d) and d.online), None)

    def _update_audio_bar(self) -> None:
        # 有在线小爱音箱时显示音频控制栏；无则隐藏
        speaker = self._pick_speaker()
        if speaker is not None:
            self._audio_bar.set_speaker(speaker.did, speaker.name)
        else:
            self._audio_bar.set_speaker(None)
        self._quick_drag_handle.setVisible(speaker is None)
        self._sync_tray_height()

    def _show_speaker_menu(self) -> None:
        menu = QMenu(self)
        menu.setWindowFlag(Qt.FramelessWindowHint, True)
        menu.setWindowFlag(Qt.NoDropShadowWindowHint, True)
        menu.setAttribute(Qt.WA_TranslucentBackground, True)
        menu.setFont(QFont("Microsoft YaHei UI", 10))
        menu.setMinimumWidth(180)
        menu.setStyleSheet(
            f"QMenu {{ background: {SiColors.CARD}; border: 1px solid {SiColors.LINE};"
            " border-radius: 10px; padding: 6px; font-size: 10pt; }"
            f"QMenu::item {{ color: {SiColors.TEXT_PRIMARY}; padding: 8px 16px 8px 10px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: {SiColors.BTN_HOVER}; }}"
            f"QMenu::item:disabled {{ color: {SiColors.TEXT_DISABLED}; }}")
        pref = settings_store.get_default_speaker_did()
        options = [("", "自动（第一个在线音箱）", True)]
        speakers = sorted((d for d in self._all_devices if is_speaker(d)),
                          key=lambda d: (not d.online, d.name, d.did))
        options.extend((d.did, f"{d.name}（{d.room_name}）" + (" · 离线" if not d.online else ""),
                        d.online) for d in speakers)
        for did, label, online in options:
            action = menu.addAction(label)
            action.setFont(menu.font())
            action.setEnabled(online)
            if did == pref:
                action.setIcon(qta.icon('mdi.check', color=SiColors.THEME_DIM))
            action.triggered.connect(lambda _, value=did: self._select_speaker(value))
        button = self._audio_bar._speaker_btn
        self._leave_timer.stop()
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()) + QPoint(0, 6))
        menu.deleteLater()
        if not self.underMouse():
            self._leave_timer.start()

    def _select_speaker(self, did: str) -> None:
        if did and not any(d.did == did and is_speaker(d) and d.online for d in self._all_devices):
            return
        settings_store.set_default_speaker_did(did)
        self._update_audio_bar()
        self.speaker_changed.emit()

    def _sync_tray_height(self) -> None:
        # 切换家庭/房间等交互期间冻结高度，避免面板跳动（见 _set_home_filter）
        if getattr(self, "_suppress_height_sync", False):
            return
        if self._light_control is not None:
            return
        # 确定性计算窗口高度，不依赖 adjustSize（隐藏态会漏算语音条/音频栏）：
        # 由各固定子控件高度累加，显隐结果一致，呼出前即可得到正确尺寸避免闪烁；
        # 已显示时外扩并保持底部贴边，避免语音/音频栏显隐挤压卡片
        if self._access_state != 'ready':
            self.setMinimumHeight(140 + 2 * _SHADOW_PAD)
            self.resize(self.width(), 140 + 2 * _SHADOW_PAD)
            return
        self.setMinimumHeight(280 + 2 * _SHADOW_PAD)
        self._separator.setVisible(not self._audio_bar.isHidden())
        self._root.layout().setContentsMargins(12, 4 if not self._audio_bar.isHidden() else 8, 12, 10)
        audio_h = 0
        if not self._audio_bar.isHidden():
            ah = self._audio_bar.sizeHint().height()
            audio_h = (ah if ah > 0 else 96) + 1  # 外层 spacing
        voice_h = 36 + 8 if not self._voice_frame.isHidden() else 0  # 36 + 间距10
        # 根面板：标题 + 固定列表区域 + 内容边距和间距
        root_margins = self._root.layout().contentsMargins()
        root_h = 26 + _LIST_HEIGHT + root_margins.top() + root_margins.bottom() + 16
        h = audio_h + root_h + voice_h + (36 if not self._speaker_hint.isHidden() else 0) + 2 * _SHADOW_PAD
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            max_h = screen.availableGeometry().height() - 20
            h = min(h, max_h)
        h = max(h, self.minimumHeight())
        if abs(h - self.height()) < 2:
            return
        if self._tray_visible:
            self.resize(self.width(), h)
            geo = self.geometry()
            # 顶边固定：内容增减（音箱离线等）不再把整个面板推上推下。
            # 仅当底部越过屏幕工作区时才向上让位。
            #
            # 让位基准必须与 _popup_position / _clamp_position 用同一个
            # 底边（availableGeometry().bottom() + 1）。此前这里写 -10，
            # 与呼出位置的 +1 相差 11px：只要高度真的重算一次，窗口就会
            # 被凭空上顶 11px —— 用户看到的就是「面板跳一下」。
            new_y = geo.y()
            from PySide6.QtGui import QGuiApplication
            scr = self.screen() or QGuiApplication.primaryScreen()
            if scr is not None:
                limit_bottom = scr.availableGeometry().bottom() + 1
                if new_y + h > limit_bottom:
                    new_y = limit_bottom - h
            if new_y != geo.y():
                self.move(geo.x(), new_y)
        else:
            self.resize(self.width(), h)

    def _emit_voice(self) -> None:
        text = self._voice_edit.text().strip()
        if not text:
            return
        speaker = self._pick_speaker()
        if speaker is None:
            return
        # 设置的默认音箱不在线/不在列表 → 已回退：提示里说明，并把
        # 设置回退为「自动」（否则偏好一直指向离线设备，每次都要回退）
        pref = settings_store.get_default_speaker_did()
        fallback_note = ""
        if pref and pref != speaker.did:
            fallback_note = f"（首选音箱离线，已由「{speaker.name}」代答）"
            settings_store.set_default_speaker_did("")
        self._voice_edit.clear()
        self._jobs.submit(
            lambda: self._service.run_action(speaker.did, "execute-text-directive", [text]),
            on_success=lambda _, note=fallback_note, did=speaker.did: self._on_voice_success(text, note, did),
            on_error=lambda e: self._on_voice_error(e),
        )

    def _on_voice_success(self, text: str, fallback_note: str = "", did: str = "") -> None:
        # 主题切换会整窗 deleteLater 重建；旧窗口在途命令的回调先校验存活
        if not shiboken6.isValid(self):
            return
        self._audio_bar.refresh_after_command(did)
        from mihomehub.ui.toast import Toast
        Toast.info(self, f"已告诉小爱同学：{text}{fallback_note}", 3000)

    def _on_voice_error(self, err: Exception) -> None:
        if not shiboken6.isValid(self):
            return
        from mihomehub.ui.toast import Toast
        Toast.info(self, f"执行失败：{err}", 4000)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, '_audio_bar', None) and event.type() == QEvent.Resize:
            # Include the panel's 1px inset: visible top/right gaps are both 12px.
            self._audio_drag_handle.move(self._audio_bar.width() - 27, 11)
        drag_surface = obj in getattr(self, '_drag_surfaces', (
            getattr(self, '_drag_header', None), getattr(self, '_drag_title', None)))
        if self._light_control is not None:
            drag_surface = obj in (self._light_control._header, self._light_control._title,
                                   self._light_control._power_text)
        if self._light_control is None and obj in (self, getattr(self, '_panel', None), getattr(self, '_audio_bar', None)) and event.type() in (
                QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease):
            header = (self._audio_bar._drag_header if not self._audio_bar.isHidden() else self._drag_header)
            bottom = header.mapTo(self, QPoint(0, header.height())).y()
            y = self.mapFromGlobal(event.globalPosition().toPoint()).y()
            drag_surface = self._drag_start_global is not None or _SHADOW_PAD <= y <= bottom
        if drag_surface:
            kind = event.type()
            if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._drag_start_global = event.globalPosition().toPoint()
                self._drag_start_pos = self.pos()
                self._leave_timer.stop()
                event.accept()
                return True
            if kind == QEvent.MouseMove and self._drag_start_global is not None and event.buttons() & Qt.LeftButton:
                from PySide6.QtWidgets import QApplication
                from PySide6.QtGui import QGuiApplication
                delta = event.globalPosition().toPoint() - self._drag_start_global
                if self._dragging or delta.manhattanLength() >= QApplication.startDragDistance():
                    self._dragging = True
                    screen = QGuiApplication.screenAt(event.globalPosition().toPoint()) or self.screen()
                    self.move(self._clamp_position(self._drag_start_pos + delta, screen))
                event.accept()
                return True
            if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self._drag_start_global is not None:
                if self._dragging:
                    self._save_position()
                self._drag_start_global = self._drag_start_pos = None
                self._dragging = False
                event.accept()
                return True
        if obj is getattr(self, "_voice_edit", None) and event.type() == event.Type.KeyPress and event.key() == Qt.Key_Escape:
            self._voice_edit.clear()
            return True
        if not self.isVisible():
            return super().eventFilter(obj, event)
        # 只监听失活事件（点击托盘图标、切到其他应用/桌面），不监听全局
        # MouseButtonPress——点击托盘图标本身就是窗口外点击，若用 MouseButtonPress
        # 判断窗口外会与呼出竞态，造成"开了又关/闪烁"
        et = event.type()
        if et in (QEvent.WindowDeactivate, QEvent.ApplicationDeactivate):
            if not self.underMouse():
                QTimer.singleShot(20, self._maybe_hide_on_deactivate)
            return super().eventFilter(obj, event)
        return super().eventFilter(obj, event)

    def _maybe_hide_on_deactivate(self) -> None:
        import shiboken6

        if not shiboken6.isValid(self) or not self.isVisible() or self._dragging:
            return
        # 只有真正失活且鼠标不在托盘窗口内才隐藏
        if self.isActiveWindow() or self.underMouse():
            return
        # 若当前激活窗口是本应用的其他窗口（主窗口/管理对话框/设备详情），
        # 则不应隐藏托盘——用户只是切到了我方另一个窗口
        from PySide6.QtWidgets import QApplication
        active = QApplication.activeWindow()
        if active is not None and active is not self:
            # 管理对话框/详情是顶层窗口，主窗口也可能是，需判断是否同属本应用
            top = active.window()
            if top is not None and top is not self:
                return
        if not self._pointer_has_entered:
            if not self._leave_timer.isActive():
                self._leave_timer.start()
            return
        self.hide()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._pointer_has_entered = True
        self._leave_timer.stop()
        self._leave_timer.setInterval(300)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._pointer_has_entered and not self._dragging:
            self._leave_timer.start()
        super().leaveEvent(event)

    def _hide_after_pointer_leave(self) -> None:
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication
        if self._light_control is not None:
            return  # Adjusting a light stays open until Return or outside activation.
        if not self.isVisible() or self._dragging or self.frameGeometry().contains(QCursor.pos()):
            return
        if QApplication.activePopupWidget() is not None:
            self._leave_timer.start()
            return
        if QApplication.mouseButtons() != Qt.NoButton:
            self._leave_timer.start()
            return
        self.hide()

    def _resume_voice_placeholder(self) -> None:
        """窗口真正显示后补启动语音条打字机。

        show_near_tray 里 _update_voice_bar 发生在 show() 之前，此时
        isVisible() 为 False，占位被 stop(clear=True) 清空；只在这里补启。
        """
        if (self._access_state == 'ready' and self._voice_frame.isVisible()
                and not self._typewriter.is_active()
                and self._voice_edit.placeholderText() != self._hint_full):
            self._typewriter.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 延迟安装，避免托盘那一下 MouseButtonPress 立刻又触发隐藏
        self._resume_voice_placeholder()
        QTimer.singleShot(120, self._install_outside_filter)

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._light_control is not None:
            self._light_control.reject()
        self._tray_visible = False
        self._drag_start_global = self._drag_start_pos = None
        self._dragging = False
        self._pointer_has_entered = False
        self._leave_timer.stop()
        self._typewriter.stop()
        self._remove_outside_filter()
        super().hideEvent(event)

    def show_light_controls(self, device):
        from mihomehub.core.device_controls import is_light
        if self._access_state != 'ready' or not device.online or not is_light(device) or not has_device_details(device):
            return False
        if self._light_control is not None:
            self._light_control.reject()
        from mihomehub.ui.light_controls import LightControlDialog
        backdrop = self._overview_page.grab()
        pane = LightControlDialog(self._service, self._jobs, device, self._panel, embedded=True)
        pane.set_backdrop(backdrop)
        self._light_control = pane
        self._page_stack.addWidget(pane)
        self._overview_page.setEnabled(False)
        self._overview_page.setUpdatesEnabled(False)
        self._page_stack.setCurrentWidget(pane)
        self._overview_page.hide()
        # Keep the live page out of the translucent native window altogether.
        # Background polling can rebuild rows while the editor is open; none
        # of those widgets may contribute to this window's backing store.
        self._page_stack.removeWidget(self._overview_page)
        self._overview_page.setParent(None)
        pane.raise_()
        self._panel.update()
        for surface in (pane._header, pane._title, pane._power_text):
            surface.installEventFilter(self)
        pane.power_changed.connect(lambda state: self._apply_power({device.did: state}))
        def finished(_):
            if self._light_control is pane:
                self._light_control = None
                self._page_stack.insertWidget(0, self._overview_page)
                self._page_stack.setCurrentWidget(self._overview_page)
                self._overview_page.setUpdatesEnabled(True)
                self._overview_page.setEnabled(True)
                self._page_stack.removeWidget(pane)
                pane.deleteLater()
                self._panel.update()
                self.update()  # Invalidate the complete native surface as well.
        pane.finished.connect(finished)
        self._leave_timer.stop()
        pane._close_button.setFocus()
        pane.load()
        return True

    def _install_outside_filter(self) -> None:
        import shiboken6

        if not shiboken6.isValid(self) or self._outside_filter_installed:
            return
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._outside_filter_installed = True

    def _remove_outside_filter(self) -> None:
        if not self._outside_filter_installed:
            return
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        self._outside_filter_installed = False

    def refresh_power(self, dids: list[str]) -> None:
        if not dids:
            return
        self._jobs.submit(
            lambda: self._power_transport.read_states(dids),
            on_success=self._apply_power,
            on_error=lambda _: None,
        )

    def _apply_power(self, states: dict[str, bool | None]) -> None:
        import shiboken6

        if not shiboken6.isValid(self):
            return
        for did, st in states.items():
            self._known_power[did] = st
        for dev in self._devices:
            if dev.switch_channels and dev.did in self._sub_labels:
                self._set_elided(self._sub_labels[dev.did],
                    self._sub_for(dev, self._metrics.get(dev.did)),
                    self._sub_widths.get(dev.did))
        # 遍历 QGridLayout 直接子项
        grid = getattr(self, "_grid", None)
        if grid is None:
            return
        for did, st in states.items():
            for i in range(grid.count()):
                w = grid.itemAt(i).widget()
                if w is not None and getattr(w, "_did", None) == did:
                    btn = getattr(w, "_power_btn", None)
                    if btn is not None:
                        btn.set_state(st)
                    break

    def update_power_states(self, states: dict[str, bool | None]) -> None:
        """轮询回传：只就地改按钮与副标题，不重建整个列表。

        主窗口每 5 秒轮询一次，若每次都 set_devices→_rebuild，托盘
        快捷窗会整列表重建：滚动位置复位、悬停行被替换、视觉闪烁。
        """
        self._apply_power(states)

    def _rebuild(self) -> None:
        self._destroy_grid()
        if self._access_state != 'ready':
            from mihomehub.core.availability import MESSAGES
            self._empty.setText(MESSAGES[self._access_state])
            self._empty.show()
            self._scroll.show()
            return
        self._empty.setText('暂无卡片\n点击右上角编辑图标添加')
        dids = getattr(self, "_tray_dids", None)
        if dids is None:
            dids = self._tray_dids = tray_store.load()
        order = getattr(self, "_tray_order", None)
        if order is None:
            order = self._tray_order = tray_store.load_order()
        lookup = {d.did: d for d in self._devices}
        did_set = set(dids)
        # 设备按 order 排序；不在 order 里的（异常文件兜底）追加末尾
        rows: list[QFrame] = []
        seen: set[str] = set()
        for item in order:
            t, i = item["type"], item["id"]
            if t == "device" and i in did_set and lookup.get(i) is not None:
                rows.append(self._make_row(lookup[i]))
            else:
                continue
            seen.add(i)
        for d in dids:
            if d not in seen and lookup.get(d) is not None:
                rows.append(self._make_row(lookup[d]))
                seen.add(d)
        if not rows:
            self._empty.show()
            self._scroll.show()
            return
        self._empty.hide()
        self._scroll.show()
        # 使用 QGridLayout + setColumnStretch 强制各列等宽，单卡也能保持列宽
        cols = self._columns
        self._grid = QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        for c in range(cols):
            self._grid.setColumnStretch(c, 1)
        self._grid.setHorizontalSpacing(6)
        self._grid.setVerticalSpacing(6)
        for idx, row in enumerate(rows):
            self._grid.addWidget(row, idx // cols, idx % cols)
        self._list_lay.addLayout(self._grid)
        self._list_lay.addStretch(1)
        online_dids = [d for d in dids if lookup.get(d) and lookup[d].online and self._known_power.get(d) is None]
        online_dids += [child for d in dids if lookup.get(d) and lookup[d].online
                        for child in lookup[d].switch_channels
                        if lookup.get(child) and lookup[child].online]
        online_dids = list(dict.fromkeys(online_dids))
        if online_dids:
            self.refresh_power(online_dids)

    def _destroy_grid(self) -> None:
        grid = getattr(self, "_grid", None)
        if grid is None:
            return
        # 移除 _list_lay 中的 grid 布局项
        for i in range(self._list_lay.count()):
            item = self._list_lay.itemAt(i)
            if item and item.layout() is grid:
                self._list_lay.takeAt(i)
                break
        # 清理 grid 中的 widget
        while grid.count():
            it = grid.takeAt(0)
            if w := it.widget():
                w.deleteLater()
        grid.deleteLater()
        self._grid = None
        self._sub_labels.clear()
        self._sub_widths.clear()
        # 移除多余的 stretch
        for i in range(self._list_lay.count() - 1, -1, -1):
            item = self._list_lay.itemAt(i)
            if item and item.spacerItem():
                self._list_lay.takeAt(i)
                break

    def _card_text_width(self, has_power: bool) -> int:
        """卡片文本列的可用宽度（窗口宽固定，各边距确定，可直接算出）。

        卡片内文本不省略时 QLabel 最小宽取整段文本，温湿度+开关会把
        列宽撑爆、整个网格溢出面板；所有文本都按此宽度省略兜底。
        """
        # 根面板左右边距 24 + 列间距 6×(cols-1)，滚动条不占宽度
        inner = self.width() - 2 * _SHADOW_PAD - 24 - 6 * (self._columns - 1)
        col = inner / self._columns
        # 卡片左右边距 20 + 状态点 6 + 间距 10；有开关时再留 28+10
        return max(36, round(col - 20 - 6 - 10 - (38 if has_power else 0)))

    @staticmethod
    def _set_elided(label: QLabel, text: str, width: int | None) -> None:
        """按可用宽度省略显示文本，不显示悬停文字。"""
        if width is None:
            label.setText(text)
        else:
            label.setText('\n'.join(label.fontMetrics().elidedText(
                line, Qt.ElideRight, width) for line in text.split('\n')))
        label.setToolTip("")

    def _make_row(self, dev: DeviceInfo) -> QFrame:
        row = QFrame()
        row.setObjectName("trayRow")
        row.setAttribute(Qt.WA_StyledBackground, True)
        row.setFixedHeight(_CARD_HEIGHT)
        from PySide6.QtWidgets import QSizePolicy
        row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row.setStyleSheet(
            f"QFrame#trayRow {{ background: {SiColors.TRAY_CARD}; border: none; border-radius: 9px; }}"
            f"QFrame#trayRow:hover {{ background: {SiColors.TRAY_CARD_HOVER}; }}")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(10)

        status = QLabel()
        status.setFixedSize(6, 6)
        status.setStyleSheet(
            f"background: {SiColors.ONLINE if dev.online else SiColors.OFFLINE_SUB}; border-radius: 3px;")
        lay.addWidget(status)

        known = self._known_power.get(dev.did) if supports_card_power(dev) else None
        is_camera = is_camera_device(dev)
        avail = self._card_text_width(known is not None or is_camera)

        text_col = QVBoxLayout()
        adjustable_light = is_light(dev) and has_device_details(dev)
        if is_camera or adjustable_light:
            text_col.setContentsMargins(0, 8, 0, 0)
        text_col.setSpacing(2)
        name = QLabel()
        name.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Medium))
        name.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY if dev.online else SiColors.OFFLINE_TEXT}; background: transparent; font-size: 9pt; font-weight: 500;")
        # 水平 Ignored：布局可无限压缩标签，文本绝不可能把列撑宽
        # （setMinimumWidth(0) 无效——qSmartMinSize 只认 >0 的显式最小宽）
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._set_elided(name, device_title(dev), avail)
        # 副标题：在线仅显示房间（+温湿度），离线才追加“· 离线”
        metrics = self._metrics.get(dev.did)
        sub_text = self._sub_for(dev, metrics)
        sub = QLabel()
        # setFont 提供与渲染一致的 fontMetrics；但应用级 QSS `*{font-size:10pt}`
        # 会盖掉 setFont，故样式表里也要写 8pt，两者缺一度量与渲染就不一致
        sub.setFont(QFont("Microsoft YaHei UI", 8))
        sub.setStyleSheet(f"color: {SiColors.TEXT_SECONDARY if dev.online else f'{SiColors.OFFLINE_SUB}'}; background: transparent; font-size: 8pt;")
        sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._set_elided(sub, sub_text, avail)
        self._sub_labels[dev.did] = sub
        self._sub_widths[dev.did] = avail
        text_col.addWidget(name)
        text_col.addWidget(sub)
        lay.addLayout(text_col, stretch=1)
        _tip = (device_title(dev) or dev.name) + f" · {'在线' if dev.online else '离线'}"

        row.setToolTip(_tip)
        # 名称/副标题/状态点只做展示，不拦截行点击；否则点在文字上不会触发
        # 行的 mouseReleaseEvent，托盘里看起来“点了没反应”。
        for _w in (status, name, sub):
            _w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        btn = None
        if known is not None:
            btn = PowerButton(28, icon_size=22)
            btn.set_state(known)
            btn.set_online(dev.online)
            btn.setEnabled(dev.online)
            def _on_toggle(checked=False, d=dev.did, b=btn):
                b.set_busy(True)
                self._jobs.submit(
                    lambda: self._power_transport.toggle(d),
                    on_success=lambda ns, dd=d, bb=b: self._on_toggle_done(dd, ns, bb),
                    on_error=lambda e, bb=b: self._on_toggle_failed(bb, e),
                )
            btn.clicked.connect(_on_toggle)
            lay.addWidget(btn)
        row._did = dev.did  # type: ignore[attr-defined]
        self._attach_remove_menu(row, 'device', dev.did)
        row._power_btn = btn  # type: ignore[attr-defined]
        row._play_btn = None
        if is_camera:
            row._play_btn = CameraPlayButton(28, 26, online=dev.online)
            row._play_btn.clicked.connect(lambda _, d=dev.did: self.open_device_requested.emit(d))
            lay.addWidget(row._play_btn)
            from mihomehub.ui.tray.camera_corner_tag import CameraCornerTag
            tag = CameraCornerTag(row)
            tag.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            tag.raise_()

        # 托盘快捷行统一可点：灯/摄像头以外的传感器、插座、风扇也要能进详情页。
        # 分路面板的“父行”只作汇总展示（无独立设备详情），保持箭头；其余全可点。
        # 用 release 而不是 press，和电源按钮的 clicked 不抢事件。
        interactive = not (dev.switch_channels and not has_device_details(dev))
        if interactive:
            row.mouseReleaseEvent = (
                lambda e, d=dev.did: self.open_device_requested.emit(d)
                if e.button() == Qt.MouseButton.LeftButton else None)
            row.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            row.setCursor(Qt.CursorShape.ArrowCursor)
        return row

    def _on_toggle_done(self, did: str, ns: bool, btn) -> None:
        import shiboken6

        if not shiboken6.isValid(self):
            return
        self._known_power[did] = ns
        self._apply_power({did: ns})
        if shiboken6.isValid(btn):
            btn.set_state(ns)
            btn.set_busy(False)

    def _on_toggle_failed(self, btn, error: Exception) -> None:
        import shiboken6

        if btn is not None and shiboken6.isValid(btn):
            btn.set_busy(False)
        Toast.info(self, f"操作失败：{error}", 3000)

    def _build_remove_tray_menu(self, kind, item_id):
        from mihomehub.ui.popup_menu import style_popup_menu
        menu = QMenu(self)
        style_popup_menu(menu)
        action = menu.addAction('删除卡片')
        action.triggered.connect(lambda _: self.remove_tray_item_requested.emit(kind, item_id))
        return menu

    def _attach_remove_menu(self, row, kind, item_id):
        row.setContextMenuPolicy(Qt.CustomContextMenu)
        row.customContextMenuRequested.connect(lambda point: self._show_remove_tray_menu(
            kind, item_id, row.mapToGlobal(point)))

    def _show_remove_tray_menu(self, kind, item_id, point):
        self._leave_timer.stop()
        menu = self._build_remove_tray_menu(kind, item_id)
        menu.exec(point)
        menu.deleteLater()
        if not self.underMouse():
            self._leave_timer.start()

    def show_near_tray(self) -> None:
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation
        _fade = QPropertyAnimation(self, b"windowOpacity", self)
        _fade.setDuration(160)
        _fade.setStartValue(0.35)
        _fade.setEndValue(1.0)
        _fade.setEasingCurve(QEasingCurve.OutCubic)
        _fade.start(QPropertyAnimation.DeleteWhenStopped)
        self._fade_anim = _fade
        """在托盘附近或屏幕右下角显示，显示前重建以保证与托盘存储一致。"""
        if self._access_state != 'ready':
            self.set_access_state(self._access_state)
            self._show_immediately()
            return
        self._tray_dids = tray_store.load()
        self._tray_order = tray_store.load_order()
        self._rebuild()
        # 顶部音频栏与语音输入条显隐需在计算弹出位置前确定，以便窗口高度正确
        self._update_audio_bar()
        self._update_voice_bar()
        # 托盘内的温湿度设备在显示时补拉一次读数，确保副标题及时带上温湿度
        try:
            dids = [d for d in self._tray_dids if self._metrics.get(d) is None]
            if dids:
                self._jobs.submit(
                    lambda: self._service.read_metrics(dids),
                    on_success=lambda m: self._merge_metrics_async(m),  # noqa: E501
                    on_error=lambda _: None,
                )
        except Exception:
            pass
        # 先显示并同步高度，再计算弹出位置，避免首帧用未校正高度导致压住任务栏
        self._show_immediately()

    def _merge_metrics_async(self, metrics) -> None:
        if not shiboken6.isValid(self) or not isinstance(metrics, dict):
            return
        self.set_metrics({**self._metrics, **{k: v for k, v in metrics.items() if v}})

    def _show_immediately(self) -> None:
        # Set final size and position before showing, with no translucent frame.
        self._sync_tray_height()
        self._target_pos = self._popup_position()
        self._pointer_has_entered = False
        self._leave_timer.stop()
        self._leave_timer.setInterval(3000)
        self.move(self._target_pos)
        self._tray_visible = True
        self.show()
        self.raise_()
        self.activateWindow()

    def _clamp_position(self, point, screen):
        if screen is None:
            return point
        geo = screen.availableGeometry()
        return QPoint(max(geo.left(), min(point.x(), geo.right() + 1 - self.width())),
                      max(geo.top(), min(point.y(), geo.bottom() + 1 - self.height())))

    def _popup_position(self):
        from PySide6.QtGui import QGuiApplication, QCursor
        saved = settings_store.get_tray_position()
        screen = next((s for s in QGuiApplication.screens()
                       if saved and s.name() == saved['screen']), None)
        screen = screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return self.pos()
        geo = screen.availableGeometry()
        point = (geo.topLeft() + QPoint(saved['x'], saved['y']) if saved else
                 QPoint(geo.right() + 1 - self.width(), geo.bottom() + 1 - self.height()))
        return self._clamp_position(point, screen)

    def _save_position(self):
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or self.screen()
        if screen is None:
            return
        point = self._clamp_position(self.pos(), screen)
        self.move(point)
        self._target_pos = point
        offset = point - screen.availableGeometry().topLeft()
        settings_store.set_tray_position(dict(screen=screen.name(), x=offset.x(), y=offset.y()))

    def reset_position(self):
        settings_store.set_tray_position(None)
        if self.isVisible():
            self._target_pos = self._popup_position()
            self.move(self._target_pos)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        QTimer.singleShot(20, self._maybe_hide)

    def _maybe_hide(self) -> None:
        import shiboken6

        if not shiboken6.isValid(self):
            return
        # 失焦触发：与 deactivate 同一套排除逻辑，避免管理对话框/详情
        # 等本应用窗口打开时误隐藏托盘
        if self._dragging or self.isActiveWindow() or self.underMouse():
            return
        from PySide6.QtWidgets import QApplication
        active = QApplication.activeWindow()
        if active is not None and active is not self:
            top = active.window()
            if top is not None and top is not self:
                return
        if not self._pointer_has_entered:
            if not self._leave_timer.isActive():
                self._leave_timer.start()
            return
        self.hide()
    def _refresh_edit_btn(self) -> None:
        try:
            self._edit_btn.setIcon(qta.icon(
                "mdi.pencil-outline", color=SiColors.TEXT_SECONDARY))
        except Exception:
            self._edit_btn.setText("✎")
