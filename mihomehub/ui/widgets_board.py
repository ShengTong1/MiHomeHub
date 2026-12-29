# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""桌面卡片 Widgets Board：常驻桌面的设备控制面板。

与托盘快捷窗口（TrayQuickWindow）是**并列的两个入口**，不是替代关系：
托盘是临时呼出、用完即走，Board 是常驻抬眼即用。两者共用 PowerButton
与 SiColors 主题色，但设备清单各自独立（board.json / tray.json）。

窗口行为层（Board 独有，托盘窗口没有的部分）：
    常驻置顶   无边框 + WindowStaysOnTopHint + Tool，不占任务栏
    自由摆放   顶部拖拽区拖动窗口，位置与尺寸落盘恢复
    透明度     0.30–1.00 无级调节，鼠标悬停时自动恢复不透明便于读取
    一键收起   折叠为一条 32px 细横条，每台设备一个状态点，点一下展开
    列数       单排最多 1–9 张卡片，改动即时重排

卡片只承载「电源开关」这一条最快路径（与托盘快捷行同款）：名称 +
房间/温湿度副标题 + 圆形电源钮；点击卡片本体打开完整详情面板。
"""

import re

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import qtawesome as qta

from mihomehub import resource_path
from mihomehub.core import board_store, icon_store
from mihomehub.core.jobs import PRIORITY_CONTROL, JobExecutor
from mihomehub.core.models import DeviceInfo
from mihomehub.core.service import MijiaService
from mihomehub.ui.power_button import PowerButton
from mihomehub.ui.si_theme import SiColors

# 卡片与窗口的尺寸基准
# 卡片最小宽度：168 下设备名可占两行完整显示（不再频繁省略），
# 单排 9 张也不至于铺满两屏；_CARD_HEIGHT 同步加高以容纳两行名称
_CARD_MIN_WIDTH = 168
_CARD_HEIGHT = 70
_COLLAPSE_HEIGHT = 32
# 悬停恢复不透明 / 移开回落的过渡时长：太短像瞬变，太长显得拖沓
_OPACITY_FADE_MS = 180
_MARGIN = 12          # 根面板左右留白
# 底部留白单独给一个更小的值：卡片本身就带圆角与边框，底边再留 10px
# 会在单排时变成一条"空行"（用户实测截图反馈），与行间距对齐即可
_BOTTOM_PAD = 8
_GRID_SPACING = 8
_DRAG_HANDLE_HEIGHT = 22
# 判定"拖动"而非"点击"的位移阈值（像素）：太小会误判抖动，太大拖不动
_DRAG_THRESHOLD = 5
# 面板上卡片拖拽排序的位移阈值（比窗口拖动大一点，避免点卡片时误排序）
_REORDER_THRESHOLD = 8

# 折叠横条里状态点的候选尺寸 (点径, 间距)：放不下就逐级缩小，再放不下改聚合条
_DOT_STEPS = ((9, 5), (7, 4), (5, 3))
# 折叠横条固定开销：左右边距 20 + 抓握纹 10 + 展开按钮 22
_BAR_FIXED_W = 20 + 10 + 22
# 横条里放得下标题的最小宽度（窄了先把标题让给状态区）
_BAR_TITLE_MIN_W = 300

# SetWindowPos 的 hWndInsertAfter 与标志位：卡片按置顶开关归位层级时用
_HWND_TOPMOST = -1
_HWND_BOTTOM = 1
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010

# 卡片自称：桌面上只有这一块面板，标题要让人一眼知道它是谁家的
# 换产品名只改这两行即可
_APP_LABEL = "MiHomeHub"
_BOARD_TITLE = "桌面卡片"
_BAR_TITLE = "桌面卡片"


def _board_btn_qss(palette: "_BoardPalette | None" = None) -> str:
    """Board 顶部工具按钮统一观感（22×22 圆角小按钮）。"""
    surface = palette.surface if palette is not None else SiColors.SURFACE
    hover = palette.btn_hover if palette is not None else SiColors.BTN_HOVER
    return (
        f"QPushButton {{ background: {surface}; border: none;"
        f" border-radius: 11px; }}"
        f"QPushButton:hover {{ background: {hover}; }}")


def _rgba(color: QColor, alpha: float) -> str:
    """QColor → Qt 样式表可用的 rgba() 字符串（alpha 用 0–255）。"""
    return (f"rgba({color.red()}, {color.green()}, {color.blue()},"
            f" {int(round(alpha * 255))})")


def _solid(color: QColor, alpha: float, backdrop: QColor) -> str:
    """半透明色 → 预混在底色上的不透明 #rrggbb。

    **只用于边框、色块这类"结构性"颜色**：Qt 的样式表在画半透明圆角边框
    时会走另一条合成路径，在非整数缩放（如 100% 系统 + 125% 界面 = 156%）
    下，1px 圆角边框会出现明显锯齿，圆角处还会冒出亮斑。跟随主题时用的
    本来就是不透明 hex，所以只有"自定义底色"下才看得见——用户实测反馈。
    文字仍保留 rgba（文字抗锯齿混合半透明很正常，不会有这个问题）。
    """
    return _mix(backdrop, color, alpha).name()



def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """按比例混合两色（t=0 取 a，t=1 取 b）。"""
    t = min(max(t, 0.0), 1.0)
    return QColor(
        int(round(a.red() + (b.red() - a.red()) * t)),
        int(round(a.green() + (b.green() - a.green()) * t)),
        int(round(a.blue() + (b.blue() - a.blue()) * t)),
    )


class _BoardPalette:
    """卡片配色：跟随主题时直接取 SiColors，自定义底色时按明暗派生。

    派生规则只说一句话：**底色暗就把卡片/文字往白里提，底色亮就往黑里压**。
    这样用户选纯黑、墨蓝、米白都能正常读，不会出现黑底黑字。
    强调色（电源开态、选中态）始终沿用主题绿，两套底色下都够亮。

    边框/色块一律用 `_solid` 预混成不透明 hex，只有文字保留半透明：
    半透明圆角边框在非整数缩放下会被 Qt 画成两行渐变线并出现锯齿与
    角部亮斑（见 `_solid` 的说明）。
    """

    def __init__(self, bg: str | None):
        if bg is None:
            self.window_bg = SiColors.WINDOW_BG
            self.line = SiColors.LINE
            self.card = SiColors.CARD
            self.card_hover = SiColors.CARD_HOVER
            self.card_border_hover = SiColors.CARD_BORDER_HOVER
            self.surface = SiColors.SURFACE
            self.btn_hover = SiColors.BTN_HOVER
            self.text_primary = SiColors.TEXT_PRIMARY
            self.text_secondary = SiColors.TEXT_SECONDARY
            self.text_muted = SiColors.TEXT_MUTED
            self.scrollbar = SiColors.SCROLLBAR
            self.scrollbar_hover = SiColors.SCROLLBAR_HOVER
            self.offline_text = SiColors.OFFLINE_TEXT
            self.offline_sub = SiColors.OFFLINE_SUB
            self.state_unknown_border = SiColors.STATE_UNKNOWN_BORDER
            self.state_off = SiColors.STATE_OFF
            self.is_custom = False
            return

        base = QColor(bg)
        # lightnessF 比 HSV 的 V 更稳：纯黑 V=0 时 lighter() 提不亮，必须手动混色
        dark = base.lightnessF() < 0.5
        self.is_custom = True
        self.window_bg = base.name()
        if dark:
            white = QColor(255, 255, 255)
            self.card = _mix(base, white, 0.10).name()
            self.card_hover = _mix(base, white, 0.16).name()
            self.card_border_hover = _mix(base, white, 0.30).name()
            self.surface = _mix(base, white, 0.14).name()
            self.btn_hover = _mix(base, white, 0.24).name()
            self.line = _solid(white, 0.14, base)
            self.scrollbar = _solid(white, 0.22, base)
            self.scrollbar_hover = _solid(white, 0.38, base)
            self.text_primary = "#f2f3f5"
            self.text_secondary = _rgba(white, 0.66)
            self.text_muted = _rgba(white, 0.45)
            self.offline_text = _rgba(white, 0.42)
            self.offline_sub = _solid(white, 0.28, base)
            self.state_unknown_border = _solid(white, 0.35, base)
            self.state_off = _solid(white, 0.28, base)
        else:
            black = QColor(0, 0, 0)
            self.card = _mix(base, black, 0.05).name()
            self.card_hover = _mix(base, black, 0.09).name()
            self.card_border_hover = _mix(base, black, 0.20).name()
            self.surface = _mix(base, black, 0.07).name()
            self.btn_hover = _mix(base, black, 0.13).name()
            self.line = _solid(black, 0.12, base)
            self.scrollbar = _solid(black, 0.22, base)
            self.scrollbar_hover = _solid(black, 0.36, base)
            self.text_primary = "#1a1b1f"
            self.text_secondary = _rgba(black, 0.66)
            self.text_muted = _rgba(black, 0.48)
            self.offline_text = _rgba(black, 0.38)
            self.offline_sub = _solid(black, 0.26, base)
            self.state_unknown_border = _solid(black, 0.30, base)
            self.state_off = _solid(black, 0.26, base)


def _qcolor(spec: str) -> QColor:
    """把样式表颜色串转成 QColor（支持 #rrggbb 与 rgba(r,g,b,a)）。"""
    s = (spec or "").strip()
    if s.startswith(("rgba(", "rgb(")):
        inner = s[s.index("(") + 1:s.rindex(")")]
        parts = [p.strip() for p in inner.split(",")]
        try:
            r, g, b = int(parts[0]), int(parts[1]), int(parts[2])
            a = int(round(float(parts[3]))) if len(parts) > 3 else 255
            return QColor(r, g, b, a)
        except (ValueError, IndexError):
            return QColor("gray")
    return QColor(s)


class _FloatingHint(QWidget):
    """自绘的小提示窗（tooltip / 拖拽浮标共用）。

    为什么不直接用 QLabel + 样式表：Qt 在「半透明顶层窗口」里对
    QLabel 的样式表背景与 QToolTip 的绘制都不可控（实测拿到 alpha=0 或
    落回系统深色样式，表现为黑底深字）。这里直接 paintEvent 画圆角矩形
    与文字，配色由调用方给，任何主题下都是确定的像素。
    """

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Medium))
        self._text = ""
        self._bg = QColor(30, 31, 36)
        self._fg = QColor(232, 232, 234)
        self._bd = QColor(53, 54, 63)
        self._accent = QColor(SiColors.THEME)
        self._pad_x, self._pad_y, self._radius = 9, 5, 6
        self._ghost_mode = False

    def set_ghost_mode(self, on: bool) -> None:
        """拖动浮标用整张卡片大小的虚影，而不是一条小 tooltip。"""
        self._ghost_mode = bool(on)
        self.adjustSize()
        self.update()

    def set_colors(self, bg: str, fg: str, border: str) -> None:
        self._bg = _qcolor(bg)
        self._fg = _qcolor(fg)
        self._bd = _qcolor(border)

    def set_accent(self, color) -> None:
        self._accent = _qcolor(color) if not isinstance(color, QColor) else QColor(color)

    def setText(self, text: str) -> None:  # noqa: N802 (与 QLabel 同名，便于替换)
        self._text = text or ""
        self.adjustSize()
        self.update()

    def text(self) -> str:
        return self._text

    def sizeHint(self):  # noqa: N802
        fm = self.fontMetrics()
        shown = fm.elidedText(self._text, Qt.TextElideMode.ElideRight, 300)
        width = fm.horizontalAdvance(shown) + self._pad_x * 2 + 8
        height = fm.height() + self._pad_y * 2 + 2
        if self._ghost_mode:
            width, height = max(156, min(210, width)), 52
        return QSize(max(20, width), max(16, height))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)
        painter.fillPath(path, self._bg)
        painter.setPen(self._bd)
        painter.drawPath(path)
        # 左侧强调条：一眼看出这是“被拖起来的设备”，不再是普通 tooltip
        bar = QRectF(rect.left() + 3, rect.top() + 4, 3.5, rect.height() - 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._accent)
        painter.drawRoundedRect(bar, 1.75, 1.75)
        painter.setPen(self._fg)
        fm = self.fontMetrics()
        avail = max(40, self.width() - self._pad_x * 2 - 7)
        shown = fm.elidedText(self._text, Qt.TextElideMode.ElideRight, avail)
        painter.drawText(
            self.rect().adjusted(self._pad_x + 5, self._pad_y, -self._pad_x, -self._pad_y),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                | Qt.TextFlag.TextSingleLine),
            shown,
        )
        painter.end()


class _CardGhost(QWidget):
    """拖动时跟随鼠标的整张卡片快照。

    之前用一条文字 tooltip 表示“正在拖谁”，长设备名会被单行截断，看起来
    像字体显示不全。直接抓取卡片当前像素，所见即所得，也避免在浮窗里
    重新排版名称造成换行差异。
    """

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        # 拖动幽灵加一层柔影，离开原位的“抬起感”更明确
        from PySide6.QtWidgets import QGraphicsDropShadowEffect as _Sh
        from PySide6.QtGui import QColor as _Qc
        _sh = _Sh(self)
        _sh.setBlurRadius(26)
        _sh.setOffset(0, 10)
        _sh.setColor(_Qc(15, 23, 42, 70))
        self.setGraphicsEffect(_sh)
        self._pixmap: QPixmap | None = None

    def set_card_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        # grab() 返回的是带 devicePixelRatio 的物理像素图；若直接按
        # pixmap.size() 设窗口，幽灵窗会比卡片大 1.5 倍并把右侧文字裁掉。
        size = pixmap.deviceIndependentSize()
        self.setFixedSize(max(1, int(size.width())), max(1, int(size.height())))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pixmap is None or self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(0.96)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.end()


class _FlexLabel(QLabel):
    """宽度可压缩的标签：布局按 sizeHint 分配，最小宽度允许压到 0。

    QLabel 默认的 minimumSizeHint 就是文字宽度，标题一长就把所在行
    （标题栏/折叠横条）的最小宽顶大，进而钳制窗口 resize——从多列
    切到单列后窗口缩不回去就是这个原因。
    """

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())


class _AggregateBar(QWidget):
    """折叠横条的聚合状态条：每台设备一段，按开 / 关 / 未知 / 离线着色。

    设备多到状态点放不下时用它表达——宽度只跟着窗口走，**永远不会撑宽卡片**。
    逐台明细放在横条的 tooltip 里。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # 聚合条只负责画状态：设备/开合/在线状态全部经 set_states 传入，
        # 不需要 store / board_id / 卡片名（这三行是早年照抄 WidgetsBoard.__init__
        # 签名留下的裸名引用，运行到这条分支必抛 NameError）。
        self._states: list[tuple[bool | None, bool]] = []
        self._palette: _BoardPalette | None = None
        self.setMinimumHeight(10)
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_states(self, states: list[tuple[bool | None, bool]],
                   palette: "_BoardPalette") -> None:
        self._states = list(states)
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._states or self._palette is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        n = len(self._states)
        gap = 2.0 if n > 1 else 0.0
        seg = max(2.0, (self.width() - gap * (n - 1)) / n)
        height = min(8.0, max(4.0, self.height()))
        top = (self.height() - height) / 2
        x = 0.0
        painter.setPen(Qt.PenStyle.NoPen)
        for state, online in self._states:
            if not online:
                color = _qcolor(self._palette.offline_sub)
            elif state is True:
                color = QColor(SiColors.THEME)
            elif state is False:
                color = _qcolor(self._palette.state_off)
            else:
                color = _qcolor(self._palette.state_unknown_border)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(x, top, seg, height), 2, 2)
            x += seg + gap
        painter.end()


class _PanelFrame(QFrame):
    """卡片底板：支持圆角裁切的背景图 + 圆角描边。

    背景图为空时退回普通 QFrame（样式表负责纯色/磨砂底色）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bg_pixmap: QPixmap | None = None
        self._radius_px = 14
        self._border_color: QColor | None = None

    def set_bg_pixmap(self, pixmap: QPixmap | None) -> None:
        self._bg_pixmap = pixmap
        self.update()

    def set_radius_px(self, radius: int) -> None:
        self._radius_px = radius
        self.update()

    def set_border_color(self, color: QColor | None) -> None:
        self._border_color = color
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._bg_pixmap is None or self._bg_pixmap.isNull():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = QRectF(self.rect())
        radius = float(self._radius_px)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setClipPath(path)
        # 等比铺满（cover）
        pm = self._bg_pixmap
        scaled = pm.scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        off_x = (scaled.width() - self.width()) // 2
        off_y = (scaled.height() - self.height()) // 2
        painter.drawPixmap(-off_x, -off_y, scaled)
        painter.setClipping(False)
        if self._border_color is not None:
            pen = QPen(self._border_color)
            pen.setWidthF(1.0)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                                    radius, radius)
        painter.end()


