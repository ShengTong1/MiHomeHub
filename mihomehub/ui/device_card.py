# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""米家风格的设备卡片。
卡片按设备角色提供常用操作：圆形电源钮直接开关，面板本体只展示；
调光调色灯点击打开小控制窗，其他设备使用各自的详情路径。
设备是否支持开关在列表接口里拿不到：电源钮初始隐藏，后台批量探测
确认有可写开关属性后才显示并回填真实状态。
"""

from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from mihomehub.siui.components.container import SiRowCard

from mihomehub.core.models import DeviceInfo
from mihomehub.core.device_controls import device_title, device_subtitle, supports_card_power, is_camera, tray_eligible, card_opens_control
from mihomehub.core import board_store
from mihomehub.ui.camera_play_button import CameraPlayButton
from mihomehub.ui.power_button import PowerButton
from mihomehub.ui.si_theme import SiColors
from mihomehub.ui import floating_tip
import qtawesome as qta

_POWER_BTN_SIZE = 36
# 图标底盘尺寸：恢复旧版视觉占比（此前缩到 34 显得偏小）。
_ICON_SIZE = 34
# 主页内容使用更舒展的尺寸，不影响全局 DPI 或托盘卡片。
# 网格以此最小宽度计算列数，再均分可用宽度，避免右侧留下整块空白。
_CARD_FIXED_WIDTH = 250
_CARD_FIXED_HEIGHT = 96
_CARD_MIN_WIDTH = 236  # 兼容旧引用；网格列数现按密度档位固定卡宽计算
_CARD_DENSITY_SIZES = {
    "compact": (220, 84),
    "standard": (250, 96),
    "spacious": (280, 112),
}

# 主体铺满整个控件：留白会把白底卡片画小，观感上“卡片变小、间距变大”。
# 投影用 QGraphicsDropShadowEffect 按圆角轮廓向外扩散：卡片本体仍铺满整块，
# 圆角外保持真透明 -> 阴影是圆角矩形，不会在四角露出直角灰边。
_SHADOW_L, _SHADOW_T, _SHADOW_R, _SHADOW_B = 0, 0, 0, 0
_SHADOW_MAX = 1

# 离线卡片的灰置配色：背景更暗、文字更灰，hover 不提亮

class DeviceCard(SiRowCard):
    power_clicked = Signal(str)  # did
    open_requested = Signal(str)  # did
    tray_menu_requested = Signal(str, QPoint)

    def __init__(self, device: DeviceInfo, parent=None):
        super().__init__(parent, self.LeftToRight)
        self.device = device
        # 圆角外保持透明，让 QGraphicsDropShadowEffect 按圆角轮廓投影
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        # 基类不是 QFrame；这里只需禁止 Qt 用调色板自动填充矩形背景
        # （那会让投影退化成直角方块，圆角外露出淡淡直角）。
        self.setAutoFillBackground(False)
        self._busy = False
        self._hovered = False
        self._online = device.online
        self._metrics_text = None
        self._panel_states = {}

        self.style_data.background_color = QColor(
            SiColors.OFFLINE_CARD if not self._online else SiColors.CARD)
        self.style_data.border_radius = 14.0
        # 高度固定；宽度只给最小基准，由主窗口网格的列拉伸精确均分，
        # 保证右列永远落在内容区内（不再按视口反算固定宽度而被裁）。
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        from mihomehub.core.settings_store import get_device_card_density
        self.setFixedSize(*_CARD_DENSITY_SIZES[get_device_card_density()])
        self.setCursor(Qt.PointingHandCursor if card_opens_control(device) else Qt.ArrowCursor)
        self.muteStretchWidget()

        self._power_btn = PowerButton(_POWER_BTN_SIZE, icon_size=22)
        self._power_btn.clicked.connect(lambda: self.power_clicked.emit(device.did))
        # 列表接口不带开关信息，先隐藏电源钮；后台探测确认设备
        # 有可写开关属性后再显示并回填真实状态
        self._power_btn.hide()
        self._power_btn.set_online(self._online)

        self._display_name = device_title(device)
        self._name_label = QLabel(self._display_name)
        self._name_label.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Medium))
        self._name_label.setAccessibleName(device.name)
        self._name_label.setMinimumWidth(0)
        self._name_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        # 名称由 _update_elided_name 手工折成最多两行并省略：交给
        # QLabel wordWrap 会顶到第三行，把副标题挤出卡片。
        self._name_label.setWordWrap(False)
        # 柔和投影：模糊半径刻意小于四边留白（见 paintEvent），阴影完全
        # 落在控件内部，不会被父控件裁成直角边。
        if _SHADOW_MAX > 0:
            from PySide6.QtWidgets import QGraphicsDropShadowEffect as _Shadow
            from PySide6.QtGui import QColor as _QColor
            _shadow = _Shadow(self)
            _shadow.setBlurRadius(18)
            _shadow.setOffset(0, 4)
            _shadow.setColor(_QColor(15, 23, 42, 42))
            self.setGraphicsEffect(_shadow)
        self._sub_label = QLabel(self._sub_text())
        self._sub_label.setFont(QFont("Microsoft YaHei UI", 8))
        # 副标题只占一行，超出宽度用省略号，避免换行后顶出固定高度卡片
        self._sub_label.setWordWrap(False)
        self._sub_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._sub_lines = 1
        self._sub_full_text = self._sub_text()
        self._apply_label_colors()
        # 离线卡片电源钮不可操作
        if not self._online:
            self._power_btn.setEnabled(False)

        # 设备图标：后台拉取就绪后由 set_icon 填入，未就绪前保持隐藏
        self._icon_label = QLabel()
        self._icon_label.setFixedSize(_ICON_SIZE, _ICON_SIZE)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 柔和底色托住图标：产品图带透明边时不至于悬空，纯线条图标也更立体
        self._icon_label.setStyleSheet(
            "background: rgba(64, 120, 255, 0.06); border-radius: 13px; border: none;")
        model_icons = {
            "wifispeaker": "mdi.speaker",
            "light": "mdi.lightbulb-outline",
            "plug": "mdi.power-socket-eu",
            "sensor": "mdi.thermometer",
            "humidifier": "mdi.water-outline",
            "airpurifier": "mdi.air-filter",
            "curtain": "mdi.blinds",
            "camera": "mdi.cctv",
        }
        icon = next((value for key, value in model_icons.items() if key in device.model),
                    "mdi.devices")
        self._fallback_icon = icon
        self._apply_fallback_icon()

        # 左侧文字列整体垂直居中，与右侧电源钮同一水平轴
        text_col = QWidget()
        text_col.setAttribute(Qt.WA_TranslucentBackground)
        text_lay = QVBoxLayout(text_col)
        text_lay.setContentsMargins(0, 0, 0, 0)
        text_lay.setSpacing(5)
        text_lay.addStretch(1)
        text_lay.addWidget(self._name_label)
        text_lay.addWidget(self._sub_label)
        text_lay.addStretch(1)

        lay = self.layout()
        lay.setContentsMargins(12, 8, 12, 8)
        lay.addWidget(self._icon_label, alignment=Qt.AlignVCenter)
        lay.addSpacing(7)
        lay.addWidget(text_col, stretch=1)
        lay.addWidget(self._power_btn, alignment=Qt.AlignVCenter)
        # 图标/名称/副标题只负责显示，鼠标事件一律穿透给卡片本身：
        # 否则点在文字上时 QLabel 会吃掉 click，卡片收不到 release，
        # 表现为「点卡片中间没反应、只有点边缘才打开」。
        for _w in (self._icon_label, self._name_label, self._sub_label, text_col):
            _w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # SiDenseContainer 的 stretch_widget 会占满卡片剩余宽度；它是独立的
        # 子 QWidget，默认会先接到鼠标事件。让它对鼠标透明，空白区点击才会
        # 落到 DeviceCard 本身，避免“点卡片中间没反应、只点边缘才打开”。
        self.stretchWidget().setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # 构造时就写入 tooltip：以前只有 set_metrics/set_online 才写，
        # 没外显读数的设备（灯、电视等）悬停始终没有提示。
        self._set_sub_text(self._sub_text())
        self.setToolTip("")
        floating_tip.install_deep(self, lambda: getattr(self, "_tip_text", ""))
        QTimer.singleShot(0, self, self._update_elided_name)
        self._play_btn = None
        if is_camera(device):
            self._play_btn = CameraPlayButton(_POWER_BTN_SIZE, online=self._online)
            self._play_btn.clicked.connect(lambda: self.open_requested.emit(device.did))
            lay.addWidget(self._play_btn, alignment=Qt.AlignVCenter)
            from mihomehub.ui.tray.camera_corner_tag import CameraCornerTag
            self._camera_tag = CameraCornerTag(self, corner_radius=14, width=46, height=14, font_size=6)
            self._camera_tag.raise_()

    def paintEvent(self, event) -> None:  # noqa: N802
        """A fine outline keeps the cards legible on the quiet page background."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # 先把整块清成真透明，圆角以外不留任何不透明像素：
        # 否则 QGraphicsDropShadowEffect 会按整个矩形生成阴影，
        # 圆角外就露出一圈直角灰边（用户反复提到的“直角影”）。
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        body = QRectF(self.rect()).adjusted(_SHADOW_L, _SHADOW_T, -_SHADOW_R, -_SHADOW_B)
        painter.setBrush(self.style_data.background_color)
        border = (SiColors.CARD_BORDER_HOVER
                  if self._online and self._is_hover_active() and card_opens_control(self.device)
                  else SiColors.LINE)
        painter.setPen(QPen(QColor(border), 1))
        painter.drawRoundedRect(body.adjusted(.5, .5, -.5, -.5), 14, 14)
        # 左上角状态点：在线绿色，离线灰色（半透明底衬提升浅色卡片上的可读性）
        dot_r = 2.6
        cx, cy = body.right() - 10.0, body.top() + 10.0
        painter.setPen(Qt.PenStyle.NoPen)
        halo = QColor(SiColors.ONLINE if self._online else SiColors.OFFLINE_TEXT)
        halo.setAlpha(60)
        painter.setBrush(halo)
        painter.drawEllipse(QRectF(cx - dot_r - 1.6, cy - dot_r - 1.6,
                                   (dot_r + 1.6) * 2, (dot_r + 1.6) * 2))
        painter.setBrush(QColor(SiColors.ONLINE if self._online else SiColors.OFFLINE_TEXT))
        painter.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))
        painter.end()

    # ---------- 状态渲染 ----------

    def set_icon(self, path: Path | None) -> None:
        """填入设备图标；路径无效、图片损坏或整块纯黑时保持矢量图标。"""
        if path is None or not path.is_file():
            return
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return
        # 米家部分产品图是黑底不透明 PNG（灯类尤其明显），直接贴在浅色
        # 卡片上就是一块黑方块。抽样统计暗像素占比，超过 70% 视为坏图，
        # 保留构造时生成的矢量品类图标。
        image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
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
        self._fallback_icon = None
        self._icon_label.setPixmap(pixmap.scaled(
            _ICON_SIZE, _ICON_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        self._icon_label.show()

    def set_power_state(self, state: bool | None) -> None:
        if state is None or not self._online or not supports_card_power(self.device):
            self._power_btn.set_state(None)
            self._power_btn.hide()
            return
        # 能设置状态即证明设备具备开关能力，电源钮随之可见
        self._power_btn.set_state(state)
        self._power_btn.show()

    def _apply_label_colors(self) -> None:
        name = SiColors.INFO_TEXT if self._online else SiColors.OFFLINE_TEXT
        sub = SiColors.TEXT_SECONDARY if self._online else SiColors.OFFLINE_SUB
        for label, color, font in (
            (self._name_label, name, "10.2pt; font-weight: 500"),
            (self._sub_label, sub, "9pt"),
        ):
            style = f"color: {color}; background: transparent; font-size: {font};"
            if label.styleSheet() != style:
                label.setStyleSheet(style)

    def _apply_fallback_icon(self) -> None:
        if self._fallback_icon:
            self._icon_label.setPixmap(
                qta.icon(self._fallback_icon, color=SiColors.THEME_DIM).pixmap(24, 24))

    def retheme(self) -> None:
        """保留产品图、读数、开关和忙碌状态，只更新配色。"""
        self._apply_card_color()
        self._apply_label_colors()
        self._apply_fallback_icon()
        self._power_btn._apply()

    def set_online(self, online: bool | None) -> None:
        """在线状态变化时就地重绘，不重建卡片。
        设备断线重连后云端 isOnline 会变，但卡片是建列表时一次性构造的；
        之前没有这个入口，重连后卡片会一直停在灰置「离线」上，只能重启
        程序才恢复。这里把颜色、副标题、电源钮和光标一起刷新。
        """
        if online == self._online:
            return
        self._online = online
        self.device.online = online
        self._apply_card_color()
        self._apply_label_colors()
        self._power_btn.set_online(online)
        self._power_btn.setEnabled(bool(online))
        if self._play_btn is not None:
            self._play_btn.setEnabled(bool(online))
        if not online:
            self._power_btn.hide()
            self._metrics_text = None
        self._set_sub_text(self._sub_text(self._metrics_text))
        self.setCursor(Qt.PointingHandCursor if online and card_opens_control(self.device)
                       else Qt.ArrowCursor)
        self.update()

    def _sub_text(self, metrics: str | None = None) -> str:
        """副标题文案：离线优先显示离线标记，有读数时附带。"""
        return device_subtitle(
            self.device, metrics, self._panel_states,
            show_room=board_store.get_show_room(),
            show_metric=board_store.get_show_metric(),
            show_status=False)  # 在线状态改由左上角圆点表达，正文不再出现「在线」

    def refresh_subtitle(self) -> None:
        """显示项设置变化后重算副标题（不重建卡片）。"""
        self._set_sub_text(self._sub_text(self._metrics_text))

    def set_metrics(self, text: str | None) -> None:
        """副标题附带实时读数（温湿度等），离线卡片不叠加读数。"""
        # 离线设备不展示温湿度，读数可能是旧缓存
        if not self._online:
            return
        self._metrics_text = text
        self._set_sub_text(self._sub_text(text))

    def set_panel_states(self, states):
        if self.device.switch_channels:
            self._panel_states = dict(states)
            self._set_sub_text(self._sub_text(self._metrics_text))

    def _set_sub_text(self, raw: str) -> None:
        """副标题单行显示：完整文案记下来，按当前宽度省略，全文进 tooltip。"""
        self._sub_full_text = raw or ""
        try:
            _nm = self.device.name or ""
            _rm = self.device.room_name or ""
            _head = f"{_nm}（{_rm}）" if _rm and _rm not in _nm else _nm
            lines = [_head]
            if self._sub_full_text:
                lines.extend(p.strip() for p in self._sub_full_text.split("·") if p.strip())
            tip = "\n".join(lines)
        except Exception:
            tip = self._sub_full_text
        self._tip_text = tip
        self._sub_label.setToolTip("")
        self.setToolTip("")
        self._update_elided_sub()

    def _update_elided_sub(self) -> None:
        """副标题最多两行：按「·」分段均分，第二行末尾省略，其余全文进 tooltip。"""
        raw = getattr(self, "_sub_full_text", "") or ""
        if not raw:
            self._sub_label.setText("")
            return
        fm = self._sub_label.fontMetrics()
        avail = max(self._sub_label.width(), 40)
        if fm.horizontalAdvance(raw) <= avail:
            self._sub_label.setText(raw)
            return
        parts = [p.strip() for p in raw.split("·") if p.strip()]
        if len(parts) <= 1:
            self._sub_lines = 1
            self._sub_label.setFixedHeight(fm.height())
            self._sub_label.setText(
                fm.elidedText(raw, Qt.TextElideMode.ElideRight, avail))
            return
        # 房间 / 读数各占一行，固定行高，杜绝两行挤在一行高度里相互覆盖
        mid = (len(parts) + 1) // 2
        line1 = " · ".join(parts[:mid])
        line2 = " · ".join(parts[mid:])
        self._sub_lines = 2
        self._sub_label.setFixedHeight(fm.height() * 2 + 2)
        self._sub_label.setText(
            fm.elidedText(line1, Qt.TextElideMode.ElideRight, avail) + "\n"
            + fm.elidedText(line2, Qt.TextElideMode.ElideRight, avail))

    def _update_elided_name(self) -> None:
        """名称最多两行；副标题已占两行时名称压到一行，全文见悬停提示。"""
        text = self._display_name or ""
        fm = self._name_label.fontMetrics()
        avail = max(self._name_label.width(), 60)
        line_h = fm.height()
        max_lines = 1 if getattr(self, "_sub_lines", 1) >= 2 else 2
        if not text:
            self._name_label.setText("")
            self._name_label.setFixedHeight(line_h)
            return
        if fm.horizontalAdvance(text) <= avail or max_lines <= 1:
            self._name_label.setText(
                fm.elidedText(text, Qt.TextElideMode.ElideRight, avail))
            self._name_label.setFixedHeight(line_h)
            return
        # 先按空格切词，贪心装第一行
        words = text.split(" ")
        line1 = words[0]
        idx = 1
        while idx < len(words) and fm.horizontalAdvance(line1 + " " + words[idx]) <= avail:
            line1 += " " + words[idx]
            idx += 1
        rest = " ".join(words[idx:])
        if not rest:
            # 单词过长：按字符二分
            cut = max(1, len(text) // 2)
            while cut < len(text) and fm.horizontalAdvance(text[:cut]) <= avail:
                cut += 1
            line1, rest = text[:max(1, cut - 1)], text[max(1, cut - 1):]
        line2 = fm.elidedText(rest, Qt.TextElideMode.ElideRight, avail)
        self._name_label.setText(line1 + "\n" + line2)
        self._name_label.setFixedHeight(line_h * 2)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.update()
        QTimer.singleShot(0, self, self._update_elided_sub)
        QTimer.singleShot(0, self, self._update_elided_name)

    def set_display_name(self, name: str) -> None:
        """仅更新卡片上的设备名称，不重建卡片。"""
        self.device.name = name
        self._display_name = name
        self._update_elided_name()
        self._name_label.setAccessibleName(name)
        self._name_label.setToolTip("")

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._power_btn.set_busy(busy)

    # ---------- hover 观感 ----------

    def enterEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        self._set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        self._set_hovered(False)
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        # 个别情况下（浮层提示窗出现/子控件重建/DPI 变化）卡片收不到 Enter，
        # 表现为鼠标压在卡片上却既没有绿色描边也没有属性提示。移动事件一定
        # 会送到卡片，这里补一次状态，保证悬停必定呈现。
        if not self._hovered:
            self._set_hovered(True)
        super().mouseMoveEvent(event)

    def _set_hovered(self, hovered: bool) -> None:
        if self._hovered == hovered:
            return
        self._hovered = hovered
        self._apply_card_color()

    def _is_hover_active(self) -> bool:
        """悬停判定：事件状态为主，underMouse() 兜底。"""
        return bool(self._hovered or self.underMouse())

    def _apply_card_color(self) -> None:
        if not self._online:
            # 离线卡片整体灰置，hover 不提亮（无交互暗示）
            self.style_data.background_color = QColor(SiColors.OFFLINE_CARD)
        else:
            self.style_data.background_color = QColor(
                SiColors.CARD_HOVER if self._is_hover_active() else SiColors.CARD
            )
        self.update()

    # ---------- 交互 ----------

    def contextMenuEvent(self, event):
        if tray_eligible(self.device):
            self.tray_menu_requested.emit(self.device.did, event.globalPos())
            event.accept()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt 命名约定)
        # 电源钮自己消费点击事件，能走到这里的都是卡片空白区。
        # 与 MiHome-Windows 一致：点击卡片空白区打开详情/控制页；仅路由器设备
        # 面板卡（switch_channels）不弹通用编辑器，其余设备（含只读传感器
        # 路由器）都打开详情抽屉查看读数与可用操作。
        if event.button() == Qt.LeftButton and card_opens_control(self.device):
            self.open_requested.emit(self.device.did)
        super().mouseReleaseEvent(event)
