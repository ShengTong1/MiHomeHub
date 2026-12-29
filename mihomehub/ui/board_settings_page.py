# SPDX-License-Identifier: GPL-3.0-or-later
"""桌面卡片设置页：主窗口内嵌，左侧设备，右侧外观与行为。

设计约束（用户反馈）：
- 卡片始终显示房间、指标、状态，不再提供“显示内容”开关；
- 背景色只保留黑 / 白 / 米白三个预设，不弹自定义取色器；
- 每个设备卡片尺寸固定，窗口拖宽后按宽度自动决定每行列数；
- 圆角用滑块 + 数字框联调，所见即所得。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from mihomehub.core import board_store
from mihomehub.core.models import DeviceInfo
from mihomehub.ui.si_theme import SiColors

_PRESET_BG = (
    ("黑色", "#000000"),
    ("白色", "#ffffff"),
    ("米白", "#f5f1e8"),
)

_PRESET_ACCENT = (
    ("米家绿", None),
    ("蓝色", "#3b82f6"),
    ("紫色", "#8b5cf6"),
    ("橙色", "#f59e0b"),
    ("红色", "#ef4444"),
    ("青色", "#06b6d4"),
)


def _chip_qss(checked: bool) -> str:
    if checked:
        return (
            f"QPushButton {{ background: {SiColors.THEME}; color: {SiColors.ON_THEME_TEXT};"
            " border: 1px solid transparent; border-radius: 8px; padding: 0 14px;"
            " font-weight: 600; }"
        )
    return (
        f"QPushButton {{ background: {SiColors.CTRL_BG}; color: {SiColors.TEXT_PRIMARY};"
        f" border: 1px solid {SiColors.CTRL_BORDER}; border-radius: 8px;"
        " padding: 0 14px; font-weight: 500; }"
        f"QPushButton:hover {{ background: {SiColors.CTRL_BG_HOVER}; }}"
    )


class BoardSettingsPage(QWidget):
    """主窗口“桌面卡片”页。所有改动即时保存并实时预览。"""

    content_changed = Signal()
    back_requested = Signal()
    enable_changed = Signal(bool)
    opacity_changed = Signal(float)
    columns_changed = Signal(int)
    background_changed = Signal(object)
    topmost_changed = Signal(bool)
    locked_changed = Signal(bool)
    card_size_changed = Signal(str)
    radius_changed = Signal(int)
    accent_changed = Signal(object)
    snap_changed = Signal(bool)
    blur_changed = Signal(bool)
    bgimage_changed = Signal(object)
    icon_size_changed = Signal(str, int)

    def __init__(self, devices: list[DeviceInfo], parent=None):
        super().__init__(parent)
        self.setObjectName("boardSettingsPage")
        self._devices = list(devices or [])
        self._selected_dids = list(board_store.load_devices())
        self._initial_order = list(board_store.load_order())
        self._loading = False
        self._icon_spins: dict[str, QSpinBox] = {}
        self._bg_buttons: dict[str, QPushButton] = {}
        self._accent_buttons: dict[object, QPushButton] = {}
        self._bg = board_store.get_bg()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(29, 14, 29, 12)
        outer.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        back = QPushButton("←  设备")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.setFixedHeight(32)
        back.setStyleSheet(_chip_qss(False))
        back.clicked.connect(self.back_requested)
        header.addWidget(back)
        page_title = QLabel("桌面卡片")
        page_title.setFont(QFont("Microsoft YaHei UI", 16, QFont.Weight.DemiBold))
        page_title.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        header.addWidget(page_title)
        header.addStretch(1)
        outer.addLayout(header)

        root = QHBoxLayout()
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)
        root.addWidget(self._build_content_column(), stretch=2)
        root.addWidget(self._build_style_column(), stretch=3)
        outer.addLayout(root, stretch=1)
        self._reload()

    # ---------- 左栏：内容 ----------

    def _build_content_column(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("boardSettingsContent")
        # 设备名可能很长（例如“客厅的小米电视 S Pro 85 …”）。若只依赖 sizeHint，
        # 左栏会把右栏挤出窗口。这里给左栏设置上限，超长名称由 QListWidget 省略。
        panel.setMinimumWidth(340)
        panel.setMaximumWidth(480)
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        panel.setStyleSheet(
            f"QFrame#boardSettingsContent {{ background: {SiColors.CARD};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 16px; }}")
        box = QVBoxLayout(panel)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(10)

        title = QLabel("卡片内容")
        title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        title.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        box.addWidget(title)
        hint = QLabel("勾选要显示在桌面卡片上的设备；顺序可随后在卡片上拖动调整。")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        box.addWidget(hint)

        enable = QPushButton("显示桌面卡片")
        enable.setCheckable(True)
        enable.setChecked(board_store.get_enabled())
        enable.setCursor(Qt.CursorShape.PointingHandCursor)
        enable.setFixedHeight(32)
        enable.setStyleSheet(_chip_qss(enable.isChecked()))
        enable.toggled.connect(self._on_enable)
        self._enable_btn = enable
        box.addWidget(enable, alignment=Qt.AlignmentFlag.AlignLeft)

        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索设备 / 房间")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(30)
        self._search.setStyleSheet(
            f"QLineEdit {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_PRIMARY};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 8px; padding: 0 10px; }}")
        self._search.textChanged.connect(self._apply_filter)
        box.addWidget(self._search)

        self._device_list = QListWidget()
        self._device_list.setFrameShape(QFrame.Shape.NoFrame)
        self._device_list.setMinimumWidth(0)
        self._device_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._device_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._device_list.setStyleSheet(
            f"QListWidget {{ background: transparent; color: {SiColors.TEXT_PRIMARY};"
            f" border: none; outline: none; }}"
            f"QListWidget::item {{ padding: 7px 4px; border-radius: 7px; }}"
            f"QListWidget::item:hover {{ background: {SiColors.CTRL_BG_HOVER}; }}")
        self._device_list.itemChanged.connect(self._on_item_changed)
        box.addWidget(self._device_list, stretch=1)
        return panel

    def _reload(self) -> None:
        self._loading = True
        self._device_list.clear()
        for dev in self._devices:
            text = dev.name or dev.did
            if dev.room_name:
                text = f"{text}  ·  {dev.room_name}"
            item = QListWidgetItem(text)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, dev.did)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if dev.did in self._selected_dids
                               else Qt.CheckState.Unchecked)
            self._device_list.addItem(item)
        self._loading = False

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().lower()
        for row in range(self._device_list.count()):
            item = self._device_list.item(row)
            item.setHidden(bool(needle and needle not in item.text().lower()))

    def _checked(self, lst: QListWidget) -> list[str]:
        result = []
        for row in range(lst.count()):
            item = lst.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                result.append(str(item.data(Qt.ItemDataRole.UserRole) or ""))
        return [x for x in result if x]

    def _on_item_changed(self, _item: QListWidgetItem) -> None:
        if self._loading:
            return
        self._save_content()

    def _save_content(self) -> None:
        dids = self._checked(self._device_list)
        keys = [("device", d) for d in dids]
        selected = set(keys)
        order = [e for e in self._initial_order
                 if (e.get("type"), str(e.get("id"))) in selected]
        seen = {(e.get("type"), str(e.get("id"))) for e in order}
        order += [{"type": t, "id": i} for t, i in keys if (t, i) not in seen]
        board_store.save_devices(dids)
        board_store.save_order(order)
        self._selected_dids = dids
        self._initial_order = order
        self.content_changed.emit()

    # ---------- 右栏：外观 ----------

    def _build_style_column(self) -> QWidget:
        outer = QFrame()
        outer.setObjectName("boardSettingsStyle")
        outer.setStyleSheet(
            f"QFrame#boardSettingsStyle {{ background: {SiColors.CARD};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 16px; }}")
        box = QVBoxLayout(outer)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)

        title = QLabel("外观与行为")
        title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        title.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        box.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            f"QScrollBar:vertical {{ background: transparent; width: 8px; }}"
            f"QScrollBar::handle:vertical {{ background: {SiColors.LINE};"
            " border-radius: 4px; min-height: 30px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }")
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)
        lay.addWidget(self._make_layout_section())
        lay.addWidget(self._make_background_section())
        lay.addWidget(self._make_behavior_section())
        lay.addStretch(1)
        scroll.setWidget(inner)
        box.addWidget(scroll, stretch=1)
        return outer

    def _section(self, title_text: str) -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("boardSection")
        frame.setStyleSheet(
            f"QFrame#boardSection {{ background: {SiColors.SURFACE};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 12px; }}")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        label = QLabel(title_text)
        label.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;"
            " font-size: 10pt; font-weight: 600;")
        lay.addWidget(label)
        return frame, lay

    def _make_layout_section(self) -> QWidget:
        frame, lay = self._section("布局")
        row1 = QHBoxLayout()
        row1.setSpacing(10)
        t1 = QLabel("列数随卡片窗口宽度自动调整")
        t1.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};background:transparent;")
        row1.addWidget(t1)
        row1.addStretch(1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(10)
        t2 = QLabel("透明度")
        t2.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};background:transparent;")
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(30, 100)
        self._opacity_slider.setValue(int(board_store.get_opacity() * 100))
        self._opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._opacity_label = QLabel(f"{self._opacity_slider.value()}%")
        self._opacity_label.setStyleSheet(
            f"color:{SiColors.TEXT_SECONDARY};background:transparent;")
        self._opacity_slider.valueChanged.connect(self._on_opacity)
        row2.addWidget(t2); row2.addWidget(self._opacity_slider, stretch=1)
        row2.addWidget(self._opacity_label)
        lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(6)
        t3 = QLabel("卡片尺寸")
        t3.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};background:transparent;")
        row3.addWidget(t3)
        self._density_chips: dict[str, QPushButton] = {}
        for key, text in (("compact", "紧凑"), ("standard", "标准"), ("large", "宽松")):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.clicked.connect(lambda _c=False, v=key: self._on_card_size(v))
            self._density_chips[key] = btn
            row3.addWidget(btn)
        row3.addStretch(1)
        lay.addLayout(row3)
        self._refresh_density_ui()

        row4 = QHBoxLayout()
        t4 = QLabel("圆角"); t4.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};background:transparent;")
        self._radius_slider = QSlider(Qt.Orientation.Horizontal)
        self._radius_slider.setRange(8, 24)
        self._radius_slider.setValue(board_store.get_radius())
        self._radius_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._radius_spin = QSpinBox()
        self._radius_spin.setRange(8, 24)
        self._radius_spin.setValue(board_store.get_radius())
        self._radius_spin.setFixedWidth(66)
        self._radius_spin.setStyleSheet(self._spin_qss())
        self._radius_slider.valueChanged.connect(self._radius_spin.setValue)
        self._radius_slider.valueChanged.connect(self._on_radius)
        self._radius_spin.valueChanged.connect(self._radius_slider.setValue)
        self._radius_spin.valueChanged.connect(self._on_radius)
        row4.addWidget(t4)
        row4.addWidget(self._radius_slider, stretch=1)
        row4.addWidget(self._radius_spin)
        lay.addLayout(row4)
        return frame

    def _make_background_section(self) -> QWidget:
        frame, lay = self._section("背景色")
        hint = QLabel("只保留三种低干扰底色；点选即生效。")
        hint.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};background:transparent;font-size:9pt;")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout(); row.setSpacing(10)
        for name, color in _PRESET_BG:
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(34)
            btn.clicked.connect(lambda _c=False, c=color: self._on_bg(c))
            self._bg_buttons[color] = btn
            row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)
        self._refresh_bg_ui()
        return frame

    def _make_accent_section(self) -> QWidget:
        frame, lay = self._section("强调色")
        hint = QLabel("用于滑块、选中态与关键按钮的强调色。")
        hint.setStyleSheet(
            f"color:{SiColors.TEXT_SECONDARY};background:transparent;font-size:9pt;")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout(); row.setSpacing(8)
        for name, color in _PRESET_ACCENT:
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(30)
            btn.clicked.connect(lambda _c=False, c=color: self._on_accent(c))
            self._accent_buttons[color] = btn
            row.addWidget(btn)
        row.addStretch(1)
        lay.addLayout(row)
        self._refresh_accent_ui()
        return frame

    def _make_behavior_section(self) -> QWidget:
        frame, lay = self._section("行为")
        self._topmost_check = QCheckBox("窗口置顶")
        self._topmost_check.setChecked(board_store.get_topmost())
        self._topmost_check.toggled.connect(self._on_topmost)
        self._lock_check = QCheckBox("锁定卡片（隐藏标题栏、固定位置）")
        self._lock_check.setChecked(board_store.get_locked())
        self._lock_check.toggled.connect(self._on_locked)
        self._snap_check = QCheckBox("拖到屏幕边缘时自动吸附")
        self._snap_check.setChecked(board_store.get_snap())
        self._snap_check.toggled.connect(self._on_snap)
        for chk in (self._topmost_check, self._lock_check, self._snap_check):
            lay.addWidget(chk)
        return frame

    # ---------- 控件回调 ----------

    def _on_enable(self, checked: bool) -> None:
        self._enable_btn.setStyleSheet(_chip_qss(checked))
        board_store.set_enabled(bool(checked))
        self.enable_changed.emit(bool(checked))

    def _on_opacity(self, value: int) -> None:
        self._opacity_label.setText(f"{value}%")
        board_store.set_opacity(value / 100.0)
        self.opacity_changed.emit(value / 100.0)

    def _on_columns(self, value: int) -> None:
        board_store.set_columns(value)
        self.columns_changed.emit(value)

    def _on_card_size(self, key: str) -> None:
        board_store.set_card_size(key)
        self._refresh_density_ui()
        self.card_size_changed.emit(key)

    def _refresh_density_ui(self) -> None:
        current = board_store.get_card_size()
        for key, btn in self._density_chips.items():
            btn.setChecked(key == current)
            btn.setStyleSheet(_chip_qss(key == current))

    def _on_radius(self, value: int) -> None:
        board_store.set_radius(value)
        self.radius_changed.emit(value)

    def _on_bg(self, color: str) -> None:
        self._bg = color
        board_store.set_bg(color)
        self._refresh_bg_ui()
        self.background_changed.emit(color)

    def _refresh_bg_ui(self) -> None:
        current = (self._bg or "#ffffff").lower()
        for color, btn in self._bg_buttons.items():
            active = color.lower() == current
            btn.setChecked(active)
            # 色块本身用底色显示，文字用对比色
            fg = (SiColors.ON_LIGHT_TEXT if color.lower() in ("#ffffff", "#f5f1e8")
                  else SiColors.ON_DARK_TEXT)
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {color}; color: {fg};"
                    f" border: 2px solid {SiColors.THEME}; border-radius: 8px;"
                    " padding: 0 14px; font-weight: 700; }")
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {color}; color: {fg};"
                    f" border: 1px solid {SiColors.LINE}; border-radius: 8px;"
                    " padding: 0 14px; }"
                    f"QPushButton:hover {{ border-color: {SiColors.THEME}; }}")

    def _on_accent(self, color) -> None:
        board_store.set_accent(color)
        self._refresh_accent_ui()
        self.accent_changed.emit(color)

    def _refresh_accent_ui(self) -> None:
        current = board_store.get_accent()
        for color, btn in self._accent_buttons.items():
            active = (color or "") == (current or "")
            btn.setChecked(active)
            swatch = color or SiColors.THEME
            fg = (SiColors.ON_LIGHT_TEXT if str(swatch).lower() in ("#ffffff", "#f5f1e8")
                  else SiColors.ON_DARK_TEXT)
            border = SiColors.THEME if active else SiColors.LINE
            width = 2 if active else 1
            btn.setStyleSheet(
                f"QPushButton {{ background: {swatch}; color: {fg};"
                f" border: {width}px solid {border}; border-radius: 8px;"
                " padding: 0 10px; font-weight: 600; }"
                f"QPushButton:hover {{ border-color: {SiColors.THEME}; }}")

    def _on_topmost(self, checked: bool) -> None:
        board_store.set_topmost(bool(checked))
        self.topmost_changed.emit(bool(checked))

    def _on_locked(self, checked: bool) -> None:
        board_store.set_locked(bool(checked))
        self.locked_changed.emit(bool(checked))

    def _on_snap(self, checked: bool) -> None:
        board_store.set_snap(bool(checked))
        self.snap_changed.emit(bool(checked))

    def _on_blur(self, checked: bool) -> None:
        board_store.set_blur(bool(checked))
        self.blur_changed.emit(bool(checked))

    def _on_icon_size(self, did: str, value: int) -> None:
        board_store.set_icon_size(did, value)
        self.icon_size_changed.emit(did, value)

    def _choose_bg_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择卡片背景图", "",
            "图片 (*.png *.jpg *.jpeg *.bmp *.webp)")
        if path:
            self._set_bg_image(path)

    def _set_bg_image(self, path: str | None) -> None:
        board_store.set_bg_image(path)
        self.bgimage_changed.emit(path)

    @staticmethod
    def _spin_qss() -> str:
        return (
            f"QSpinBox {{ background: {SiColors.CARD}; color: {SiColors.TEXT_PRIMARY};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 7px; padding: 2px 6px; }}"
            "QSpinBox::up-button, QSpinBox::down-button { width: 0px; border: none; }"
        )

    def update_devices(self, devices: list[DeviceInfo]) -> None:
        self._devices = list(devices or [])
        self._reload()
