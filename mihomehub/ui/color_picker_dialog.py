# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""精简版取色对话框（全中文）。

供「设置 → 主题」页的主题色 / 外观底色两处复用。相比 Qt 原生
QColorDialog 保留了完整能力（饱和度-明度方块、色相条、RGB 数值、
HEX 输入、预设色板），但界面文案全部中文、去掉用不到的通道开关
与「添加到自定义颜色」等多余按钮，尺寸也更紧凑。
"""

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QLinearGradient,
                           QPainter, QPen, QPixmap)
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSizePolicy,
                               QSpinBox, QVBoxLayout, QWidget)

from mihomehub.ui.si_theme import SiColors

# 预设色板：(HEX, 中文名)
_PRESETS = [
    ("#E53935", "朱红"), ("#FB8C00", "橙色"), ("#FDD835", "明黄"),
    ("#43A047", "草绿"), ("#00ACC1", "青蓝"), ("#1E88E5", "天蓝"),
    ("#3949AB", "靛蓝"), ("#8E24AA", "紫罗兰"), ("#D81B60", "玫红"),
    ("#6D4C41", "棕褐"), ("#546E7A", "灰蓝"), ("#212121", "墨黑"),
    ("#F5F2EC", "米白"), ("#DDE9E3", "青瓷"), ("#F1E7D8", "暖沙"),
    ("#20242A", "深灰"),
]


class _SVSquare(QWidget):
    """饱和度（横轴）- 明度（纵轴）取色方块。"""

    changed = Signal(int, int)  # s, v（0-255）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hue = 210
        self._s = 200
        self._v = 230
        self.setMinimumSize(220, 150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setCursor(Qt.CrossCursor)
        self._cache = None
        self._cache_key = None

    def set_hue(self, hue: int) -> None:
        self._hue = max(0, min(359, int(hue)))
        self._cache_key = None
        self.update()

    def set_sv(self, s: int, v: int) -> None:
        self._s, self._v = max(0, min(255, s)), max(0, min(255, v))
        self.update()

    def sv(self):
        return self._s, self._v

    def _gradient_pixmap(self) -> QPixmap:
        key = (self._hue, self.width(), self.height())
        if self._cache is not None and self._cache_key == key:
            return self._cache
        pm = QPixmap(max(1, self.width()), max(1, self.height()))
        p = QPainter(pm)
        # 横向：白 → 纯色相；纵向：透明 → 黑（明度）
        base = QColor.fromHsv(self._hue, 255, 255)
        horiz = QLinearGradient(0, 0, pm.width(), 0)
        horiz.setColorAt(0.0, QColor(255, 255, 255))
        horiz.setColorAt(1.0, base)
        p.fillRect(pm.rect(), horiz)
        vert = QLinearGradient(0, 0, 0, pm.height())
        vert.setColorAt(0.0, QColor(0, 0, 0, 0))
        vert.setColorAt(1.0, QColor(0, 0, 0, 255))
        p.fillRect(pm.rect(), vert)
        p.end()
        self._cache, self._cache_key = pm, key
        return pm

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, self._gradient_pixmap())
        # 交叉准星
        x = int(self._s / 255 * (self.width() - 1))
        y = int((1 - self._v / 255) * (self.height() - 1))
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawEllipse(QPoint(x, y), 6, 6)
        p.setPen(QPen(QColor(20, 24, 30, 180), 1))
        p.drawEllipse(QPoint(x, y), 7, 7)
        p.end()

    def _handle(self, pos) -> None:
        s = int(max(0, min(1, pos.x() / max(1, self.width() - 1))) * 255)
        v = int((1 - max(0, min(1, pos.y() / max(1, self.height() - 1)))) * 255)
        self._s, self._v = s, v
        self.update()
        self.changed.emit(s, v)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._handle(event.position().toPoint())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._handle(event.position().toPoint())


class _HueBar(QWidget):
    """竖向色相条。"""

    changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hue = 210
        self.setFixedWidth(18)
        self.setMinimumHeight(150)
        self.setCursor(Qt.SizeVerCursor)

    def set_hue(self, hue: int) -> None:
        self._hue = max(0, min(359, int(hue)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        grad = QLinearGradient(0, 0, 0, self.height())
        for i in range(0, 7):
            grad.setColorAt(i / 6, QColor.fromHsv(int(i / 6 * 359), 255, 255))
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(r, 6, 6)
        # 指示器
        y = int(self._hue / 359 * (self.height() - 1))
        p.setPen(QPen(QColor(255, 255, 255), 3))
        p.drawLine(0, y, self.width(), y)
        p.setPen(QPen(QColor(20, 24, 30, 200), 1))
        p.drawLine(0, y - 2, self.width(), y - 2)
        p.drawLine(0, y + 2, self.width(), y + 2)
        p.end()

    def _handle(self, y: int) -> None:
        hue = int(max(0, min(1, y / max(1, self.height() - 1))) * 359)
        self._hue = hue
        self.update()
        self.changed.emit(hue)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._handle(event.position().toPoint().y())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.LeftButton:
            self._handle(event.position().toPoint().y())


class CompactColorDialog(QDialog):
    """全中文取色对话框：色板 / 饱和度明度 / 色相 / RGB / HEX。"""

    def __init__(self, title: str = "选择颜色", current: str = "#1E88E5", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setModal(True)
        self._color = QColor(current) if QColor.isValidColor(current) else QColor("#1E88E5")
        self._syncing = False
        self._build()
        self._apply_styles()
        self._sync_from_color(self._color)
        _hint = self.sizeHint()
        self.setFixedSize(max(470, _hint.width()), max(560, _hint.height()))

    # ---- 构建 ----
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        self._title = QLabel(self.windowTitle())
        self._title.setObjectName("cpTitle")
        root.addWidget(self._title)

        # 预设色板
        presets = QWidget()
        grid = QGridLayout(presets)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        for i, (hexv, name) in enumerate(_PRESETS):
            btn = QPushButton()
            btn.setFixedSize(44, 26)
            btn.setToolTip(name)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: {hexv}; border: 1px solid rgba(0,0,0,60);"
                f" border-radius: 6px; }}"
                f"QPushButton:hover {{ border: 2px solid {SiColors.THEME}; }}")
            btn.clicked.connect(lambda _=False, v=hexv: self.set_color(QColor(v)))
            grid.addWidget(btn, i // 8, i % 8)
        root.addWidget(presets)

        # 取色区：SV 方块 + 色相条
        pick = QHBoxLayout()
        pick.setSpacing(8)
        self._sv = _SVSquare()
        self._hue_bar = _HueBar()
        pick.addWidget(self._sv, 1)
        pick.addWidget(self._hue_bar, 0)
        root.addLayout(pick, 1)

        self._sv.changed.connect(self._on_sv)
        self._hue_bar.changed.connect(self._on_hue)

        # 预览 + HEX + RGB
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self._preview = QFrame()
        self._preview.setObjectName("cpPreview")
        self._preview.setFixedSize(56, 56)
        bottom.addWidget(self._preview)

        fields = QVBoxLayout()
        fields.setSpacing(6)
        hex_row = QHBoxLayout()
        hex_row.setSpacing(6)
        hex_row.addWidget(QLabel("十六进制"))
        self._hex_edit = QLineEdit()
        self._hex_edit.setMaxLength(7)
        self._hex_edit.setFixedWidth(96)
        self._hex_edit.editingFinished.connect(self._on_hex_edited)
        hex_row.addWidget(self._hex_edit)
        hex_row.addStretch(1)
        fields.addLayout(hex_row)

        rgb_row = QHBoxLayout()
        rgb_row.setSpacing(6)
        self._spins = {}
        for key, label in (("r", "红"), ("g", "绿"), ("b", "蓝")):
            rgb_row.addWidget(QLabel(label))
            sp = QSpinBox()
            sp.setRange(0, 255)
            sp.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            sp.setFixedWidth(70)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.valueChanged.connect(self._on_rgb_changed)
            self._spins[key] = sp
            rgb_row.addWidget(sp)
        rgb_row.addStretch(1)
        fields.addLayout(rgb_row)
        bottom.addLayout(fields, 1)
        root.addLayout(bottom)

        # 按钮
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._cancel_btn = QPushButton("取消")
        self._ok_btn = QPushButton("确定")
        for b in (self._cancel_btn, self._ok_btn):
            b.setFixedSize(84, 32)
            b.setCursor(Qt.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        self._ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addWidget(self._ok_btn)
        root.addLayout(btn_row)

    def _apply_styles(self) -> None:
        self.setStyleSheet(f"""
            QDialog {{ background: {SiColors.DIALOG_BG_2}; }}
            QLabel#cpTitle {{ color: {SiColors.TEXT_PRIMARY}; font-size: 12pt;
                              font-weight: 600; background: transparent; }}
            QLabel {{ color: {SiColors.TEXT_SECONDARY}; font-size: 9pt;
                     background: transparent; }}
            QLineEdit, QSpinBox {{ background: {SiColors.SURFACE};
                     border: 1px solid {SiColors.LINE}; border-radius: 6px;
                     padding: 3px 6px; color: {SiColors.TEXT_PRIMARY};
                     font-size: 9pt; }}
            QPushButton {{ background: {SiColors.SURFACE}; border: 1px solid {SiColors.LINE};
                     border-radius: 8px; color: {SiColors.TEXT_PRIMARY}; font-size: 9pt; }}
            QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}
        """)
        self._ok_btn.setStyleSheet(
            f"QPushButton {{ background: {SiColors.THEME}; border: none; color: #FFFFFF;"
            f" border-radius: 8px; font-size: 9pt; }}"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        self._update_preview()

    # ---- 状态同步 ----
    def _update_preview(self) -> None:
        c = self._color
        self._preview.setStyleSheet(
            f"QFrame#cpPreview {{ background: {c.name()};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 8px; }}")

    def _sync_from_color(self, color: QColor) -> None:
        self._syncing = True
        self._color = color
        h, s, v, _a = color.getHsv()
        if h < 0:  # 灰色无色相，沿用当前色相，避免色板跳到红色
            h = self._hue_bar._hue
        self._hue_bar.set_hue(h)
        self._sv.set_hue(h)
        self._sv.set_sv(s, v)
        self._hex_edit.setText(color.name().upper())
        self._spins["r"].setValue(color.red())
        self._spins["g"].setValue(color.green())
        self._spins["b"].setValue(color.blue())
        self._update_preview()
        self._syncing = False

    def _on_sv(self, _s: int, _v: int) -> None:
        if self._syncing:
            return
        s, v = self._sv.sv()
        self._syncing = True
        self._color = QColor.fromHsv(self._hue_bar._hue, s, v)
        self._hex_edit.setText(self._color.name().upper())
        for key, val in (("r", self._color.red()), ("g", self._color.green()),
                         ("b", self._color.blue())):
            self._spins[key].setValue(val)
        self._update_preview()
        self._syncing = False

    def _on_hue(self, hue: int) -> None:
        if self._syncing:
            return
        self._sv.set_hue(hue)
        self._on_sv(*self._sv.sv())

    def _on_rgb_changed(self) -> None:
        if self._syncing:
            return
        color = QColor(self._spins["r"].value(), self._spins["g"].value(),
                       self._spins["b"].value())
        self._sync_from_color(color)

    def _on_hex_edited(self) -> None:
        text = self._hex_edit.text().strip()
        if not text.startswith("#"):
            text = "#" + text
        if QColor.isValidColor(text):
            self._sync_from_color(QColor(text))
        else:
            self._hex_edit.setText(self._color.name().upper())

    # ---- 对外 ----
    def set_color(self, color) -> None:
        """接受 QColor 或任何 QColor 可解析的字符串（#RGB / rgb(...)）。"""
        if isinstance(color, QColor):
            candidate = color
        else:
            text = str(color).strip()
            candidate = QColor(text)
            if not candidate.isValid():
                # 兼容 rgb(r, g, b) / rgba(...) 这类字符串
                import re as _re
                m = _re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", text, _re.I)
                if m:
                    candidate = QColor(int(m.group(1)), int(m.group(2)),
                                       int(m.group(3)))
        if candidate.isValid():
            self._sync_from_color(candidate)

    def selected_color(self) -> str:
        return self._color.name()