class WidgetsBoard(QWidget):
    """常驻桌面的设备卡片。"""

    manage_requested = Signal()
    # 顶栏齿轮按钮：打开「卡片外观设置」页
    appearance_requested = Signal()
    # 顶栏笔形按钮：打开「管理桌面卡片」设备勾选窗
    manage_devices_requested = Signal()
    open_device_requested = Signal(str)  # did
    # 卡片内直接开关成功后回传主窗口：让主界面卡片与 _known_power 保持一致，
    # 否则轮询会拿旧记忆覆盖刚点的结果
    power_changed = Signal(str, object)
    rename_requested = Signal(str)
    delete_requested = Signal(str)
    hide_requested = Signal(str)
    import_room_requested = Signal(str)  # (did, bool)

    def __init__(self, service: MijiaService, jobs: JobExecutor, parent=None,
                 store=None, board_id: str | None = None, name: str | None = None):
        super().__init__(parent)
        self._store = store if store is not None else board_store
        self.board_id = board_id
        self._board_name = name or _BOARD_TITLE
        self._service = service
        self._jobs = jobs
        self._devices: list[DeviceInfo] = []
        self._known_power: dict[str, bool | None] = {}
        self._metrics: dict[str, str | None] = {}
        # did -> 本地操作版本号：丢弃"操作前发出、操作后回来"的旧轮询结果
        self._power_gen: dict[str, int] = {}
        self._dids: list[str] = self._store.load_devices()
        self._order: list[dict] = self._store.load_order()
        # 锁定：隐藏标题栏 + 禁止拖动 + 形态固定（解锁靠悬停浮锁/右键/托盘）
        self._locked: bool = self._store.get_locked()
        self._columns: int = self._store.get_columns()
        # 手动拖边定宽（None = 按列数自适应）；手动定宽时列数随宽度派生
        self._manual_width: int | None = self._store.get_width()
        self._opacity: float = self._store.get_opacity()
        # 背景色：None = 跟随主题；否则是用户挑的固定色
        self._bg: str | None = self._store.get_bg()
        # 置顶：启动时一律不置顶，让卡片像普通桌面面板一样待在桌面上，
        # 不会在重启后自动压到最前端挡住别的窗口。用户仍可在卡片标题栏
        # 点图钉手动置顶（仅本次运行生效，下次启动回到非置顶）。
        self._topmost: bool = False
        try:
            self._store.set_topmost(False)
        except Exception:
            pass
        # 用户主动「显示卡片」时置 True：z-order 抬到普通窗口之上，
        # 避免被最大化窗口盖住而看起来「显示不出来」。
        self._raise_mode: bool = False
        # ---- v2 自由度 / 玻璃外观 ----
        self._card_size: str = self._store.get_card_size()
        self._radius: int = self._store.get_radius()
        self._accent: str | None = self._store.get_accent()
        self._blur: bool = self._store.get_blur()
        # 修复旧版本创建的空白新卡片：它们继承了毛玻璃默认值，Windows
        # 会把 DWM 模糊绘制成矩形并在圆角外露黑。首次加载时关闭该默认值；
        # 用户之后仍可在外观设置里重新开启。
        if self.board_id and self.board_id != "default" and not self._dids and self._blur:
            self._blur = False
            self._store.set_blur(False)
        self._bg_image: str | None = self._store.get_bg_image()
        self._snap_enabled: bool = self._store.get_snap()
        self._show_room: bool = self._store.get_show_room()
        self._show_metric: bool = self._store.get_show_metric()
        self._show_status: bool = self._store.get_show_status()
        # 卡片内容显隐由「卡片外观设置-显示内容」开关控制，原样读取，
        # 不得在此强制复位，否则用户的调整无法映射到卡片窗口。
        self._filter_home, self._filter_room = self._store.get_filter()
        # 手动拖动调整的高度（None = 按行数自适应）
        self._manual_height: int | None = self._store.get_height()
        self._collapsed: bool = False
        # 悬停恢复不透明：拖动滑块时鼠标在窗口内，若强制 1.0 会看不到预览
        self._force_opaque = False
        self._paint_alpha = 1.0
        # 管理对话框打开期间为 True：暂停悬停恢复，让透明度预览可见
        self.setProperty("previewing", False)

        self.setWindowFlags(self._window_flags())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(f"MiHomeHub {self._board_name}")

        # 展开态几何：折叠时横条贴原位，收起高度后仍能回到原位置尺寸
        self._expanded_geom: tuple[int, int, int, int] | None = None
        # 三块可拖区域的统一按下状态：窗口原点与"是否已越过拖拽阈值"
        self._press_origin: QPoint | None = None
        self._press_moved = False
        # 边缘拖拽改宽：记录正在拖哪条边（"left"/"right"/None）与起点
        self._resize_edge: str | None = None
        self._resize_origin_x = 0
        self._resize_origin_y = 0
        self._resize_start_width = 0
        self._resize_start_height = 0
        self._resize_start_x = 0
        # 位置/尺寸落盘防抖：拖动过程中每帧都写会拖慢窗口跟随
        # （_rebuild 也会用，必须先于首次 _rebuild 建好）
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(90)
        self._relayout_timer.timeout.connect(self._relayout_grid)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._save_geometry)
        # 显式最小尺寸：窗口宽高全部由 _board_width/_board_height 计算，
        # 没有(也不允许)手动调整大小。不设的话 Qt 用缓存的 minimumSizeHint
        # 钳制 resize——内部控件清空后缓存不失效，单排 1 张的 148px 会被
        # 之前宽状态留下的 165px 旧缓存顶回去（实测复现）
        self.setMinimumSize(0, 0)

        # 配色表：跟随主题或用户挑的固定色（见 _BoardPalette）
        self._palette = _BoardPalette(self._bg)
        self._build_ui()
        self._install_hint_filters()
        # 锁定状态在构造期就生效：标题栏直接不建出来
        self._handle.setVisible(not self._locked)
        self._restore_geometry()
        self._apply_opacity()
        self._rebuild()

    # ---------- 界面搭建 ----------

    def _build_ui(self) -> None:
        self._root = _PanelFrame(self)
        self._root.setObjectName("boardPanel")
        # 打开鼠标跟踪：悬停到左右边缘时才能收到 MouseMove 显示可拉伸光标
        self._root.setMouseTracking(True)
        self._root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._root.setStyleSheet(
            f"QFrame#boardPanel {{ background: {self._palette.window_bg};"
            f" border: 1px solid {self._palette.line}; border-radius: 14px; }}")
        root_lay = QVBoxLayout(self._root)
        root_lay.setContentsMargins(_MARGIN, 8, _MARGIN, _BOTTOM_PAD)
        root_lay.setSpacing(6)

        # 顶部：拖拽把手 + 设备数 + 三个小按钮
        handle = QFrame(self._root)
        handle.setObjectName("boardHandle")
        handle.setFixedHeight(_DRAG_HANDLE_HEIGHT)
        handle.setStyleSheet("QFrame#boardHandle { background: transparent; }")
        handle.setCursor(Qt.CursorShape.OpenHandCursor)
        self._handle = handle
        handle.installEventFilter(self)
        # 面板空白处也可拖：只有 22px 把手太细，用户容易"抓不住"
        self._root.installEventFilter(self)
        hl = QHBoxLayout(handle)
        hl.setContentsMargins(2, 0, 2, 0)
        hl.setSpacing(4)

        self._logo = QLabel(handle)
        self._logo.setFixedSize(16, 16)
        self._logo.setStyleSheet("background: transparent;")
        _logo_icon = QIcon(str(resource_path("mihomehub/ui/icons/xiaomi-black.svg")))
        if not _logo_icon.isNull():
            self._logo.setPixmap(_logo_icon.pixmap(16, 16))
        self._logo.setToolTip(_BOARD_TITLE)
        hl.addWidget(self._logo)

        self._title = _FlexLabel(self._board_name)
        self._title.setToolTip("重命名请右键卡片选择「重命名卡片…」")
        self._title.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.DemiBold))
        # 宽度按省略后的文本走：Ignored 会被布局压成 0 宽，标题直接看不见；
        # 窄卡片（单排 1 张）放不下全名时由 _update_title 先省略
        self._title.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._title.setStyleSheet(
            f"color: {self._palette.text_secondary}; background: transparent;")
        self._title.setToolTip(f"{_BOARD_TITLE}（单击收起为细横条，拖动可移动）")
        hl.addWidget(self._title)
        self._title.installEventFilter(self)
        self._home_btn = self._make_filter_button("家庭")
        self._room_btn = self._make_filter_button("房间")
        hl.addWidget(self._home_btn)
        hl.addWidget(self._room_btn)
        # 顶部只保留「桌面卡片」名称 + 设置图标；家庭/房间筛选和其余窗口动作
        # 收进右键菜单，避免窄卡片顶部被一排按钮挤满。
        self._home_btn.hide()
        self._room_btn.hide()
        hl.addStretch(1)

        self._tool_buttons: list[QPushButton] = []
        # 锁定：状态开关，单独成组放最左；右侧三条是窗口动作。
        # 分组靠 1px 竖线 + 间距，不额外加底，保持标题行干净。
        self._lock_toggle = self._make_tool_button(
            "mdi.lock", "锁定",
            lambda: self.set_locked(True))
        hl.addWidget(self._lock_toggle)
        # 置顶：图钉开关，选中时主题色底；与锁定并排成"状态开关"组
        self._pin_toggle = self._make_tool_button(
            "mdi.pin-outline", "置顶", self._toggle_topmost)
        hl.addWidget(self._pin_toggle)
        self._tool_divider = QFrame(self._handle)
        self._tool_divider.setFixedSize(1, 14)
        hl.addSpacing(2)
        hl.addWidget(self._tool_divider)
        hl.addSpacing(2)
        # 收起：向下箭头（折叠成横条）
        self._collapse_btn = self._make_tool_button(
            "mdi.chevron-down", "收起为细横条", self._collapse)
        hl.addWidget(self._collapse_btn)
        # 管理：加号
        add_btn = self._make_tool_button(
            "mdi.plus", "管理卡片设备", self.manage_requested.emit)
        hl.addWidget(add_btn)
        # 隐藏：叉号（收起窗口但保留状态，托盘菜单可再显示）
        hide_btn = self._make_tool_button("mdi.close", "隐藏卡片", self.hide_by_user)
        hl.addWidget(hide_btn)
        # 置顶按钮保留可见（用户要求恢复）；其余窗口动作收进右键菜单
        for _btn in (self._lock_toggle, self._tool_divider,
                     self._collapse_btn, add_btn, hide_btn):
            _btn.hide()
        # 顶栏保留三类动作：齿轮=卡片外观/设备页，铅笔=管理卡片设备，图钉=置顶
        self._settings_btn = self._make_tool_button(
            "ph.gear-light", "卡片外观设置", self.appearance_requested.emit)
        hl.addWidget(self._settings_btn)
        self._edit_btn = self._make_tool_button(
            "mdi.plus", "管理卡片设备",
            self.manage_devices_requested.emit)
        hl.addWidget(self._edit_btn)
        root_lay.addWidget(handle)

        # 卡片滚动区：设备多于一屏时纵向滚动
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: transparent; width: 6px; margin: 0 2px 0 0; }"
            f"QScrollBar::handle:vertical {{ background: {self._palette.scrollbar};"
            " border-radius: 3px; min-height: 30px; }"
            f"QScrollBar::handle:vertical:hover {{ background: {self._palette.scrollbar_hover}; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }")
        self._host = QWidget()
        self._host.setStyleSheet("background: transparent;")
        self._list_lay = QVBoxLayout(self._host)
        self._list_lay.setContentsMargins(0, 0, 0, 0)
        self._list_lay.setSpacing(0)
        self._scroll.setWidget(self._host)
        root_lay.addWidget(self._scroll, stretch=1)

        self._empty = QLabel("还没有添加设备\n点右上角 + 选择")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setStyleSheet(
            f"color: {self._palette.text_secondary}; background: transparent; font-size: 9pt;")
        self._empty.hide()
        root_lay.addWidget(self._empty)

        # 折叠态内容：一条横条，每台设备一个状态点
        self._bar = QFrame(self)
        self._bar.setObjectName("boardBar")
        self._bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._bar.setStyleSheet(
            f"QFrame#boardBar {{ background: {self._palette.window_bg};"
            f" border: 1px solid {self._palette.line}; border-radius: 14px; }}")
        self._bar.setFixedHeight(_COLLAPSE_HEIGHT)
        # 折叠态整条可拖拽移动；OpenHand 提示"能抓起来"
        self._bar.setCursor(Qt.CursorShape.OpenHandCursor)
        # 折叠横条同时承担两件事：拖动移动窗口、单击展开。
        # 靠位移阈值区分（见 eventFilter），否则一按就展开、永远拖不动
        self._bar.installEventFilter(self)
        bar_lay = QHBoxLayout(self._bar)
        bar_lay.setContentsMargins(10, 0, 10, 0)
        bar_lay.setSpacing(6)
        # 左侧抓握纹，明确告诉用户这条东西可以拖
        self._bar_grip = QLabel("⠿")
        self._bar_grip.setFixedWidth(10)
        self._bar_grip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._bar_grip.setStyleSheet(
            f"color: {self._palette.text_muted}; background: transparent; font-size: 9pt;")
        self._bar_grip.setToolTip("拖动可移动位置，单击展开")
        bar_lay.addWidget(self._bar_grip)
        self._bar_logo = QLabel(self._bar)
        self._bar_logo.setFixedSize(14, 14)
        self._bar_logo.setStyleSheet("background: transparent;")
        _bar_icon = QIcon(str(resource_path("mihomehub/ui/icons/xiaomi-black.svg")))
        if not _bar_icon.isNull():
            self._bar_logo.setPixmap(_bar_icon.pixmap(14, 14))
        bar_lay.addWidget(self._bar_logo)
        # 折叠态标题：只剩一条细横条时，光有状态点看不出这是谁家的卡片。
        # 用 Preferred 而不是 Ignored：Ignored 会被布局压成 0 宽，即使
        # _dot_plan 算出来放得下也看不见；空间不够时由 _dot_plan 主动隐藏
        self._bar_title = _FlexLabel(self._board_name)
        self._bar_title.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._bar_title.setFont(QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold))
        self._bar_title.setStyleSheet(
            f"color: {self._palette.text_secondary}; background: transparent; font-size: 8pt;")
        self._bar_title.setToolTip(f"{_BOARD_TITLE}（拖动可移动，单击展开）")
        bar_lay.addWidget(self._bar_title)
        self._dot_host = QWidget()
        self._dot_host.setStyleSheet("background: transparent;")
        self._dot_lay = QHBoxLayout(self._dot_host)
        self._dot_lay.setContentsMargins(0, 0, 0, 0)
        self._dot_lay.setSpacing(5)
        self._dot_lay.addStretch(1)
        bar_lay.addWidget(self._dot_host, stretch=1)
        # 展开按钮：向上箭头
        expand = self._make_tool_button('mdi.chevron-up', "展开卡片", self._expand)
        bar_lay.addWidget(expand)
        self._bar.hide()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._root)
        outer.addWidget(self._bar)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        # 锁定后的解锁入口之一：悬停时浮在面板右上角的小锁。
        # 不放进面板布局，避免影响卡片网格与折叠条宽度计算。
        self._lock_btn = QPushButton(self)
        # 锁定后标题栏已隐藏，这是"可见的解锁入口"：做小、贴角，
        # 尽量不压住卡片右上角的电源钮（18px 贴 2px 边基本错开）
        self._lock_btn.setFixedSize(18, 18)
        self._lock_btn.setIconSize(QSize(12, 12))
        self._lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lock_btn.setToolTip("解锁")
        self._lock_btn.clicked.connect(lambda: self.set_locked(False))
        self._lock_btn.hide()

        # 上面各控件的初始样式用主题色兜底，这里统一按当前配色表覆盖一遍：
        # 用户若设过自定义背景色，构造完就是正确颜色，不会闪一下主题色
        self._apply_styles()
        # 启动时若配置了背景图，构造完即铺上
        if self._bg_image:
            self._apply_bg_image()

    def _make_tool_button(self, icon: str, tip: str, on_click) -> QPushButton:
        btn = QPushButton()
        btn.setFixedSize(22, 22)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setIcon(qta.icon(icon, color=self._palette.text_primary))
        btn.setIconSize(QSize(16, 16))
        btn.setStyleSheet(_board_btn_qss())
        btn.setAutoDefault(False)
        btn.setDefault(False)
        btn.clicked.connect(on_click)
        # 图标色随主题变化，记住图标名供 retheme 重画
        btn._icon_name = icon
        self._tool_buttons.append(btn)
        return btn

    # ---------- 几何与透明度 ----------

    def _restore_geometry(self) -> None:
        geom = self._store.get_geometry()
        if geom is None:
            self._expanded_geom = self._default_geometry()
        else:
            self._expanded_geom = self._sanitize_geometry(geom)
        self._apply_expanded_geometry()
        if self._store.get_collapsed():
            self._collapsed = True
            self._swap_to_collapsed()

    def _sanitize_geometry(self, geom: tuple[int, int, int, int]
                           ) -> tuple[int, int, int, int]:
        """把落盘的位置拉回可见屏幕范围内。

        落盘的位置可能已经不存在于当前桌面：拔掉副屏、改分辨率、缩小
        缩放比之后，原来 (x, y) 落在屏幕外。卡片是无边框 Tool 窗口，
        不占任务栏也没有标题栏，一旦整窗跑到屏幕外，用户既看不见也点
        不到——只能删配置文件。这里按"窗口左上有 40px 落在某块屏内"判定
        有效，否则按首次启动的位置贴回主屏右下角。
        """
        x, y, w, h = geom
        screen = QGuiApplication.screenAt(QPoint(x + 40, y + 10))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
            if screen is None:
                return geom
            geo = screen.availableGeometry()
            return (max(geo.left(), geo.right() - w - 24),
                    max(geo.top(), geo.bottom() - h - 24), w, h)
        geo = screen.availableGeometry()
        # 部分越界：只把位置钳回该屏可见范围（尺寸由 _board_height 重算）
        x = min(max(x, geo.left() - w + 60), geo.right() - 60)
        y = min(max(y, geo.top()), geo.bottom() - 20)
        return x, y, w, h

    def _default_geometry(self) -> tuple[int, int, int, int]:
        """首次启动：贴在主屏右下角。

        以前默认右上角，正好压在 Windows 11 天气小组件底下，新用户第一眼
        根本找不到卡片；右下角只让开任务栏，也不会挡桌面图标。
        """
        screen = QGuiApplication.primaryScreen()
        width = self._board_width()
        height = self._board_height()
        if screen is None:
            return 80, 80, width, height
        geo = screen.availableGeometry()
        return max(geo.left(), geo.right() - width - 24), \
            max(geo.top(), geo.bottom() - height - 24), width, height

    def _apply_expanded_geometry(self) -> None:
        width, height = self._board_width(), self._board_height()
        if self._expanded_geom is not None:
            x, y = self._fit_into_screen(
                QPoint(self._expanded_geom[0], self._expanded_geom[1]), width, height)
            self.setGeometry(x, y, width, height)
            self._expanded_geom = (x, y, width, height)
        else:
            self.resize(width, height)

    def _fit_into_screen(self, pos: QPoint, width: int, height: int) -> tuple[int, int]:
        """把窗口左上角钳进屏幕可用区，整窗可见。

        设备变多、卡片变高时窗口是「左上角不动、往下长」的，底边很容易
        越过屏幕（实测 1445 > 1440，最后一行被任务栏切掉）。这里在每次
        重排后按整窗尺寸纠正位置，优先保留原来贴边的那一侧。
        """
        screen = QGuiApplication.screenAt(pos + QPoint(min(width // 2, 80), 12))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return pos.x(), pos.y()
        geo = screen.availableGeometry()
        max_x = max(geo.left() + 8, geo.right() - width - 8)
        max_y = max(geo.top() + 8, geo.bottom() - height - 8)
        return (min(max(pos.x(), geo.left() + 8), max_x),
                min(max(pos.y(), geo.top() + 8), max_y))

    def _board_width(self) -> int:
        """按列数算卡片区总宽：卡片下限宽 + 间距 + 边距。

        9 列在窄屏上会宽出桌面（窗口跑出屏幕就再也点不到），这里按屏幕
        可用宽度收住——卡片本身是可压缩的，收窄后自动均分。用户手动拖动
        边缘改宽后以手动宽度为准，同样受屏幕可用宽度钳制。
        """
        screen = QGuiApplication.primaryScreen()
        max_w = None
        if screen is not None:
            max_w = max(220, screen.availableGeometry().width() - 16)
        if self._manual_width is not None:
            width = int(self._manual_width)
            if max_w is not None:
                width = min(width, max_w)
            return max(220, width)
        # 单列与多列统一卡宽：单列再收窄会让窗口忽宽忽窄，卡片内容
        # 的最小宽也会反过来把窗口顶大（见 _rebuild 里的 setMinimumSize）
        unit = self.card_width()
        inner = unit * self._columns + _GRID_SPACING * (self._columns - 1)
        width = inner + _MARGIN * 2
        if max_w is not None:
            width = min(width, max_w)
        return width

    def _grid_columns(self) -> int:
        """实际排版列数：手动定宽时按当前宽度自适应，否则用固定列数。

        自动定宽时列数来自管理对话框（self._columns）；用户拖动边缘改宽
        后按可用宽度反推列数，实现"越宽一排放越多"的自适应。
        """
        width = self._manual_width if self._manual_width is not None else self._board_width()
        usable = max(self.card_width(), int(width) - _MARGIN * 2)
        # 向下取整：四舍五入会在临界宽度多算一列，固定宽卡片直接被窗口裁掉
        cols = int((usable + _GRID_SPACING) // (self.card_width() + _GRID_SPACING))
        # 每行列数完全由当前可用宽度决定：拖动窗口变宽自动多放，变窄自动
        # 减少。self._columns 只用于“自动首选宽度”时决定初始窗口占几列，
        # 不再作为排版上限，否则用户把卡片拉宽后会被旧的 3 列设置卡住。
        return min(max(int(cols), 1), 9)

    def _natural_height(self) -> int:
        """按当前行数算出的完整内容高度（不含用户手动高度）。"""
        rows = max(1, -(-len(self._content_items()) // max(1, self._grid_columns())))
        body = rows * self.card_height() + (rows - 1) * _GRID_SPACING
        # 上边距 8 + 标题栏（锁定后隐藏，22px + 间距 6）+ 下边距 6
        head = 8 + (0 if self._locked else _DRAG_HANDLE_HEIGHT + 6) + _BOTTOM_PAD
        return head + body + 2 + 1

    def _board_height(self) -> int:
        """按行数算窗口高度；手动高度只能放大，不能低于完整内容。"""
        height = self._natural_height()
        if self._manual_height is not None:
            height = max(int(self._manual_height), height)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            cap = screen.availableGeometry().height() - 80
            height = min(height, max(160, cap))
        return height

    def _save_geometry(self) -> None:
        # 防抖保存可能撞上「窗口已删除」：moveEvent 启动 400ms 定时器后，
        # 用户右键删除该卡片，定时器到点时板已从 boards_store 删除，
        # set_geometry → _s() 会 raise KeyError，槽内未捕获异常会 qFatal 崩整个进程。
        if self._expanded_geom is not None:
            try:
                self._store.set_geometry(*self._expanded_geom)
            except KeyError:
                pass

    # ---------- 尺寸 / 强调色（v2） ----------

    # 卡片密度三档：(卡高, 卡最小宽, 名称字号, 垂直内边距)
    _CARD_PRESETS = {
        # 固定槽位宽度要能容纳「米家智能温湿度计3」这类 8–9 个汉字，
        # 否则默认两行折行会像“名字被截断”；图标尺寸仍可单独调。
        # compact 卡高必须装下 名称行(~16px)+间距+MetricLine(房间行+胶囊
        # ≈39px)：54px 时胶囊行被卡片裁掉一半，读数只见上半截。
        "compact": (68, 172, 9, 4),
        "standard": (80, 176, 10, 8),
    "large": (96, 196, 10, 12),
    }

    def card_height(self) -> int:
        return self._CARD_PRESETS.get(self._card_size, (70, 168, 10, 8))[0]

    def card_min_width(self) -> int:
        return self._CARD_PRESETS.get(self._card_size, (70, 168, 10, 8))[1]

    def card_width(self) -> int:
        """卡片固定宽度：不随窗口拉伸，列数按窗口宽度自适应。"""
        return max(self.card_min_width(), 148)

    def icon_size_for(self, did: str) -> int:
        """单台设备图标尺寸；用户没改过时用 30px。"""
        return self._store.get_icon_size(did, 30)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        """卡片右键菜单：改名 / 编辑设备 / 外观 / 删除。"""
        if self._collapsed:
            return
        from PySide6.QtWidgets import QMenu, QInputDialog
        menu = QMenu(self)
        act_rename = menu.addAction("重命名卡片…")
        act_import = menu.addAction("一键导入房间设备…")
        act_devices = menu.addAction("编辑卡片设备…")
        act_look = menu.addAction("外观设置…")
        menu.addSeparator()
        act_hide = menu.addAction("关闭（隐藏）此卡片")
        act_delete = menu.addAction("删除此卡片")
        chosen = menu.exec(event.globalPos())
        if chosen is act_rename:
            text, ok = QInputDialog.getText(self, "重命名卡片", "卡片名称：",
                                            text=self._board_name)
            if ok and text.strip():
                self.rename_requested.emit(text.strip())
        elif chosen is act_devices:
            self.manage_devices_requested.emit()
        elif chosen is act_import:
            self.import_room_requested.emit(self.board_id)
        elif chosen is act_look:
            self.appearance_requested.emit()
        elif chosen is act_hide:
            self.hide_requested.emit(self.board_id)
        elif chosen is act_delete:
            self.delete_requested.emit()

    def set_board_name(self, name: str) -> None:
        """更新卡片名称（窗口标题 + 面板标题 + 折叠横条标题）。"""
        name = str(name or "").strip() or "桌面卡片"
        self._board_name = name[:40]
        self.setWindowTitle(f"MiHomeHub {self._board_name}")
        title = getattr(self, "_title", None)
        if title is not None:
            title.setText(self._board_name)
        bar_title = getattr(self, "_bar_title", None)
        if bar_title is not None:
            bar_title.setText(self._board_name)

    def set_device_icon_size(self, did: str, px: int) -> None:
        card = getattr(self, "_cards", {}).get(did)
        if card is not None and hasattr(card, "set_icon_size"):
            card.set_icon_size(px)

    def set_device_icon(self, model: str, path) -> None:
        """产品图下载完成后回填所有同型号卡片卡（与主界面一致）。"""
        for card in getattr(self, "_cards", {}).values():
            dev = getattr(card, "_device", None)
            if dev is not None and dev.model == model:
                glyph = getattr(card, "_glyph", None)
                if glyph is not None:
                    glyph.set_icon_path(path)

    def card_pad_v(self) -> int:
        return self._CARD_PRESETS.get(self._card_size, (70, 168, 10, 8))[3]

    def card_name_pt(self) -> int:
        return self._CARD_PRESETS.get(self._card_size, (70, 168, 10, 8))[2]

    def card_radius(self) -> int:
        return max(6, self._radius - 2)

    def accent(self) -> str:
        """强调色：用户自定义优先，否则米家绿。"""
        return self._accent or SiColors.THEME

    def accent_hover(self) -> str:
        base = QColor(self.accent())
        return base.lighter(112).name()

    def accent_dim(self) -> str:
        base = QColor(self.accent())
        return base.darker(118).name()

    # ---------- 背景色 / 置顶 ----------

    @property
    def palette(self) -> "_BoardPalette":
        return self._palette

    def set_bg(self, color: str | None, *, persist: bool = True) -> None:
        """设置背景色：None = 跟随主题，'#rrggbb' = 固定色。

        persist=False 给管理对话框做实时预览用（对话框自己负责落盘）。
        """
        if color is not None and not isinstance(color, str):
            return
        self._bg = color
        if persist:
            self._store.set_bg(color)
        self._palette = _BoardPalette(self._bg)
        self._apply_styles()

    def bg(self) -> str | None:
        return self._bg

    # ---------- v2 运行时设置（管理对话框实时预览用） ----------

    def set_card_size(self, size: str, *, persist: bool = True) -> None:
        if size not in self._CARD_PRESETS:
            return
        if persist:
            self._store.set_card_size(size)
        self._card_size = size
        self._rebuild()

    def set_radius(self, radius: int, *, persist: bool = True) -> None:
        radius = min(max(int(radius), 8), 24)
        if persist:
            self._store.set_radius(radius)
        self._radius = radius
        self._apply_styles()

    def set_accent(self, color: str | None, *, persist: bool = True) -> None:
        if persist:
            self._store.set_accent(color)
        self._accent = color.lower() if isinstance(color, str) else None
        self._apply_styles()

    def set_field_visibility(self, *, room: bool | None = None,
                             metric: bool | None = None,
                             status: bool | None = None,
                             persist: bool = True) -> None:
        if room is not None:
            self._show_room = bool(room)
            if persist:
                self._store.set_show_room(self._show_room)
        if metric is not None:
            self._show_metric = bool(metric)
            if persist:
                self._store.set_show_metric(self._show_metric)
        if status is not None:
            self._show_status = bool(status)
            if persist:
                self._store.set_show_status(self._show_status)
        self._refresh_subtitles()

    def set_filter(self, home: str | None, room: str | None,
                   *, persist: bool = True) -> None:
        if persist:
            self._store.set_filter(home, room)
        self._filter_home = home or None
        self._filter_room = room or None
        self._refresh_filter_buttons()
        self._rebuild()

    def filter_state(self) -> tuple[str | None, str | None]:
        return self._filter_home, self._filter_room

    def set_snap(self, enabled: bool, *, persist: bool = True) -> None:
        self._snap_enabled = bool(enabled)
        if persist:
            self._store.set_snap(self._snap_enabled)

    def set_blur(self, enabled: bool, *, persist: bool = True) -> None:
        self._blur = bool(enabled)
        if persist:
            self._store.set_blur(self._blur)
        self._apply_blur()

    def set_bg_image(self, path: str | None, *, persist: bool = True) -> None:
        self._bg_image = path or None
        if persist:
            self._store.set_bg_image(self._bg_image)
        self._apply_bg_image()

    def _apply_bg_image(self) -> None:
        root = self._root
        if not isinstance(root, _PanelFrame):
            return
        if self._bg_image:
            pm = QPixmap(self._bg_image)
            root.set_bg_pixmap(pm if not pm.isNull() else None)
        else:
            root.set_bg_pixmap(None)
        self._apply_styles()

    def _apply_blur(self) -> None:
        """Win11 亚克力毛玻璃；非 Windows 或 24H2 以下不可用时静默回退纯色。"""
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = int(self.winId())

            class ACCENTPOLICY(ctypes.Structure):
                _fields_ = [("AccentState", ctypes.c_int),
                            ("AccentFlags", ctypes.c_int),
                            ("GradientColor", ctypes.c_uint),
                            ("AnimationId", ctypes.c_int)]

            class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
                _fields_ = [("Attribute", ctypes.c_int),
                            ("Data", ctypes.POINTER(ACCENTPOLICY)),
                            ("SizeOfData", ctypes.c_size_t)]

            accent = ACCENTPOLICY()
            # 3 = ACCENT_ENABLE_BLURBEHIND, 4 = ACRYLICBLURBEHIND
            # Win11 24H2 上 acrylic(4) 首次合成会黑闪一帧，改用
            # blurbehind(3)：视觉接近，且不会黑屏
            accent.AccentState = 3 if self._blur else 0
            accent.AccentFlags = 2
            # AABBGGRR：淡白蒙层，配合窗口自身透明度
            accent.GradientColor = 0x33FFFFFF
            data = WINDOWCOMPOSITIONATTRIBDATA()
            data.Attribute = 19  # WCA_ACCENT_POLICY
            data.Data = ctypes.pointer(accent)
            data.SizeOfData = ctypes.sizeof(accent)
            user32 = ctypes.windll.user32
            setattr_fn = getattr(user32, "SetWindowCompositionAttribute", None)
            if setattr_fn is None:
                return
            setattr_fn(wintypes.HWND(hwnd), ctypes.byref(data))
        except Exception:
            # 任何平台/权限问题都只是少了磨砂，不影响功能
            return

    def _make_filter_button(self, kind: str) -> QPushButton:
        btn = QPushButton(kind, self._handle)
        btn.setObjectName("boardFilterBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFixedHeight(18)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        menu = QMenu(btn)
        btn.setMenu(menu)
        btn._menu = menu  # type: ignore[attr-defined]
        return btn

    def _refresh_filter_buttons(self) -> None:
        """按当前设备列表重建「家庭 / 房间」下拉，标注当前筛选。"""
        homes = sorted({d.home_name for d in self._devices
                        if d.home_name and d.home_name != "未知"})
        rooms = sorted({d.room_name for d in self._devices
                        if d.room_name and d.room_name != "未知"
                        and (not self._filter_home
                             or d.home_name == self._filter_home)})
        p = self._palette

        def _style(btn, text, active):
            btn.setText(f"{text} ▾")
            color = self.accent() if active else p.text_secondary
            btn.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none;"
                f" color: {color}; font-size: 8pt; padding: 0 2px; }}"
                f"QPushButton:hover {{ color: {self.accent()}; }}"
                "QPushButton::menu-indicator { image: none; width: 0; }")

        home_btn = getattr(self, "_home_btn", None)
        room_btn = getattr(self, "_room_btn", None)
        if home_btn is None or room_btn is None:
            return
        _style(home_btn, self._filter_home or "全部家庭", bool(self._filter_home))
        _style(room_btn, self._filter_room or "全部房间", bool(self._filter_room))
        home_btn.setToolTip("按家庭筛选卡片设备")
        room_btn.setToolTip("按房间筛选卡片设备")

        m = home_btn._menu  # type: ignore[attr-defined]
        m.clear()
        act_all = m.addAction("全部家庭")
        act_all.setCheckable(True)
        act_all.setChecked(not self._filter_home)
        act_all.triggered.connect(
            lambda _c=False: self.set_filter(None, None))
        for name in homes:
            act = m.addAction(name)
            act.setCheckable(True)
            act.setChecked(name == self._filter_home)
            act.triggered.connect(
                lambda _c=False, h=name: self.set_filter(h, None))

        r = room_btn._menu  # type: ignore[attr-defined]
        r.clear()
        ra = r.addAction("全部房间")
        ra.setCheckable(True)
        ra.setChecked(not self._filter_room)
        ra.triggered.connect(
            lambda _c=False: self.set_filter(self._filter_home, None))
        for name in rooms:
            act = r.addAction(name)
            act.setCheckable(True)
            act.setChecked(name == self._filter_room)
            act.triggered.connect(
                lambda _c=False, n=name: self.set_filter(self._filter_home, n))

    def _window_flags(self):
        """窗口标志：无边框 + Tool（不占任务栏），置顶按开关决定。

        非置顶时额外禁止窗口接受焦点：卡片是贴在桌面上的常驻面板，
        点一下只该响应这次点击，不该把焦点从用户正在用的窗口抢走。
        真正把它压在其它窗口之下由 _apply_z_order 完成（Qt 的
        WindowStaysOnBottomHint 在 Windows 上不生效）。
        """
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint)
        if self._topmost:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        return flags

    def set_topmost(self, topmost: bool, *, persist: bool = True) -> None:
        """切换置顶。默认关：与普通窗口一样会被别的窗口盖住。

        注意 Qt 在 Windows 上改窗口标志会**销毁并重建原生窗口**：窗口被隐藏、
        位置尺寸回到默认值。因此改完必须重新 show 并还原几何，否则卡片会
        跳到屏幕左上角。
        """
        topmost = bool(topmost)
        if topmost == self._topmost:
            if persist:
                self._store.set_topmost(topmost)
            self._refresh_pin_toggle()
            return
        self._topmost = topmost
        if persist:
            self._store.set_topmost(topmost)
        self._apply_window_flags()
        self._refresh_pin_toggle()

    def _toggle_topmost(self) -> None:
        """标题栏图钉：一键切换置顶。"""
        self.set_topmost(not self._topmost)

    def _refresh_pin_toggle(self) -> None:
        """图钉按钮跟随置顶状态：选中时主题色底 + 实心钉，取消后恢复普通按钮。"""
        btn = getattr(self, "_pin_toggle", None)
        if btn is None:
            return
        if self._topmost:
            btn.setStyleSheet(
                f"QPushButton {{ background: {SiColors.THEME}; border: none;"
                " border-radius: 11px; }"
                f"QPushButton:hover {{ background: {SiColors.THEME_CHECKED_HOVER}; }}")
            btn.setIcon(qta.icon("mdi.pin", color=SiColors.ON_THEME_TEXT))
            btn.setToolTip("取消置顶")
            btn._icon_name = "mdi.pin"
        else:
            btn.setStyleSheet(_board_btn_qss(self._palette))
            btn.setIcon(qta.icon("mdi.pin-outline",
                                 color=self._palette.text_primary))
            btn.setToolTip("置顶")
            btn._icon_name = "mdi.pin-outline"

    def _apply_window_flags(self) -> None:
        visible = self.isVisible()
        geo = self.geometry()
        self.setWindowFlags(self._window_flags())
        # setWindowFlags 后窗口不可见；即使原来可见也要重新 show
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        if visible:
            self.show()
            self.setGeometry(geo)
            # 折叠态高度只有 32px，show 之后重新贴回原尺寸
            if not self._collapsed:
                self._apply_expanded_geometry()
                self._apply_opacity()
            # show 之后系统会把窗口摆到最前，等这一轮事件处理完再按
            # 置顶开关归位（非置顶要压回最底层）
            QTimer.singleShot(0, self._apply_z_order)

    def is_topmost(self) -> bool:
        return self._topmost

    def _apply_z_order(self) -> None:
        """按置顶开关把窗口放到最顶层或最底层。

        Qt 的 WindowStaysOnBottomHint 在 Windows 上不生效：非置顶的卡片
        一旦被点击或重新 show 就会浮到其它窗口之上，把用户正在用的程序
        盖住。这里直接调 SetWindowPos 控制 z-order，HWND_BOTTOM 表示压在
        所有普通窗口之下（仍在桌面之上），HWND_TOPMOST 表示置顶。
        """
        import shiboken6

        # 延时调用（showEvent 后的单次定时器）可能落在窗口已销毁之后
        if not shiboken6.isValid(self) or not self.isVisible():
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_uint,
            ]
            user32.SetWindowPos.restype = wintypes.BOOL
            # 64 位下 hWndInsertAfter 必须按指针传，-1/1 直接传会截断。
            # 用户从托盘/菜单/设置里「显示卡片」时置 _raise_mode，此时把卡片
            # 抬到普通窗口之上（HWND_TOP，非置顶），否则它会被当前最大化的
            # 窗口完全盖住 —— 用户看到的正是「点了显示却什么都没出现」。
            # 未主动显示时仍压回桌面层（HWND_BOTTOM），避免长期盖住别人的程序。
            if self._topmost:
                insert_after = wintypes.HWND(_HWND_TOPMOST)
            elif getattr(self, "_raise_mode", False):
                insert_after = wintypes.HWND(0)  # HWND_TOP
            else:
                insert_after = wintypes.HWND(_HWND_BOTTOM)
            user32.SetWindowPos(
                wintypes.HWND(int(self.winId())), insert_after,
                0, 0, 0, 0,
                _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE)
        except Exception:
            # 非 Windows 或原生窗口尚未就绪：退化成普通窗口的层级行为
            pass

    def apply_z_order(self) -> None:
        """按当前置顶状态立即归位（主窗口显示卡片后调用）。"""
        self._apply_z_order()

    def _apply_styles(self) -> None:
        """按当前配色表重设所有内联样式（主题切换与改背景色共用）。"""
        p = self._palette
        r = self._radius
        if self._bg_image:
            # 有背景图时底板自绘，样式表让出底色，避免盖住图片
            self._root.setStyleSheet(
                "QFrame#boardPanel { background: transparent; border: none; }")
        else:
            self._root.setStyleSheet(
                f"QFrame#boardPanel {{ background: {p.window_bg};"
                f" border: 1px solid {p.line}; border-radius: {r}px; }}")
        if isinstance(self._root, _PanelFrame):
            self._root.set_radius_px(r)
            self._root.set_border_color(
                QColor(self.accent()) if self._accent else QColor(p.line))
        self._bar.setStyleSheet(
            f"QFrame#boardBar {{ background: {p.window_bg};"
            f" border: 1px solid {p.line}; border-radius: {r}px; }}")
        self._title.setStyleSheet(
            f"color: {p.text_secondary}; background: transparent;")
        self._empty.setStyleSheet(
            f"color: {p.text_secondary}; background: transparent; font-size: 9pt;")
        grip = getattr(self, "_bar_grip", None)
        if grip is not None:
            grip.setStyleSheet(
                f"color: {p.text_muted}; background: transparent; font-size: 9pt;")
        bar_title = getattr(self, "_bar_title", None)
        if bar_title is not None:
            bar_title.setStyleSheet(
                f"color: {p.text_secondary}; background: transparent;"
                " font-size: 8pt;")
        scroll = getattr(self, "_scroll", None)
        if scroll is not None:
            scroll.setStyleSheet(
                "QScrollArea { background: transparent; border: none; }"
                "QScrollBar:vertical { background: transparent; width: 6px;"
                " margin: 0 2px 0 0; }"
                f"QScrollBar::handle:vertical {{ background: {p.scrollbar};"
                " border-radius: 3px; min-height: 30px; }"
                f"QScrollBar::handle:vertical:hover {{ background: {p.scrollbar_hover}; }}"
                "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
                "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical"
                " { background: none; }")
        for btn in self._tool_buttons:
            btn.setStyleSheet(_board_btn_qss(p))
            btn.setIcon(qta.icon(btn._icon_name, color=p.text_primary))
        divider = getattr(self, "_tool_divider", None)
        if divider is not None:
            divider.setStyleSheet(
                f"QFrame {{ background: {p.line}; border: none; }}")
        lock_btn = getattr(self, "_lock_btn", None)
        if lock_btn is not None:
            lock_btn.setStyleSheet(
                f"QPushButton {{ background: {p.surface}; border: 1px solid {p.line};"
                f" border-radius: 9px; }}"
                f"QPushButton:hover {{ background: {p.btn_hover};"
                f" border-color: {SiColors.THEME}; }}")
            # 图标表达"点击后会发生什么"：锁定态下显示开锁（点它解锁）
            lock_btn.setIcon(qta.icon("mdi.lock-open-variant", color=SiColors.THEME))
        # 卡片与状态点
        grid = getattr(self, "_grid", None)
        if grid is not None:
            for i in range(grid.count()):
                card = grid.itemAt(i).widget()
                if card is not None:
                    card.retheme()
        if self._collapsed:
            self._sync_dots()
        # 图钉的选中态由置顶开关决定：统一按钮样式之后再单独覆盖
        self._refresh_pin_toggle()
        # 筛选按钮选中态用主题色（选中底色随主题变化）——缺这一行时
        # 切主题后筛选按钮的选中态颜色停留旧主题，与被选中的事实不符
        self._refresh_filter_buttons()


    def _apply_opacity(self, *, animate: bool = False) -> None:
        """按「悬停恢复」状态设置窗口透明度。

        animate=True 只给鼠标进出用：从 30% 瞬间跳到 100% 太突兀，用一段
        短过渡；拖动透明度滑块、切换置顶重建窗口等场景必须即时，否则
        滑块跟手性会被动画拖慢。
        """
        # 管理对话框打开时预览透明度：暂停「悬停恢复不透明」，
        # 否则鼠标移到对话框上经过卡片会把预览值顶回 1.0
        previewing = self.property("previewing")
        opaque = self._force_opaque and not previewing
        target = 1.0 if opaque else self._opacity
        # 关键：不要再对窗口用 setWindowOpacity。
        # 无边框 + 半透明窗口一旦被设成 <1 的 windowOpacity，Windows 会把它
        # 变成分层窗口（layered），未被圆角覆盖的区域就会被合成为纯黑 ——
        # 这正是「第一张卡正常、新建卡四角发黑」的真正原因（新建卡默认
        # opacity=0.92，老卡是 1.0）。改为把透明度画进颜色 alpha，窗口
        # 本身始终 1.0 不透明，圆角外依旧透出桌面。
        self._stop_opacity_anim()
        self.setWindowOpacity(1.0)
        self._paint_alpha = float(target)
        self.update()

    def _stop_opacity_anim(self) -> None:
        anim = getattr(self, "_opacity_anim", None)
        if anim is not None:
            anim.stop()

    def _animate_window_opacity(self, target: float) -> None:
        """悬停恢复/移开回落：从当前值短动画过渡到目标值。"""
        current = self.windowOpacity()
        if abs(current - target) < 0.005:
            self._stop_opacity_anim()
            return
        anim = getattr(self, "_opacity_anim", None)
        if anim is None:
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(_OPACITY_FADE_MS)
            anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
            self._opacity_anim = anim
        anim.stop()
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.start()

    def set_opacity(self, value: float, *, persist: bool = True) -> None:
        """设定透明度；persist=True 时同步落盘（滑块拖动过程每步都落盘）。"""
        self._opacity = _clamp_opacity(value)
        if persist:
            self._store.set_opacity(self._opacity)
        self._apply_opacity()

    def opacity(self) -> float:
        return self._opacity

    def set_previewing(self, previewing: bool) -> None:
        """管理对话框打开/关闭时调用：预览期间暂停「悬停恢复不透明」。"""
        self.setProperty("previewing", bool(previewing))
        self._apply_opacity()

    def enterEvent(self, event) -> None:  # noqa: N802
        # 鼠标进入即恢复不透明：半透明时文字难读、看不清开关状态
        self._force_opaque = True
        self._apply_opacity(animate=True)
        self._refresh_lock_btn()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._force_opaque = False
        self._apply_opacity(animate=True)
        btn = getattr(self, "_lock_btn", None)
        if btn is not None:
            btn.hide()
        super().leaveEvent(event)

    # ---------- 折叠 / 展开 ----------

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def _collapse(self) -> None:
        if self._collapsed:
            return
        self._swap_to_collapsed()
        self._store.set_collapsed(True)

    def _expand(self) -> None:
        if not self._collapsed:
            return
        self._swap_to_expanded()
        self._store.set_collapsed(False)

    def toggle_collapse(self) -> None:
        """托盘菜单「收起卡片」用：折叠时展开，已折叠直接切换。"""
        if self._collapsed:
            self._expand()
        else:
            self._collapse()

    def _swap_to_collapsed(self) -> None:
        """收起为细横条：**宽度锁定为展开态宽度**。

        曾经这里按「设备台数」逐台加宽（每台 14px），1 列摆放时设备一多，
        横条会比展开态宽出好几倍，把桌面分区撑开（20 台时 497px vs 188px）。
        现在宽度只由列数决定，装不下的设备信息在横条内部降级表达
        （缩小状态点 → 聚合比例条），见 _sync_dots。
        """
        geo = self.geometry()
        self._expanded_geom = (geo.x(), geo.y(), self._board_width(), self._board_height())
        self._root.hide()
        self._bar.show()
        self._collapsed = True
        # 先摘掉上一轮的状态行再 resize：旧聚合条/计数 label 的
        # minimumWidth 会把 resize 顶大（单排 1 张时 148 被顶成 165），
        # 之后再按新宽度重建状态行
        self._clear_dots()
        # 布局最小宽会被 Qt 回写到 minimumSize() 且延迟生效：旧状态行
        # （聚合条+计数）的最小宽 165 会钳制这里的 resize，必须先重置
        self.setMinimumSize(0, 0)
        self.resize(self._board_width(), _COLLAPSE_HEIGHT)
        self._sync_dots()
        # 折叠/展开不淡变透明度：windowOpacity 是用户设定值，动画会
        # 在中途覆盖它并在结束时跳回，观感是一次闪烁
        self._apply_opacity()

    def _swap_to_expanded(self) -> None:
        self._bar.hide()
        self._root.show()
        self._collapsed = False
        self._apply_expanded_geometry()
        # 折叠期间主窗口推送设备清单时走的是 _sync_dots（不建卡），
        # 展开必须按最新清单重建一次，否则会停在构造期那份空网格上
        # ——用户看到的就是「收着有状态点、展开却说还没有添加设备」。
        self._rebuild()
        self._apply_opacity()

    # ---------- 自绘悬浮提示 ----------

    def _install_hint_filters(self) -> None:
        """给所有带 tooltip 的子控件挂上事件过滤器，改用自绘提示。

        原生 QToolTip 在卡片这种「半透明 + 多层自定义样式」的窗口里不可控：
        实测它会被渲染成全透明（alpha=0）或落到系统深色样式上，出现黑底深字。
        自绘一个 ToolTip 型小窗，配色完全由当前调色板决定，深浅主题都不会错。
        """
        for widget in self.findChildren(QWidget):
            if widget is not self and widget.toolTip():
                widget.installEventFilter(self)

    def _ensure_hint(self):
        hint = getattr(self, "_hint", None)
        if hint is None:
            hint = _FloatingHint(None)
            hint.hide()
            self._hint = hint
        return hint

    def _show_hint(self, text: str, global_pos) -> None:
        hint = self._ensure_hint()
        p = self._palette
        hint.set_colors(p.window_bg, p.text_primary, p.line)
        hint.setText(text)
        hint.adjustSize()
        hint.move(global_pos + QPoint(12, 18))
        hint.show()
        hint.raise_()

    def _hide_hint(self) -> None:
        hint = getattr(self, "_hint", None)
        if hint is not None:
            hint.hide()

    # ---------- 面板上拖拽排序 ----------

    def _card_drag_event(self, card, key: tuple[str, str], event) -> bool:
        """按住卡片横/纵向拖动 → 调整顺序；松手后落盘并重建。

        窗口拖动只发生在标题行、面板空白与折叠横条上，卡片区域本来就是空闲的，
        所以这里不会和"移动窗口"打架。锁定状态下禁用（锁定=冻结布局）。
        """
        if self._locked:
            return False
        etype = event.type()
        if etype == QEvent.Type.MouseButtonPress:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            self._reorder_state = {
                "key": key,
                "origin": event.globalPosition().toPoint(),
                "moved": False,
            }
            return False      # 让卡片保留按下反馈
        if etype == QEvent.Type.MouseMove:
            state = getattr(self, "_reorder_state", None)
            if not state or state["key"] != key:
                return False
            pos = event.globalPosition().toPoint()
            if not state["moved"]:
                if (pos - state["origin"]).manhattanLength() < _REORDER_THRESHOLD:
                    return False
                state["moved"] = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                # 让"正在被拖"看得见：源卡片变半透明 + 一个跟随光标的浮动标签
                self._set_card_lifted(card, True)
                self._show_drag_ghost(card, pos)
            else:
                self._move_drag_ghost(pos)
            self._highlight_drop_target(pos, key)
            return True       # 拖动期间吞掉移动，避免卡片自身抖动
        if etype == QEvent.Type.MouseButtonRelease:
            state = getattr(self, "_reorder_state", None)
            self._reorder_state = None
            if not state or state["key"] != key:
                return False
            if not state["moved"]:
                return False  # 普通点击：交给卡片（打开详情）
            target = self._card_key_at(event.globalPosition().toPoint(), exclude=key)
            self._clear_drop_highlight()
            self._set_card_lifted(card, False)
            self.unsetCursor()
            if target is not None:
                # 松手时让幽灵先“飞入”目标格，再重排，视觉上像卡片落位
                self._animate_ghost_landing(target, lambda: self._move_item(key, target))
            else:
                self._hide_drag_ghost()
            return True       # 吞掉松手，避免又触发"打开详情"
        return False

    def _card_title(self, key: tuple[str, str]) -> str:
        _kind, ident = key
        card = getattr(self, "_cards", {}).get(ident)
        return card._name.text() if card is not None else "设备"

    def _set_card_lifted(self, card, lifted: bool) -> None:
        """拖动中的源卡片压暗，明确"它正被拿起"。"""
        if card is None:
            return
        if lifted:
            from PySide6.QtWidgets import QGraphicsOpacityEffect

            eff = QGraphicsOpacityEffect(card)
            eff.setOpacity(0.45)
            card.setGraphicsEffect(eff)
        else:
            card.setGraphicsEffect(None)

    def _ensure_drag_ghost(self):
        ghost = getattr(self, "_drag_ghost", None)
        if ghost is None:
            ghost = _CardGhost(None)
            ghost.hide()
            self._drag_ghost = ghost
        return ghost

    def _show_drag_ghost(self, card, global_pos) -> None:
        """跟随光标的整卡快照；比文字浮标更直观，也不会截断长设备名。"""
        ghost = self._ensure_drag_ghost()
        old_fade = getattr(ghost, "_fade_out_anim", None)
        if old_fade is not None:
            old_fade.stop()
        ghost.set_card_pixmap(card.grab())
        # 记录按下点在卡片内的位置，让幽灵始终“贴着手指”，不会一出现就跳一下
        self._drag_grab_offset = card.mapFromGlobal(global_pos)
        ghost.move(global_pos - self._drag_grab_offset)
        ghost.setWindowOpacity(0.0)
        ghost.show()
        ghost.raise_()
        from PySide6.QtCore import QPropertyAnimation
        anim = QPropertyAnimation(ghost, b"windowOpacity", ghost)
        anim.setDuration(110)
        anim.setStartValue(0.0)
        anim.setEndValue(0.96)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        ghost._fade_anim = anim

    def _move_drag_ghost(self, global_pos) -> None:
        ghost = getattr(self, "_drag_ghost", None)
        if ghost is not None and ghost.isVisible():
            offset = getattr(self, "_drag_grab_offset", QPoint(12, 12))
            ghost.move(global_pos - offset)

    def _hide_drag_ghost(self) -> None:
        ghost = getattr(self, "_drag_ghost", None)
        if ghost is not None:
            # 松手后不要瞬间消失：快速淡出，视觉上像是“落”回卡片。
            old = getattr(ghost, "_fade_out_anim", None)
            if old is not None:
                old.stop()
            anim = QPropertyAnimation(ghost, b"windowOpacity", ghost)
            anim.setDuration(120)
            anim.setStartValue(ghost.windowOpacity())
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.InCubic)
            anim.finished.connect(ghost.hide)
            ghost._fade_out_anim = anim
            anim.start()

    def _animate_ghost_landing(self, target_key, done) -> None:
        """把拖拽幽灵动画到目标卡片位置，再执行重排。

        比“松手即消失”更有落位感：幽灵沿最短路径吸附到空出的格位，结束后
        列表以新顺序重建，用户能看清卡片换了位置。
        """
        ghost = getattr(self, "_drag_ghost", None)
        card = self._all_cards().get(target_key)
        if ghost is None or card is None or not ghost.isVisible():
            self._hide_drag_ghost()
            if done is not None:
                done()
            return
        from PySide6.QtCore import QRect as _QRect
        end = _QRect(card.mapToGlobal(QPoint(0, 0)), card.size())
        old = getattr(ghost, "_land_anim", None)
        if old is not None:
            old.stop()
        anim = QPropertyAnimation(ghost, b"geometry", ghost)
        # 落位：稍长的 220ms + OutQuint，先快后缓地“咔哒”吸附，避免生硬
        anim.setDuration(220)
        anim.setStartValue(ghost.geometry())
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve.Type.OutQuint)

        def _finished():
            try:
                if done is not None:
                    done()
            finally:
                ghost.hide()

        anim.finished.connect(_finished)
        ghost._land_anim = anim
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def _card_key_at(self, global_pos, *, exclude=None):
        """落点处的卡片 key；用于计算拖拽目标。"""
        for key, card in self._all_cards().items():
            if key == exclude:
                continue
            local = card.mapFromGlobal(global_pos)
            if card.rect().contains(local):
                return key
        return None

    def _all_cards(self) -> dict:
        return {("device", did): card for did, card in getattr(self, "_cards", {}).items()}

    def _highlight_drop_target(self, global_pos, source_key) -> None:
        target = self._card_key_at(global_pos, exclude=source_key)
        if target == getattr(self, "_drop_target_key", None):
            return
        self._clear_drop_highlight()
        self._drop_target_key = target
        if target is None:
            return
        card = self._all_cards().get(target)
        if card is not None and hasattr(card, "set_drop_target"):
            # 自绘覆盖层：不改 border 宽度，避免内容区缩水、长设备名换行
            card.set_drop_target(True)

    def _clear_drop_highlight(self) -> None:
        target = getattr(self, "_drop_target_key", None)
        self._drop_target_key = None
        if target is None:
            return
        card = self._all_cards().get(target)
        if card is not None and hasattr(card, "set_drop_target"):
            card.set_drop_target(False)

    def _move_item(self, source_key: tuple[str, str], target_key: tuple[str, str]) -> None:
        """把 source 挪到 target 的位置（其余顺次平移），落盘并重建。

        位置按**拖动前**的下标算：先记下 source/target 原始下标，移除 source 后
        再插回 target 的原下标。这样"往前拖"和"往后拖"都能得到直觉上的交换效果
        （直接用移除后的 target 下标会漏掉一处偏移，导致相邻两格拖不动）。
        """
        ordered = [("device", obj.did) for kind, obj in self._content_items()
                   if kind == "device"]
        if source_key not in ordered or target_key not in ordered:
            return
        src_idx = ordered.index(source_key)
        tgt_idx = ordered.index(target_key)
        ordered.pop(src_idx)
        ordered.insert(tgt_idx, source_key)
        new_order = [{"type": "device", "id": i} for _t, i in ordered]
        # 保留未渲染的条目（例如设备暂时不在列表里），附在末尾不丢
        known = {tuple((e["type"], e["id"])) for e in new_order}
        for entry in self._order:
            key = (entry.get("type"), entry.get("id"))
            if key not in known and key[0] == "device":
                new_order.append({"type": "device", "id": key[1]})
                known.add(key)
        self._order = new_order
        self._store.save_order(new_order)
        self._rebuild()

    # ---------- 锁定 ----------

    def is_locked(self) -> bool:
        return self._locked

    def set_locked(self, locked: bool, *, persist: bool = True) -> None:
        """切换锁定：隐藏标题栏、禁止拖动、形态固定（不能收起/展开）。

        解锁必须留有独立通道（悬停浮锁 / 右键菜单 / 托盘菜单），
        否则一旦锁定、标题栏也被隐藏，用户就再也点不到任何入口。
        """
        locked = bool(locked)
        if locked == self._locked:
            if persist:
                self._store.set_locked(locked)
            return
        self._locked = locked
        if persist:
            self._store.set_locked(locked)
        self._apply_locked()

    def _apply_locked(self) -> None:
        handle = getattr(self, "_handle", None)
        if handle is not None:
            handle.setVisible(not self._locked)
            # 关键：隐藏标题栏后必须先把布局的最小高度重算一遍再 resize。
            # 否则内外两层布局都还按"标题栏在"缓存着最小高度（+28px），
            # resize 会被夹回去——锁定后窗口留在原高度，顶部省下的空间全
            # 跑到卡片下方，看起来就是"底部多了一条空行"（用户实测反馈）。
            self._activate_layout(self._root)
            self._activate_layout(self)
        if self._locked:
            # 悬停浮锁是"可发现"的那条解锁路，锁定后立刻给一次提示
            self._lock_btn.setToolTip("解锁")
        if not self._collapsed:
            self.resize(self._board_width(), self._board_height())
            self._remember_geometry()
        # 锁定后不允许停在"拖动中"的中间态
        self._press_origin = None
        self.unsetCursor()
        # 若光标此刻已在面板上（例如从管理窗勾选锁定），浮锁要立刻可见，
        # 不能等用户移出再移入才触发 enterEvent
        self._refresh_lock_btn()
        self._position_lock_btn()

    @staticmethod
    def _activate_layout(widget) -> None:
        """让布局的最小尺寸立刻反映控件显隐（不等下一轮事件循环）。"""
        lay = widget.layout() if widget is not None else None
        if lay is not None:
            lay.invalidate()
            lay.activate()

    def _position_lock_btn(self) -> None:
        """把浮锁按钮贴在当前可见面板的右上角。"""
        if not hasattr(self, "_lock_btn"):
            return
        host = self._bar if self._collapsed else self._root
        if host is None or not host.isVisible():
            return
        size = self._lock_btn.width()
        self._lock_btn.move(
            max(0, host.geometry().right() - size - 2),
            max(0, host.geometry().top() + 2))
        self._lock_btn.raise_()

    def _refresh_lock_btn(self) -> None:
        """只在锁定且鼠标悬停时显示浮锁（平时不干扰观感）。"""
        btn = getattr(self, "_lock_btn", None)
        if btn is None:
            return
        if not self._locked:
            btn.hide()
            return
        btn.setVisible(self.underMouse())
        if btn.isVisible():
            self._position_lock_btn()

    # ---------- 折叠横条的状态表达 ----------

    def _relayout_bar(self) -> None:
        """状态区内容变化后强制重排横条布局。

        Qt 在隐藏控件后不会自动重排已有项的几何：隐藏标题时若不手动
        activate，标题仍占着原位置，状态区就和它叠在一起（实测截图如此）。
        """
        self._dot_host.updateGeometry()
        lay = self._bar.layout()
        if lay is not None:
            lay.activate()

    def _dots_area_width(self, *, title: bool) -> int:
        """状态区可用宽度：总宽 - 固定开销 - 间距 -（标题宽）。"""
        spaces = 6 * (3 if title else 2)
        title_w = self._bar_title.sizeHint().width() if title else 0
        return max(0, self.width() - _BAR_FIXED_W - spaces - title_w)

    def _dot_plan(self, count: int):
        """挑一套排布：(点径, 间距, 是否保留标题)；None 表示该走聚合条。

        先把所有点径按"能保留标题"筛一遍取最大档，全都放不下才退到
        无标题方案。不能逐级"先试带标题再试不带"——第一档无标题刚好
        放得下就返回的话，更小点径 + 标题的方案永远轮不到，标题白白
        被牺牲（16 台设备时就是这样：9px 无标题塞得下，5px + 标题也塞得下）。
        """
        for dot, gap in _DOT_STEPS:
            need = count * (dot + gap) - gap
            if need <= self._dots_area_width(title=True):
                return dot, gap, True
        for dot, gap in _DOT_STEPS:
            need = count * (dot + gap) - gap
            if need <= self._dots_area_width(title=False):
                return dot, gap, False
        return None

    @staticmethod
    def _bar_tooltip(items: list) -> str:
        """折叠横条的明细 tooltip：聚合模式下这是唯一的逐台信息入口。"""
        lines = []
        for dev, state, online in items:
            if not online:
                text = "离线"
            elif state is True:
                text = "开"
            elif state is False:
                text = "关"
            else:
                text = "状态未知"
            lines.append(f"{dev.name}（{dev.room_name}）· {text}")
        if len(lines) > 20:
            lines = lines[:20] + [f"… 另有 {len(lines) - 20} 台"]
        return "\n".join(lines)

    def _collapsed_items(self) -> list:
        lookup = {d.did: d for d in self._devices}
        items = []
        for did in self._dids:
            dev = lookup.get(did)
            if dev is None:
                continue
            items.append((dev, self._known_power.get(did), dev.online))
        return items

    def _clear_dots(self) -> None:
        """摘掉折叠横条上一轮的状态行（状态点/聚合条/计数）。

        先摘掉父子关系再 deleteLater：只是移出布局的话，旧控件
        （几何还是旧宽度）会继续画在新内容上面，表现为「换成小圆点后
        屏幕上却是一排长条」。另外旧控件的 minimumWidth 会把之后的
        resize 顶大（单排 1 张时 148 被顶成 165），折叠/改列数前必须先清。
        """
        while self._dot_lay.count():
            item = self._dot_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _sync_dots(self) -> None:
        """重建折叠横条的状态表达：逐台状态点，太多则降级为聚合比例条。

        降级顺序（宽度固定，绝不撑宽窗口）：
            9px 点 → 7px → 5px（每级都先试着保留标题，再牺牲标题）
            → 仍放不下：一条「开/关/离线」比例段 + "n/m 开" 计数，
              逐台明细进 tooltip。
        """

        self._clear_dots()

        items = self._collapsed_items()
        self._bar.setToolTip(self._bar_tooltip(items))
        if not items:
            self._bar_title.setVisible(True)
            self._dot_lay.setSpacing(5)
            self._dot_lay.addStretch(1)
            self._relayout_bar()
            return

        plan = self._dot_plan(len(items))
        if plan is not None:
            dot, gap, show_title = plan
            self._bar_title.setVisible(show_title)
            self._dot_lay.setSpacing(gap)
            radius = max(2, dot // 2)
            for dev, state, online in items:
                point = QLabel()
                point.setFixedSize(dot, dot)
                point.setAlignment(Qt.AlignmentFlag.AlignCenter)
                if not online:
                    color, border = "transparent", self._palette.offline_sub
                elif state is True:
                    color, border = SiColors.THEME, SiColors.THEME
                elif state is False:
                    color, border = self._palette.state_off, self._palette.state_off
                else:
                    color, border = "transparent", self._palette.state_unknown_border
                point.setStyleSheet(
                    f"QLabel {{ background: {color}; border: 1px solid {border};"
                    f" border-radius: {radius}px; }}")
                self._dot_lay.addWidget(point)
            self._dot_lay.addStretch(1)
            self._relayout_bar()
            return

        # 聚合模式：比例段（逐台明细在 tooltip 里）
        self._bar_title.setVisible(self.width() >= _BAR_TITLE_MIN_W)
        self._dot_lay.setSpacing(6)
        bar = _AggregateBar(self._dot_host)
        bar.set_states([(state, online) for _dev, state, online in items],
                       self._palette)
        self._dot_lay.addWidget(bar, stretch=1)
        self._relayout_bar()

    # ---------- 数据 ----------

    def set_devices(self, devices: list[DeviceInfo],
                    known_power: dict[str, bool | None]) -> None:
        """由主窗口在设备列表刷新 / 开关状态变化后推送。"""
        self._devices = list(devices)
        self._known_power = dict(known_power)
        self._dids = self._store.load_devices()
        signature = (
            tuple(self._dids),
            tuple((d.did, d.name, d.room_name, bool(d.online)) for d in self._devices),
        )
        unchanged = signature == getattr(self, "_device_signature", None)
        self._device_signature = signature
        if unchanged:
            # 单纯显示/隐藏或开关同步不应重建整张网格：重建会触发
            # refresh_power 风暴，并让卡片丢失悬停/滚动位置
            self._refresh_filter_buttons()
            if self._collapsed:
                self._sync_dots()
            else:
                self._refresh_subtitles()
            return
        if self._collapsed:
            # 设备数量变化会改变状态行内容，横条宽度要重新锚到展开宽度
            # （先清旧状态行，否则其最小宽会把 resize 顶大）
            self._clear_dots()
            self.setMinimumSize(0, 0)
            self.resize(self._board_width(), _COLLAPSE_HEIGHT)
            self._sync_dots()
        else:
            self._rebuild()

    def set_metrics(self, metrics: dict[str, str | None]) -> None:
        """主窗口温湿度读数同步：就地刷新可见卡片副标题。

        读数始终记进内存（隐藏时也要记），下次显示由 showEvent 补回，
        否则卡片隐藏期间更新的读数会一直显示旧值。
        """
        import shiboken6

        if not shiboken6.isValid(self):
            return
        self._metrics = dict(metrics)
        if self._collapsed or not self.isVisible():
            return
        self._refresh_subtitles()

    def _refresh_subtitles(self) -> None:
        """按当前设备/读数重算所有卡片副标题（房间 | 外显 | 状态，按开关）。"""
        lookup = {d.did: d for d in self._devices}
        for did, card in getattr(self, "_cards", {}).items():
            dev = lookup.get(did)
            if dev is None:
                continue
            card.set_subtitle(card._sub_text(dev, self._metrics.get(did)))
            known = self._known_power.get(did)
            if known is not None and getattr(card, "_power_btn", None) is not None:
                card.set_power_state(known)

    def showEvent(self, event) -> None:  # noqa: N802
        # 先套用磨砂再显示：等 show 之后再调用，窗口会先以纯黑底合成
        # 一帧，就是用户看到的「黑闪一下」。
        if self._blur:
            try:
                self.winId()
                self._apply_blur()
            except Exception:
                pass
        # 无边框 + 半透明窗口首次合成会先出一帧纯黑（DWM 还没拿到内容
        # alpha）。以前把不透明度压到 0 再淡入来藏黑帧，但一旦淡入动画
        # 被系统节流/打断，窗口就永久停在 0 透明度 = 完全看不见（用户反馈
        # 「卡片一直无法显示」）。改为显示前直接设成目标透明度，黑帧靠上面
        # 的「先套磨砂再显示」消除，绝不会因为动画没跑而隐身。
        self._stop_opacity_anim()
        # 同样改用底色 alpha 表达透明度，窗口本身保持不透明
        self._paint_alpha = float(self._opacity)
        self.setWindowOpacity(1.0)
        super().showEvent(event)
        # 显示时把隐藏期间累积的读数补回卡片
        self._refresh_subtitles()
        # show 之后窗口默认落在最前，等这一轮事件处理完再按置顶开关归位
        QTimer.singleShot(0, self._apply_z_order)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        # 非置顶时窗口被激活（用户点了卡片）会被系统提到前面，立刻压回
        # 底层；置顶时 WindowStaysOnTopHint 已经保证层级，不需要处理
        if (event.type() == QEvent.Type.ActivationChange
                and self.isActiveWindow() and not self._topmost):
            QTimer.singleShot(0, self._apply_z_order)

    def tracked_dids(self) -> list[str]:
        """卡片上放着的设备 did（不含场景），供主窗口纳入轮询。

        这里返回的是「钉住」的全量设备，不跟着房间筛选走：筛选只是视图，
        被筛掉的卡片随时可能因为用户切换家庭/房间重新出现，读数与开关状态
        必须一直新鲜。
        """
        return list(self._dids)

    def visible_dids(self) -> list[str]:
        """当前筛选条件下真正画在卡片上的设备 did（测试与调试用）。"""
        lookup = {d.did: d for d in self._devices}
        return [did for did in self._dids
                if (dev := lookup.get(did)) is not None and self._match_filter(dev)]

    def hide_by_user(self) -> None:
        """用户主动隐藏（点 ×）。

        只是本次收起：是否随应用启动显示由设置里的「桌面卡片」开关决定
        （self._store.enabled），这里不改任何持久化状态，所以重启后
        开关仍开着就还会出现。
        """
        self._hidden_by_user = True
        self.hide()

    def refresh_power(self, dids: list[str]) -> None:
        """补拉尚未确认开关能力的设备状态（与托盘窗口同一套串行队列）。"""
        dids = [d for d in dids if d and self._known_power.get(d) is None]
        if not dids:
            return
        # 快照版本号：回来时若用户已经点过这台设备，丢弃这条旧结果
        snapshot = dict(self._power_gen)
        self._jobs.submit(
            lambda: self._service.power_states(dids),
            on_success=lambda states, snap=snapshot: self._apply_power(states, snap),
            on_error=lambda _: None,
        )

    def _apply_power(self, states: dict[str, bool | None],
                     snapshot: dict[str, int] | None = None) -> None:
        import shiboken6

        if not shiboken6.isValid(self):
            return
        states = {d: s for d, s in states.items()
                  if snapshot is None
                  or snapshot.get(d, 0) == self._power_gen.get(d, 0)}
        self._known_power.update(states)
        if self._collapsed:
            self._sync_dots()
            return
        for did, state in states.items():
            card = getattr(self, "_cards", {}).get(did)
            if card is not None and shiboken6.isValid(card):
                card.set_power_state(state)

    # ---------- 卡片网格 ----------

    def _match_filter(self, dev: DeviceInfo) -> bool:
        """家庭 / 房间筛选：任一为 None 表示不限。"""
        if self._filter_home and dev.home_name != self._filter_home:
            return False
        if self._filter_room and dev.room_name != self._filter_room:
            return False
        return True

    def _content_items(self) -> list[tuple[str, object]]:
        """按 order 顺序返回卡片设备；order 里没登记的补到末尾。"""
        dev_map = {d.did: d for d in self._devices}
        items: list[tuple[str, object]] = []
        seen: set[tuple[str, str]] = set()
        for entry in self._order:
            t, i = entry.get("type"), entry.get("id")
            key = (t, i)
            if key in seen:
                continue
            if t == "device" and i in dev_map:
                if not self._match_filter(dev_map[i]):
                    continue
                items.append(("device", dev_map[i]))
                seen.add(key)
        for did in self._dids:
            if ("device", did) not in seen and did in dev_map:
                if not self._match_filter(dev_map[did]):
                    continue
                items.append(("device", dev_map[did]))
                seen.add(("device", did))
        return items

    def _rebuild(self) -> None:
        self._destroy_grid()
        # 每次重建都读最新清单：管理对话框保存或改列数后，内存里的
        # _dids 可能是旧的，只有读盘才不会用过期清单排版
        self._dids = self._store.load_devices()
        self._order = self._store.load_order()
        self._refresh_filter_buttons()
        items = self._content_items()
        # 标题带产品名：桌面上可能同时开着一堆卡片，得能认出这是谁家的；
        # 窄卡片放不下全名，按剩余宽度省略（完整名在 tooltip 里）
        self._update_title(len(items))
        if not items:
            self._empty.show()
            self._scroll.hide()
            # 设备数从 >0 变 0 也要走尺寸收口，否则窗口留着旧的大尺寸
            self._fit_after_rebuild()
            return
        self._empty.hide()
        self._scroll.show()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(_GRID_SPACING)
        grid.setVerticalSpacing(_GRID_SPACING)
        cols = self._grid_columns()
        for c in range(cols):
            grid.setColumnStretch(c, 0)
            grid.setColumnMinimumWidth(c, self.card_width())
        grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._cards = {}
        for idx, (kind, obj) in enumerate(items):
            card = _BoardCard(self, obj, self._known_power.get(obj.did))
            self._cards[obj.did] = card
            key = ("device", obj.did)
            # 面板上按住卡片拖动 = 排序（窗口拖动只发生在标题行/空白/折叠条，
            # 与卡片拖动不冲突），把 key 挂在控件上供 eventFilter 识别
            card._reorder_key = key
            card.installEventFilter(self)
            grid.addWidget(card, idx // cols, idx % cols)
        self._grid = grid
        self._list_lay.addLayout(grid)
        self._list_lay.addStretch(1)
        self._install_hint_filters()
        self._fit_after_rebuild()
        # 只探测卡片里真正显示、且状态未知的设备；用全量设备列表会把
        # 几十台未钉到卡片的设备塞进单线程任务队列（用户实测卡顿）
        shown = {d.did for d in self._devices if d.did in self._dids}
        online = [d.did for d in self._devices
                  if d.did in shown and d.online and self._known_power.get(d.did) is None]
        if online:
            self.refresh_power(online)

    def _fit_after_rebuild(self) -> None:
        """重建后重算尺寸并记住展开态几何（拖动位置保持不变）。

        正常布局与空态都要调用：空态若跳过这一步，窗口会保留删除前的
        大尺寸，留一大片空白并把旧几何写回存储。
        """
        if self._collapsed:
            return
        pos = self.geometry().topLeft()
        width = self._board_width()
        height = self._manual_height if self._manual_height is not None else self._board_height()
        x, y = self._fit_into_screen(pos, width, height)
        self._expanded_geom = (x, y, width, height)
        # 旧布局（宽卡片 + 多列）的 minimumSizeHint 会残留并钳制 resize：
        # 从多列切到单列时窗口缩不回去，必须先把最小尺寸清掉再重设
        self.setMinimumSize(0, 0)
        self._host.setMinimumSize(0, 0)
        self._host.updateGeometry()
        self.setGeometry(x, y, width, height)
        # 布局事件（滚动条出现、标题栏最小宽）可能在 resize 之后把
        # 窗口撑回旧宽度，下一轮事件循环再校一次
        QTimer.singleShot(0, self._enforce_target_width)
        self._save_timer.start()

    def _enforce_target_width(self) -> None:
        """按目标宽度校正窗口：布局把窗口撑大时再收一次。

        滚动条出现、标题栏/卡片最小宽都可能让 resize 之后的布局事件
        把窗口顶回旧宽度；单列这种窄布局最明显，表现为「切列数后卡片
        还是旧宽度，收起展开才恢复」。宽度已经正确时不做任何事。
        """
        import shiboken6

        if (not shiboken6.isValid(self) or self._collapsed
                or not self.isVisible()):
            return
        target = self._board_width()
        if self.width() != target:
            self.resize(target, self._board_height())

    # ---------- 手动拖边改宽 ----------

    _EDGE_GRAB = 6

    def _edge_at(self, global_pos: QPoint) -> str | None:
        """返回鼠标落在边缘时的边名：left / right（改宽）、bottom（改高）。"""
        if self._locked or self._collapsed:
            return None
        rect = self.frameGeometry()
        local_x = global_pos.x() - rect.left()
        local_y = global_pos.y() - rect.top()
        w, h = self.width(), self.height()
        if 0 <= local_x <= self._EDGE_GRAB:
            return "left"
        if w - self._EDGE_GRAB <= local_x <= w:
            return "right"
        # 底部改高：左右角仍有 8px 让给改宽，避免角落抢事件
        if (h - self._EDGE_GRAB <= local_y <= h
                and self._EDGE_GRAB < local_x < w - self._EDGE_GRAB):
            return "bottom"
        return None

    def _begin_resize(self, edge: str, global_pos: QPoint) -> None:
        self._resize_edge = edge
        self._resize_origin_x = global_pos.x()
        self._resize_origin_y = global_pos.y()
        self._resize_start_width = self.width()
        self._resize_start_height = self.height()
        self._resize_start_x = self.x()
        self.setCursor(Qt.CursorShape.SizeVerCursor if edge == "bottom"
                       else Qt.CursorShape.SizeHorCursor)

    def _drag_resize(self, global_pos: QPoint) -> None:
        if self._resize_edge is None:
            return
        if self._resize_edge == "bottom":
            dy = global_pos.y() - self._resize_origin_y
            self._set_manual_height(self._resize_start_height + dy)
            return
        dx = global_pos.x() - self._resize_origin_x
        if self._resize_edge == "right":
            width = self._resize_start_width + dx
            new_x = self._resize_start_x
        else:
            width = self._resize_start_width - dx
            new_x = self._resize_start_x + (self._resize_start_width - width)
        self._set_manual_width(width, new_x)

    def _end_resize(self) -> None:
        if self._resize_edge is None:
            return
        self._resize_edge = None
        self.unsetCursor()
        if self._relayout_timer.isActive():
            self._relayout_timer.stop()
            self._relayout_grid()
        if self._manual_width is not None:
            self._store.set_width(self._manual_width)
        if self._manual_height is not None:
            self._store.set_height(self._manual_height)

    def _set_manual_height(self, height: int) -> None:
        """把窗口高度改为用户拖出的高度；低于最小行高时按内容自适应。"""
        screen = QGuiApplication.primaryScreen()
        max_h = screen.availableGeometry().height() - 40 if screen else 2000
        # 最低高度必须能完整放下一行卡片；再往下拖交给滚动条，而不是裁切卡片内容。
        min_h = min(self._natural_height(), max(80, self.card_height() + 62))
        height = int(min(max(int(height), min_h), max_h))
        self._manual_height = height
        self.setMinimumSize(0, 0)
        self._host.setMinimumSize(0, 0)
        self._host.updateGeometry()
        self.resize(self._board_width(), height)
        self._expanded_geom = (self.x(), self.y(), self._board_width(), height)

    def _set_manual_width(self, width: int, x: int | None = None) -> None:
        """把窗口宽度改为用户拖出的宽度，并按新宽度自适应列数。"""
        screen = QGuiApplication.primaryScreen()
        max_w = max(220, screen.availableGeometry().width() - 16) if screen else 4000
        width = int(min(max(int(width), 220), max_w))
        old_cols = self._grid_columns()
        self._manual_width = width
        new_cols = self._grid_columns()
        if x is None:
            x = self.x()
        # 先清最小尺寸：旧的卡片/标题 minimumSizeHint 会钳制本次 resize
        self.setMinimumSize(0, 0)
        self._host.setMinimumSize(0, 0)
        self._host.updateGeometry()
        # 宽度变化会改变行数：高度至少容纳当前全部行，避免设备信息被窗口下沿裁掉；
        # 用户之后仍可向下拖高，但不会把内容压到显示不全。
        target_h = self._manual_height if self._manual_height is not None else self._board_height()
        target_h = max(int(target_h), self._board_height())
        self.setGeometry(int(x), self.y(), width, int(target_h))
        self._expanded_geom = (self.x(), self.y(), width, int(target_h))
        if new_cols != old_cols:
            # 列数变了：只把已建好的卡片重新排到新列上，不销毁重建。
            # 拖动过程中每跨过一列就 _rebuild 会反复销毁/新建全部卡片，
            # 表现为换行卡顿和整块重影。
            self._relayout_timer.start()
        else:
            self._relayout_grid()

    def _relayout_grid(self) -> None:
        """按当前列数复用现有卡片重排，不重建控件。"""
        grid = getattr(self, "_grid", None)
        if grid is None or not getattr(self, "_cards", None):
            return
        cols = self._grid_columns()
        cards = list(self._cards.values())
        while grid.count():
            grid.takeAt(0)
        for c in range(max(cols, grid.columnCount())):
            grid.setColumnStretch(c, 0)
            grid.setColumnMinimumWidth(c, self.card_width() if c < cols else 0)
        for idx, card in enumerate(cards):
            grid.addWidget(card, idx // cols, idx % cols)
        # 卡片被挪动后旧位置的像素留在视口上，主动刷新一次消掉残影
        self.update()
        viewport = self._scroll.viewport()
        if viewport is not None:
            viewport.update()

    def _update_title(self, count: int) -> None:
        """标题 = 卡片名 + 数量，按窗口宽度省略；窄到读不出字就整块收起。

        单列窗口（168px）里工具钮已经占掉大半，标题只剩十几个像素，
        强行省略只会留下一截残影，不如让位给按钮、保持标题行干净。
        标题必须用 self._board_name（随桌面管理重命名同步），
        此前固定写 _BOARD_TITLE 常量，每次设备刷新都会把改名打回默认。
        """
        full = self._board_name
        # 各工具钮 22px + 分隔线/间距约 20 + 根面板边距，给标题留余量
        reserved = sum(b.width() for b in self._tool_buttons if not b.isHidden()) + 34
        avail = self._board_width() - reserved
        if avail < 48:
            self._title.hide()
            return
        self._title.show()
        self._title.setText(
            self._title.fontMetrics().elidedText(full, Qt.ElideRight, avail))

    def _destroy_grid(self) -> None:
        grid = getattr(self, "_grid", None)
        if grid is None:
            return
        for i in range(self._list_lay.count()):
            item = self._list_lay.itemAt(i)
            if item and item.layout() is grid:
                self._list_lay.takeAt(i)
                break
        while grid.count():
            w = grid.takeAt(0).widget()
            if w is not None:
                # 先摘出父子关系：deleteLater 要等事件循环才真正销毁，
                # 拖动改宽连续重建时旧卡片会残留一帧叠在新卡片上
                w.setParent(None)
                w.deleteLater()
        grid.deleteLater()
        self._grid = None
        self._cards = {}
        # 移除多余 stretch，避免反复重建后列表底部空出间距
        for i in range(self._list_lay.count() - 1, -1, -1):
            item = self._list_lay.itemAt(i)
            if item and item.spacerItem():
                self._list_lay.takeAt(i)
                break

    def set_columns(self, value: int) -> None:
        """设定单排最多放几张卡片（1–9），越界值落库时钳制。"""
        self._columns = min(max(int(value), 1), 9)
        # 选固定列数即退出"手动定宽"模式
        self._manual_width = None
        self._store.set_width(None)
        self._store.set_columns(self._columns)
        if self._collapsed:
            # 折叠态宽度锚定展开宽度：改列数时横条要跟着变，
            # 否则管理窗里调完列数、收起后宽度还对不上。
            # resize 前先清掉旧状态行（其 minimumWidth 会顶大 resize）
            self._clear_dots()
            self.resize(self._board_width(), _COLLAPSE_HEIGHT)
            self._sync_dots()
            return
        self._rebuild()

    def columns(self) -> int:
        return self._columns

    # ---------- 交互 ----------

    def _toggle_power(self, did: str, btn) -> None:
        """点开关：已知状态时直接写反值（1 次往返）+ 乐观翻转按钮。"""
        current = self._known_power.get(did)
        if current is None:
            # 状态未知（首次探测还没回来）：只能让服务端读一次再写。
            # 仍按用户操作优先级排队，避免排在轮询后面
            btn.set_busy(True)
            self._jobs.submit(
                lambda: self._service.toggle_power(did),
                on_success=lambda ns, d=did, b=btn: self._on_power_done(d, ns, b),
                on_error=lambda e, b=btn: self._safe_unbusy(b),
                priority=PRIORITY_CONTROL,
            )
            return
        target = not current
        # 乐观 UI：立刻翻转，用户无需等网络；失败再回滚
        self._bump_power_gen(did)
        self._known_power[did] = target
        btn.set_state(target)
        btn.set_busy(True)
        self._jobs.submit(
            lambda: (self._service.set_power_state(did, target), target)[1],
            on_success=lambda ns, d=did, b=btn: self._on_power_done(d, ns, b),
            on_error=lambda e, d=did, b=btn, c=current: self._on_power_failed(d, c, b, e),
            priority=PRIORITY_CONTROL,
        )

    def _on_power_done(self, did: str, new_state: bool, btn) -> None:
        import shiboken6

        if not shiboken6.isValid(self):
            return
        self._bump_power_gen(did)
        self._known_power[did] = new_state
        if shiboken6.isValid(btn):
            btn.set_state(new_state)
            btn.set_busy(False)
        self.power_changed.emit(did, new_state)
        if self._collapsed:
            self._sync_dots()

    def _on_power_failed(self, did: str, revert_to: bool, btn, error: Exception) -> None:
        """写入失败：把乐观翻转的按钮回滚，并提示一次原因。"""
        import shiboken6

        if not shiboken6.isValid(self):
            return
        self._bump_power_gen(did)
        self._known_power[did] = revert_to
        if shiboken6.isValid(btn):
            btn.set_state(revert_to)
            btn.set_busy(False)
        self.power_changed.emit(did, revert_to)
        from mihomehub.ui.toast import Toast

        Toast.info(self, f"操作失败：{error}", 4000)

    @staticmethod
    def _safe_unbusy(btn) -> None:
        """请求返回时按钮可能已随卡片重建被销毁，先判有效再碰。"""
        import shiboken6

        if btn is not None and shiboken6.isValid(btn):
            btn.set_busy(False)

    def _bump_power_gen(self, did: str) -> None:
        """本地操作过这台设备：让在途的旧轮询结果作废。"""
        self._power_gen[did] = self._power_gen.get(did, 0) + 1

    def apply_power_states(self, states: dict[str, bool | None]) -> None:
        """轮询读到新状态后就地更新卡片按钮，不整窗重建。"""
        import shiboken6

        if not shiboken6.isValid(self):
            return
        self._known_power.update(states)
        if self._collapsed:
            self._sync_dots()
            return
        for did, state in states.items():
            card = getattr(self, "_cards", {}).get(did)
            if card is not None and state is not None and shiboken6.isValid(card):
                card.set_power_state(state)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """标题行 / 面板空白 / 折叠横条的统一鼠标处理。

        三块区域都能拖动窗口，差别只在"没拖动的那一下"：

            标题行   → 收起为细横条
            面板空白 → 什么都不做
            折叠横条 → 展开

        拖动与点击共用左键，靠位移阈值区分：按下记原点，移动超过
        _DRAG_THRESHOLD 才算拖拽（此后松手不触发点击动作），否则松手
        按区域执行各自动作。按下时消费事件，保证后续 move/release
        还能送回这里；卡片与按钮是子控件，会自己消费点击不受影响。

        具体处理按事件类型分到 _filter_press / _filter_move /
        _filter_release：这里只做「谁发来的 + 该不该管」的分流。

        **必须容错**：installEventFilter 之后 Qt 会立刻投递事件（构造期
        就在跑），此时 _bar / _handle 可能还没建好。Python 异常若从
        Qt 虚函数里抛出，会污染后续 Qt 调用——表现为下一个
        QHBoxLayout(...) 莫名返回 NULL。
        """
        try:
            handle = getattr(self, "_handle", None)
            bar = getattr(self, "_bar", None)
            root = getattr(self, "_root", None)
            is_handle = handle is not None and obj is handle
            is_bar = bar is not None and obj is bar
            is_root = root is not None and obj is root
            if event.type() == QEvent.Type.ToolTip:
                text = obj.toolTip() if hasattr(obj, "toolTip") else ""
                if text:
                    self._show_hint(text, event.globalPos())
                    return True
                return False
            if event.type() == QEvent.Type.Leave:
                self._hide_hint()
            card_key = getattr(obj, "_reorder_key", None)
            if card_key is not None:
                return self._card_drag_event(obj, card_key, event)
            if not (is_handle or is_bar or is_root):
                return super().eventFilter(obj, event)
            if self._locked:
                # 锁定：不拖、不收起、不展开（形态由锁定时固定），
                # 但设备/场景控件是子控件，点击不受影响
                return False

            region = "bar" if is_bar else ("handle" if is_handle else "root")
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress:
                return self._filter_press(region, event)
            if etype == QEvent.Type.MouseMove:
                return self._filter_move(region, event)
            if etype == QEvent.Type.MouseButtonRelease:
                return self._filter_release(region, event)
        except Exception:
            # 事件过滤里的意外不得冒泡到 Qt（见上面的说明）
            return False
        return super().eventFilter(obj, event)

    def _filter_press(self, region: str, event) -> bool:
        """按下：根面板的左右边缘先判改宽，其余进入待定拖拽。"""
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        # 先判断是否按在左右边缘：按边 → 进入改宽，而不是移动
        if region == "root":
            gpos = event.globalPosition().toPoint()
            edge = self._edge_at(gpos)
            if edge is not None:
                self._begin_resize(edge, gpos)
                return True
        self._press_origin = (
            event.globalPosition().toPoint() - self.frameGeometry().topLeft())
        self._press_moved = False
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        return True

    def _filter_move(self, region: str, event) -> bool:
        """移动：改宽优先，其次悬停光标，最后才按位移拖窗口。"""
        # 正在拖边改宽：按位移调整宽度（左边缘同时移动窗口左边）
        if self._resize_edge is not None:
            if event.buttons() & Qt.MouseButton.LeftButton:
                self._drag_resize(event.globalPosition().toPoint())
            else:
                # 松手丢在窗口外：这里收尾，避免光标卡在拉伸态
                self._end_resize()
                self._save_geometry()
            return True
        # 未按下时悬停到边缘给出可拉伸光标，告诉用户这里能拖
        if region == "root" and self._press_origin is None and self._resize_edge is None:
            edge = self._edge_at(event.globalPosition().toPoint())
            if edge == "bottom":
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif edge is not None:
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            else:
                self.unsetCursor()
        if (self._press_origin is not None
                and event.buttons() & Qt.MouseButton.LeftButton):
            target = event.globalPosition().toPoint() - self._press_origin
            # 越过阈值才算拖拽：轻微抖动不应把"点击"变成"拖动"
            if not self._press_moved:
                if (target - self.pos()).manhattanLength() < _DRAG_THRESHOLD:
                    return True
                self._press_moved = True
            self.move(self._clamp_to_screen(target.x(), target.y()))
            self._remember_geometry()
        elif self._press_origin is not None:
            # 松手事件丢在窗口外（拖太快）时在这里收尾，避免光标卡住
            self._press_origin = None
            self.unsetCursor()
        return True

    def _filter_release(self, region: str, event) -> bool:
        """松手：拖过就只落盘位置，没拖动则按区域执行收起 / 展开。"""
        if self._resize_edge is not None:
            self._end_resize()
            self._save_geometry()
            return True
        if self._press_origin is None:
            return True
        self._press_origin = None
        self.unsetCursor()
        if self._press_moved:
            # 拖过：只落盘位置，不触发点击动作
            self._press_moved = False
            self._save_geometry()
            return True
        self._press_moved = False
        # 没拖动 → 视为单击
        if region == "bar":
            self._expand()
        elif region == "handle":
            self._collapse()
        return True

    def _clamp_to_screen(self, x: int, y: int) -> QPoint:
        """拖动时限制在工作区可见范围内，避免窗口被拖丢到屏幕外。"""
        screen = QGuiApplication.screenAt(QPoint(x + 40, y + 10)) \
            or QGuiApplication.primaryScreen()
        if screen is None:
            return QPoint(x, y)
        geo = screen.availableGeometry()
        x = min(max(x, geo.left() - self.width() + 60), geo.right() - 60)
        y = min(max(y, geo.top()), geo.bottom() - 20)
        # 贴边吸附：靠近四边/四角时自动对齐（阈值 12px），可在设置里关闭
        if self._snap_enabled:
            _SNAP = 12
            for edge in (geo.left(), geo.right() - self.width()):
                if abs(x - edge) <= _SNAP:
                    x = edge
                    break
            for edge in (geo.top(), geo.bottom() - self.height()):
                if abs(y - edge) <= _SNAP:
                    y = edge
                    break
        return QPoint(x, y)

    def _remember_geometry(self) -> None:
        """记住展开态几何。

        折叠态拖动横条时只更新位置，宽高仍用展开态的——否则展开后
        会变成细横条的尺寸；这样"折叠着挪个位置再展开"也能落到新地方。
        """
        geo = self.geometry()
        if self._collapsed:
            self._expanded_geom = (geo.x(), geo.y(),
                                   self._board_width(), self._board_height())
            return
        self._expanded_geom = (geo.x(), geo.y(), geo.width(), geo.height())

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._remember_geometry()
        self._save_timer.start()

    def paintEvent(self, event) -> None:  # noqa: N802
        """自绘圆角底板：圆角之外保持透明，圆角之内铺卡片底色。

        之前用 QSS border-radius + 窗口遮罩时会露出直角黑框（遮罩与样式
        圆角半径不一致，缝隙被合成成纯黑）。这里直接用 QPainterPath 画：
        先清成透明，再把圆角路径裁剪后铺底色，圆角外真透明 → 桌面可见。
        """
        from PySide6.QtGui import (
            QColor as _QC, QPainter as _QP, QPainterPath as _QPP)
        from PySide6.QtCore import QRectF as _QR, Qt as _Qt
        painter = _QP(self)
        painter.setRenderHint(_QP.RenderHint.Antialiasing, True)
        painter.setCompositionMode(_QP.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), _Qt.GlobalColor.transparent)
        painter.setCompositionMode(
            _QP.CompositionMode.CompositionMode_SourceOver)
        r = float(self._radius) if getattr(self, "_radius", None) else 14.0
        path = _QPP()
        path.addRoundedRect(_QR(self.rect()), r, r)
        painter.setClipPath(path)
        _bg = _QC(self._palette.window_bg)
        _bg.setAlphaF(max(0.0, min(1.0, getattr(self, "_paint_alpha", 1.0))))
        painter.fillRect(self.rect(), _bg)
        painter.end()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._collapsed:
            self._remember_geometry()
        self._position_lock_btn()

    def _fade_in(self) -> None:
        """从全透明淡入到目标不透明度，用现成的透明度动画，避免首帧黑闪。"""
        if not self.isVisible():
            return
        self._apply_opacity(animate=True)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._save_geometry()
        self._hide_drag_ghost()
        self._hide_hint()
        # 隐藏后回到桌面层：下次被后台轮询顺带 show 时不应压在别人窗口上面
        self._raise_mode = False
        super().hideEvent(event)

    def raise_board(self) -> None:
        """把卡片抬到普通窗口之上（用户主动「显示卡片」时调用）。"""
        self._raise_mode = True
        if self.isVisible():
            self.raise_()
            self._apply_z_order()

    def settle_desktop_level(self) -> None:
        """启动/后台显示后把卡片压回桌面层级。

        show() 之后 Windows 会先把窗口摆到最前，而单次 0ms 定时器可能
        早于窗口真正映射，SetWindowPos(HWND_BOTTOM) 打不中；这里补一次
        延时归位，保证开机不会让卡片压在浏览器等窗口上面。
        """
        self._raise_mode = False
        QTimer.singleShot(0, self._apply_z_order)
        QTimer.singleShot(250, self._apply_z_order)

    def _show_context_menu(self, pos: QPoint) -> None:
        """卡片右键菜单：只留最常用的四项。

        管理设备 / 外观设置 / 收起 / 刷新 / 锁定都迁到右上角按钮，
        这里保持极简：重命名、绑定房间、隐藏、删除。
        """
        if self._collapsed:
            return
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.setObjectName("appMenu")
        menu.addAction("重命名").triggered.connect(self._ctx_rename)
        menu.addAction("绑定房间").triggered.connect(
            lambda: self.import_room_requested.emit(self.board_id))
        menu.addSeparator()
        menu.addAction("隐藏").triggered.connect(self._request_hide)
        menu.addAction("删除").triggered.connect(
            lambda: self.delete_requested.emit(self.board_id))
        menu.exec(self.mapToGlobal(pos))

    def _request_hide(self) -> None:
        """右键关闭：先把「已隐藏」写进布局存储，再隐藏窗口并通知宿主。

        只发信号依赖宿主写库，历史上出现过「卡片消失但管理列表仍显示
        已显示」的反馈；这里做写穿（write-through），信号只用于刷新 UI。
        """
        try:
            from mihomehub.core import boards_store as _bs
            if self.board_id:
                _bs.set_enabled(self.board_id, False)
                _bs.invalidate()
        except Exception:
            pass
        self.hide()
        try:
            self.hide_requested.emit(self.board_id)
        except Exception:
            pass

    def _ctx_rename(self) -> None:
        from mihomehub.ui.board_list_dialog import _RenameDialog
        dlg = _RenameDialog(self, self._board_name)
        if dlg.exec() and dlg.value.strip():
            self.rename_requested.emit(dlg.value.strip())

    def retheme(self) -> None:
        """主题切换。

        自定义背景色的会话里主题切换不影响卡片底色（用户已经选了固定色），
        但仍然重算一遍配色表：以后新增强调色时不会漏刷。
        """
        self._palette = _BoardPalette(self._bg)
        self._apply_styles()


class _MetricLine(QWidget):
    """卡片卡片副标题：房间名弱化 + 读数主值着色放大。

    原来是一整行 8pt 灰字（「卧室 | 21.8°C 67%」），信息层级扁平、
    在深色玻璃背景上几乎糊成一条。这里拆成「房间（弱）· 数值（强调
    色、加粗、大一号）+ 单位（小字）」三段，宽度不够时按段省略。
    """

    _UNIT_COLORS = (
        ("°C", "#E0894C"),
        ("%", "#5AA6E0"),
        ("kWh", "#D2A24C"),
        ("W", "#D2A24C"),
        ("K", "#9B8CF0"),
    )

    def __init__(self, board: "WidgetsBoard", parent=None):
        super().__init__(parent)
        self._board = board
        self._text = ""
        self._online = True
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._recalc_height()

    def _recalc_height(self) -> None:
        """两行布局：房间行 + 胶囊行，各占满，避免文字与胶囊相互覆盖。"""
        base_pt = max(7, self._board.card_name_pt() - 2)
        fm_room = QFontMetrics(QFont("Microsoft YaHei UI", base_pt))
        fm_value = QFontMetrics(QFont("Microsoft YaHei UI", base_pt + 1,
                                      QFont.Weight.DemiBold))
        pill_h = min(18, max(14, fm_value.height() + 4))
        self.setFixedHeight(fm_room.height() + pill_h + 8)

    # ---- 数据 ----
    def set_text(self, text: str, online: bool = True) -> None:
        text = text or ""
        if text == self._text and online == self._online:
            return
        self._text = text
        self._online = online
        self.update()

    def _split_lines(self) -> tuple[str, str]:
        """拆成两行：第一行房间，第二行读数/状态。

        卡片宽度有限，「房间 | 21.8°C 67% | 在线」挤在一行必然被省略；
        拆两行后每一项都能完整显示（房间弱化、数值强调）。
        """
        parts = [p.strip() for p in (self._text or "").split(" | ") if p.strip()]
        if self._board._show_room and len(parts) > 1:
            return parts[0], " ".join(parts[1:])
        return "", " ".join(parts)

    def _parts(self) -> tuple[str, list[tuple[str, str]]]:
        """兼容旧接口：返回 (第一行, 第二行里的数值胶囊)。"""
        line1, line2 = self._split_lines()
        tokens: list[tuple[str, str]] = []
        for chunk in line2.split():
            m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*(.*)$", chunk)
            if m:
                tokens.append((m.group(1), m.group(2)))
        return line1, tokens

    def _unit_color(self, unit: str) -> str:
        for suffix, color in self._UNIT_COLORS:
            if unit.endswith(suffix):
                return color
        return self._board.palette.text_primary

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:  # noqa: N802
        p = self._board.palette
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        base_pt = max(7, self._board.card_name_pt() - 2)
        room_font = QFont("Microsoft YaHei UI", base_pt)
        value_font = QFont("Microsoft YaHei UI", base_pt + 1, QFont.Weight.DemiBold)
        unit_font = QFont("Microsoft YaHei UI", base_pt)
        fm_room = QFontMetrics(room_font)
        fm_value = QFontMetrics(value_font)
        fm_unit = QFontMetrics(unit_font)

        line1, line2 = self._split_lines()
        tokens: list[tuple[str, str]] = []
        status_text = ""
        for chunk in line2.split():
            m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*(.*)$", chunk)
            if m:
                tokens.append((m.group(1), m.group(2)))
            elif chunk in ("在线", "离线"):
                status_text = chunk

        width = self.width()
        muted = p.text_secondary if self._online else p.offline_sub
        two_lines = bool(line1)
        if two_lines:
            baseline1 = fm_room.ascent() + 2
            baseline2 = self.height() - fm_value.descent() - 2
        else:
            baseline1 = None
            baseline2 = (self.height() + fm_value.ascent() - fm_value.descent()) // 2

        # 第一行：房间名（弱化，超宽省略）
        if two_lines:
            painter.setFont(room_font)
            painter.setPen(QColor(muted))
            painter.drawText(
                QPointF(0, baseline1),
                fm_room.elidedText(line1, Qt.TextElideMode.ElideRight, max(0, width)))

        # 第二行：读数胶囊依次排布，宽度不足整枚省略（不会切半个数字）
        _PAD, _GAP, _DOT = 6, 4, 3
        pill_h = min(18, max(14, fm_value.height() + 4))
        x = 0
        for value, unit in tokens:
            vw = fm_value.horizontalAdvance(value)
            uw = fm_unit.horizontalAdvance(unit) if unit else 0
            pill_w = _PAD * 2 + _DOT + 4 + vw + uw
            if x:
                if x + _GAP + pill_w > width:
                    break
                x += _GAP
            if x + pill_w > width:
                break
            color = self._unit_color(unit) if self._online else muted
            bg = QColor(color)
            bg.setAlpha(26 if self._online else 14)
            border = QColor(color)
            border.setAlpha(72 if self._online else 34)
            painter.setPen(QPen(border, 1))
            painter.setBrush(bg)
            top = baseline2 - fm_value.ascent() - 3
            painter.drawRoundedRect(QRectF(x, top, pill_w, pill_h), pill_h / 2, pill_h / 2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(x + _PAD, top + (pill_h - _DOT) / 2, _DOT, _DOT))
            painter.setFont(value_font)
            painter.setPen(QColor(color))
            painter.drawText(QPointF(x + _PAD + _DOT + 4, baseline2), value)
            if unit:
                painter.setFont(unit_font)
                painter.setPen(QColor(muted))
                painter.drawText(QPointF(x + _PAD + _DOT + 4 + vw, baseline2 + 1), unit)
            x += pill_w

        # 状态文字已移到卡片右上角状态点，这里只处理无读数的第二行文案
        if not tokens and not status_text and line2:
            painter.setFont(room_font)
            painter.setPen(QColor(muted))
            painter.drawText(
                QPointF(0, baseline2),
                fm_room.elidedText(line2, Qt.TextElideMode.ElideRight, max(0, width)))
        painter.end()


class _DeviceGlyph(QWidget):
    """卡片卡片左侧图标，和主界面 DeviceCard 使用同一套图标语言。

    主界面用浅蓝方章 + mdi 线性图标；卡片不再自造品类色图标，
    避免同一条设备在主界面和桌面上看起来是两套产品。
    """

    _MODEL_ICONS = {
        "wifispeaker": "mdi.speaker",
        "light": "mdi.lightbulb-outline",
        "plug": "mdi.power-socket-eu",
        "sensor": "mdi.thermometer",
        "humidifier": "mdi.water-outline",
        "airpurifier": "mdi.air-filter",
        "curtain": "mdi.blinds",
        "camera": "mdi.cctv",
    }
    _PIX_CACHE: dict[tuple[str, str, int, float], QPixmap] = {}
    _FIXED_PX = 30

    def __init__(self, board: "WidgetsBoard", device: DeviceInfo, parent=None,
                 px: int | None = None):
        super().__init__(parent)
        self._board = board
        self._device = device
        self._px = self._FIXED_PX if px is None else max(16, min(int(px), 80))
        self.setFixedSize(self._px, self._px)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._icon_name = next(
            (v for k, v in self._MODEL_ICONS.items() if k in (device.model or "")),
            "mdi.devices",
        )
        self._image = QPixmap()
        self.set_icon_path(icon_store.icon_path(device.model))

    def set_icon_path(self, path) -> None:
        """产品图就绪后替换矢量图标；黑底坏图保持矢量图标（同主界面）。"""
        try:
            if path is None or not path.is_file():
                return
            pix = QPixmap(str(path))
            if pix.isNull():
                return
            image = pix.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            dark = opaque = 0
            for yy in range(0, max(1, image.height()), max(1, image.height() // 8)):
                for xx in range(0, max(1, image.width()), max(1, image.width() // 8)):
                    color = image.pixelColor(xx, yy)
                    if color.alpha() > 128:
                        opaque += 1
                        if color.red() < 28 and color.green() < 28 and color.blue() < 28:
                            dark += 1
            if opaque and dark / opaque > 0.7:
                return
            self._image = pix
            self.update()
        except Exception:
            return

    def set_icon_px(self, px: int) -> None:
        """外观设置里拖动图标尺寸滑条时实时调整本卡图标。"""
        px = max(16, min(int(px), 80))
        if px == self._px:
            return
        self._px = px
        self.setFixedSize(px, px)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # 与 DeviceCard 的 icon_label 完全一致：浅蓝底、10px 圆角、无边框
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(64, 120, 255, 15))
        side = float(self._px)
        painter.drawRoundedRect(QRectF(0.0, 0.0, side, side),
                                min(10.0, side * 0.33), min(10.0, side * 0.33))
        if not self._image.isNull():
            scaled = self._image.scaled(
                self._px, self._px, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((self._px - scaled.width()) // 2,
                               (self._px - scaled.height()) // 2, scaled)
            painter.end()
            return
        tint = SiColors.THEME_DIM if self._device.online else self._board.palette.offline_sub
        icon_px = max(16, int(round(self._px * 0.72)))
        key = (self._icon_name, str(tint), icon_px, round(self.devicePixelRatioF(), 2))
        pixmap = self._PIX_CACHE.get(key)
        if pixmap is None:
            pixmap = qta.icon(self._icon_name, color=tint).pixmap(icon_px, icon_px)
            if len(self._PIX_CACHE) > 128:
                self._PIX_CACHE.clear()
            self._PIX_CACHE[key] = pixmap
        painter.drawPixmap((self._px - pixmap.width()) // 2,
                           (self._px - pixmap.height()) // 2, pixmap)
        painter.end()


class _BoardCard(QFrame):
    """卡片里的单台设备卡：名称 + 副标题 + 圆形电源钮。

    与托盘快捷行同款结构与配色，按钮复用 PowerButton，保证两处观感一致。
    """

    def __init__(self, board: WidgetsBoard, dev: DeviceInfo, power: bool | None,
                 parent=None):
        super().__init__(parent)
        self._did = dev.did
        self._device = dev
        self._board = board
        self._online = dev.online
        self.setObjectName("boardCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(board.card_height())
        self.setFixedWidth(board.card_width())
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drop_target = False

        lay = QHBoxLayout(self)
        _pad = board.card_pad_v()
        lay.setContentsMargins(6, _pad, 6, _pad)
        lay.setSpacing(7)

        self._glyph = _DeviceGlyph(board, dev, px=board.icon_size_for(dev.did))
        lay.addWidget(self._glyph, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self._name = QLabel()
        self._name.setFont(QFont("Microsoft YaHei UI", board.card_name_pt(),
                                 QFont.Weight.DemiBold))
        # 名称由 _update_elided_name 折成两行（自带换行），这里关闭自动换行
        self._name.setWordWrap(False)
        self._name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        _room = f" · {dev.room_name}" if dev.room_name and dev.room_name not in (dev.name or "") else ""
        _tip = f"{dev.name}{_room} · {'在线' if dev.online else '离线'}"
        self._name.setToolTip(_tip)
        self.setToolTip(_tip)
        self._sub = _MetricLine(board)
        self._sub.set_text(self._sub_text(dev, board._metrics.get(dev.did)), dev.online)
        text_col.addWidget(self._name)
        text_col.addWidget(self._sub)
        lay.addLayout(text_col, stretch=1)

        self._update_elided_name()
        self.retheme()
        self._layout = lay
        self._power_btn = self._make_power_btn(power)
        # 构造时布局还没分配宽度（QLabel 默认 100px），等首轮布局完成
        # 再按真实宽度折一次，否则长名字会一直按错误宽度排版。
        QTimer.singleShot(0, self, self._update_elided_name)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """宽度可压缩到 0：卡片宽度由窗口列宽决定，不该反过来钳制窗口。

        名称/副标题标签虽然是 Ignored 策略，但 QLabel 的 minimumSizeHint
        仍是文字宽度，长副标题（如「卧室 | 21.8°C 67%」）会把卡片最小宽
        撑大，单列时窗口就缩不回目标宽度。
        """
        return QSize(0, self._board.card_height())

    def _make_power_btn(self, power: bool | None):
        """电源钮在探测确认设备有可写开关属性后才创建并插入布局。

        与主窗口 DeviceCard / 托盘快捷行同一时序：列表接口不带开关
        信息，先探测后出现，避免无开关设备留一个永远点不动的按钮。
        """
        if power is None:
            return None
        btn = PowerButton(28, icon_size=22)
        btn.set_state(power)
        btn.set_online(self._online)
        btn.clicked.connect(
            lambda _checked=False, d=self._did, b=btn: self._board._toggle_power(d, b))
        self._layout.addWidget(btn)
        return btn

    def _update_elided_name(self) -> None:
        """名称单行省略：卡片高度固定，避免两行把副标题挤出可视区。"""
        text = self._device.name or ""
        fm = self._name.fontMetrics()
        # 右侧留 14px 给右上角在线状态点（cx=width-14, r≈5），否则长名
        # 的最后一个字会压在状态点上（「米家智能温湿度计3」实拍可见）。
        avail = max(self._name.width() - 14, 40)
        self._name.setText(
            fm.elidedText(text, Qt.TextElideMode.ElideRight, avail) if text else "")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_elided_name()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self, self._update_elided_name)

    def _sub_text(self, dev: DeviceInfo, metrics: str | None) -> str:
        """副标题按「房间 / 外显 / 在线状态」开关拼装，空格与分隔符随组合变化。"""
        parts: list[str] = []
        if self._board._show_room and dev.room_name:
            parts.append(dev.room_name)
        if dev.online and self._board._show_metric and metrics:
            parts.append(metrics)
        # 在线/离线状态改由卡片右上角状态点表达，正文不再重复文字
        return " | ".join(parts)

    def set_subtitle(self, text: str) -> None:
        self._sub.set_text(text, self._online)
        full = f"{self._device.name} · {self._device.room_name}"
        if text:
            full += f"\n{text}"
        self.setToolTip(full)

    def set_power_state(self, state: bool | None) -> None:
        if self._power_btn is None:
            if state is None:
                return
            self._power_btn = self._make_power_btn(state)
            return
        self._power_btn.set_state(state)

    def set_icon_size(self, px: int) -> None:
        self._glyph.set_icon_px(px)
        # 图标变宽/变窄会改变名称可用宽度，但卡片本身尺寸不变，
        # 不会触发 resizeEvent，这里主动重排一次名称。
        QTimer.singleShot(0, self, self._update_elided_name)

    def set_drop_target(self, active: bool) -> None:
        if self._drop_target != active:
            self._drop_target = active
            self.update()

    def retheme(self) -> None:
        # 配色由卡片统一给出：跟随主题或用户挑的固定背景色
        p = self._board.palette
        r = self._board.card_radius()
        self.setStyleSheet(
            f"QFrame#boardCard {{ background: {p.card};"
            f" border: 1px solid {p.line}; border-radius: {r}px; }}"
            f"QFrame#boardCard:hover {{ background: {p.card_hover};"
            f" border-color: {p.card_border_hover}; }}")
        color = p.text_primary if self._online else p.offline_text
        self._name.setStyleSheet(f"color: {color}; background: transparent;")
        self._sub.update()
        # 构造期在电源钮创建之前也会调 retheme，故用 getattr 兜底
        power_btn = getattr(self, "_power_btn", None)
        if power_btn is not None:
            power_btn._apply()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # 右上角状态点：在线绿点，离线灰点（替代正文里的「在线」字样）
        dot_r = 3.0
        cx = self.width() - 14.0
        cy = 14.0
        halo = QColor(SiColors.ONLINE if self._online else self._board.palette.offline_sub)
        halo.setAlpha(60)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QRectF(cx - dot_r - 1.8, cy - dot_r - 1.8,
                                   (dot_r + 1.8) * 2, (dot_r + 1.8) * 2))
        painter.setBrush(QColor(SiColors.ONLINE if self._online
                                else self._board.palette.offline_sub))
        painter.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))
        if not self._drop_target:
            painter.end()
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tint = QColor(SiColors.THEME)
        tint.setAlpha(28)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1),
                            self._board.card_radius(), self._board.card_radius())
        painter.fillPath(path, tint)
        pen = QPen(QColor(SiColors.THEME), 2)
        painter.setPen(pen)
        painter.drawPath(path)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        # 电源钮自己消费点击，走到这里的是卡片空白区 → 打开完整详情
        if event.button() == Qt.MouseButton.LeftButton:
            self._board.open_device_requested.emit(self._did)
        super().mouseReleaseEvent(event)


def _clamp_opacity(value: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.92
    return round(min(max(v, 0.30), 1.00), 2)
