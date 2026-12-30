# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""桌面卡片的管理对话框：勾选设备与设置卡片外观。

设备页只列设备，顶部按关键字与房间两个条件筛选；
房间选项带家庭名前缀以区分不同家庭的同名房间。

本窗只决定"卡片上放哪些"，**不提供排序**：顺序直接在卡片面板上按住卡片
拖动调整。两个地方都能排序必然互相覆盖，留一个入口最不容易出错。

透明度等外观设置都是**拖动/点击即生效**（所见即所得），点「取消」
也会保留这些调整；点「保存」只决定设备清单是否写入。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from mihomehub.core import board_store
from mihomehub.core.models import DeviceInfo
from mihomehub.ui.overlay_dialog import OverlayDialog
from mihomehub.ui.room_filter import (
    apply_room_combo_theme,
    make_room_combo,
    refresh_room_combo,
    room_key,
)
from mihomehub.ui.si_theme import (
    SiColors,
    check_toggle_qss,
    primary_button_qss,
    secondary_button_qss,
)

_OPACITY_MIN, _OPACITY_MAX = 30, 100  # 滑块刻度用整数百分比

_SWATCH = 26  # 色块边长


class BoardManagerDialog(OverlayDialog):
    PANEL_TONE = 2
    """桌面卡片的设备清单与外观设置。"""

    # 实时预览：拖动/点击过程中直接改 Board 窗口
    opacity_preview = Signal(float)
    # None = 跟随主题；其它为 "#rrggbb"
    background_preview = Signal(object)
    topmost_preview = Signal(bool)
    lock_preview = Signal(bool)
    # v2 自由度 / 玻璃外观
    card_size_preview = Signal(str)
    radius_preview = Signal(int)
    accent_preview = Signal(object)      # None=米家绿；否则 "#rrggbb"
    fields_preview = Signal(dict)        # {"room":bool,"metric":bool,"status":bool}
    snap_preview = Signal(bool)
    bgimage_preview = Signal(object)     # None=无背景图；否则路径

    def __init__(self, devices: list[DeviceInfo], parent=None, initial_page: int = 0,
                 store=None, board_id: str | None = None, title: str | None = None):
        # 与托盘管理同款观感：铺满窗口的可拖拽面板，无遮罩
        super().__init__(parent, overlay=False)
        self._store = store if store is not None else board_store
        self.board_id = board_id
        # 设备 / 外观拆成两个独立窗口：一个窗口只做一件事，不再用页签互相切换
        self._page = 1 if initial_page else 0
        self.setWindowTitle("桌面卡片设置" if not title else str(title))
        self._card_size: str = self._store.get_card_size()
        self._radius: int = self._store.get_radius()
        self._show_room = self._store.get_show_room()
        self._show_metric = self._store.get_show_metric()
        self._show_status = self._store.get_show_status()
        self._checks: dict[str, QPushButton] = {}
        self._rows: dict[str, QWidget] = {}
        # 设备页展示顺序，保存时按它输出
        self._device_keys: list[str] = []
        # 打开时的混排顺序：保存时保留用户已在卡片上拖好的相对顺序，
        # 新勾选的追加到末尾（本窗不再排序，避免覆盖面板上的拖拽结果）
        self._initial_order: list[dict] = self._store.load_order()

        lay = QVBoxLayout(self._panel)
        lay.setContentsMargins(16, 12, 16, 16)
        lay.setSpacing(12)

        # ---- 标题栏（整条可拖动窗口） ----
        title_bar = QFrame(self._panel)
        title_bar.setObjectName("boardTitleBar")
        title_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        title_bar.setStyleSheet("QFrame#boardTitleBar { background: transparent; }")
        title_bar.setCursor(Qt.CursorShape.OpenHandCursor)
        self._title_bar = title_bar
        self._header_drag_pos = None
        title_bar.installEventFilter(self)
        header = QHBoxLayout(title_bar)
        header.setContentsMargins(4, 2, 4, 2)
        header.setSpacing(8)
        # 返回箭头并入标题行：删掉「外观/场景」页签后，单独一行只剩一个
        # 返回键太突兀，这里与标题同排更紧凑。
        header.addWidget(self._make_back_button())
        header_title = QLabel("桌面卡片设置")
        header_title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        header_title.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        header.addWidget(header_title)
        header.addStretch(1)
        lay.addWidget(title_bar)

        # ---- 单页直出：设备 / 外观 各自独立窗口，无页签切换 ----
        self._tab_buttons: list[QPushButton] = []

        self._stack = QStackedWidget()
        self._stack.addWidget(self._make_device_page())
        self._style_page = self._make_style_page()
        self._stack.addWidget(self._style_page)
        self._stack.setCurrentIndex(self._page)
        lay.addWidget(self._stack, stretch=1)

        self._fill_device_rows(devices)

        lay.addWidget(self._make_button_row())

    # ---------- 页签与两个页面 ----------

    def _make_back_button(self) -> QPushButton:
        """返回箭头：统一“设置子页”的出口，并入标题行。"""
        back = QPushButton()
        back.setFixedSize(32, 30)
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.setToolTip("返回")
        back.setAccessibleName("返回")
        try:
            import qtawesome as qta
            back.setIcon(qta.icon('ph.arrow-left-light', color=SiColors.TEXT_PRIMARY))
        except Exception:
            back.setText("‹")
        back.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 8px; }}"
            f"QPushButton:hover {{ background: {SiColors.CTRL_BG_HOVER}; }}")
        back.clicked.connect(self.reject)
        return back

    def _make_device_page(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)

        self._subtitle = QLabel(
            "勾选设备加入卡片；顺序可直接在卡片面板上按住卡片拖动调整")
        self._subtitle.setWordWrap(True)
        self._subtitle.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        box.addWidget(self._subtitle)

        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索设备 / 房间…")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(28)
        self._search.setStyleSheet(self._search_qss())
        self._search.textChanged.connect(self._apply_device_filter)
        # 搜索行右侧放房间下拉：两台名字相近的设备分属不同房间时，
        # 光靠关键字还得从名字里认房间，按房间收窄比反复改关键字快
        self._room_combo = make_room_combo()
        self._room_combo.currentIndexChanged.connect(
            lambda _index: self._apply_device_filter(self._search.text()))
        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(8)
        search_row.addWidget(self._search, stretch=1)
        search_row.addWidget(self._room_combo)
        box.addLayout(search_row)

        scroll, host = self._make_list_scroll()
        self._host = host
        self._list_lay = QVBoxLayout(host)
        # 右侧留 10px：卡片直接贴到滚动条上会显得挤（用户实测反馈），
        # 与托盘管理的间距保持一致
        self._list_lay.setContentsMargins(0, 0, 10, 0)
        self._list_lay.setSpacing(8)
        box.addWidget(scroll, stretch=1)
        self._scroll = scroll
        return page

    @staticmethod
    def _make_list_scroll() -> tuple[QScrollArea, QWidget]:
        """列表滚动区：无边框、无横向滚动条（行按视口宽度铺满）。"""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        scroll.setWidget(host)
        return scroll, host

    def _make_style_page(self) -> QWidget:
        # 四个分区直接置于面板，避免滚动区视口在下方绘制灰底。
        inner = QWidget()
        box = QVBoxLayout(inner)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        box.addWidget(self._make_density_section())
        box.addWidget(self._make_fields_section())
        box.addWidget(self._make_opacity_section())
        box.addWidget(self._make_radius_section())
        self._style_hint = QLabel("透明度仅用于当前卡片，其余设置由全部卡片共用。改动自动保存。")
        self._style_hint.setWordWrap(True)
        self._style_hint.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        box.addWidget(self._style_hint)
        box.addStretch(1)
        return inner

    @staticmethod
    def _search_qss() -> str:
        return (
            f"QLineEdit {{ background: {SiColors.SURFACE}; border: 1px solid {SiColors.LINE};"
            f" border-radius: 8px; padding: 2px 10px; color: {SiColors.TEXT_PRIMARY};"
            " font-size: 9pt; }"
            f"QLineEdit:focus {{ border-color: {SiColors.THEME}; }}")

    # ---------- 列表构建 ----------

    def _fill_device_rows(self, devices: list[DeviceInfo]) -> None:
        """填充设备页：已选在前（按卡片当前顺序），其余按"在线优先+名称"排。"""
        selected = self._store.load_devices()
        dev_map = {d.did: d for d in devices}
        placed: list[str] = []
        for entry in self._initial_order:
            if entry.get("type") != "device":
                continue
            did = entry.get("id")
            if did in selected and did in dev_map and did not in placed:
                placed.append(did)
        # 顺序表遗漏的已选设备（旧数据兜底），离线也保留：
        # 否则保存时会被静默丢掉
        for did in selected:
            if did in dev_map and did not in placed:
                placed.append(did)
        for did in placed:
            self._add_row(dev_map[did], True)
        # 未选设备全部列出（含离线，名字标灰）：离线设备也可能要放进卡片
        # 长期摆放，藏起来只会让用户以为"设备丢了"。在线优先、同状态按名排
        for dev in sorted((d for d in devices if d.did not in selected),
                          key=lambda d: (0 if d.online else 1, d.name)):
            self._add_row(dev, False)
        self._list_lay.addStretch(1)
        # 房间下拉的选项来自实际设备：一台都没有房间归属时整块收起，
        # 把整行宽度让给搜索框
        has_rooms = refresh_room_combo(self._room_combo, devices)
        self._room_combo.setVisible(has_rooms)

    def _make_row_base(self) -> tuple[QFrame, QHBoxLayout]:
        """两页共用的行外壳：撑满视口宽度，右侧只留一点点边距。"""
        row = QFrame()
        row.setObjectName("boardRow")
        row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row.setFixedHeight(48)
        # 之前这里是定宽 290 + 右侧 16px 内边距：面板比它宽时，
        # 卡片右边缘到滚动条之间会空出一大条（用户实测反馈太远）
        row.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._reset_row_style(row)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(10, 8, 10, 8)
        return row, rl

    def _make_check_button(self, key: str, checked: bool) -> QPushButton:
        btn = QPushButton("✓" if checked else "+")
        btn.setFixedSize(28, 28)
        btn.setCheckable(True)
        btn.setChecked(checked)
        # 文字必须随勾选态同步：QSS 只管背景色，固定文字会绿底加号/暗底对勾
        btn.toggled.connect(lambda c, b=btn: b.setText("✓" if c else "+"))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(check_toggle_qss(28))
        self._checks[key] = btn
        return btn

    def _add_row(self, dev: DeviceInfo, checked: bool) -> None:
        row, rl = self._make_row_base()
        name = QLabel(f"{dev.name}  ·  {dev.room_name}")
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        name.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY if dev.online else SiColors.OFFLINE_TEXT};"
            " background: transparent;")
        rl.addWidget(name, stretch=1)
        rl.addWidget(self._make_check_button(dev.did, checked))
        self._rows[dev.did] = row
        self._device_keys.append(dev.did)
        # 搜索匹配用：设备名 + 房间名，大小写不敏感
        row._search_text = f"{dev.name} {dev.room_name}".lower()
        # 房间筛选用：与下拉项的 item data 同一种键（家庭 + 房间）
        row._room_key = room_key(dev)
        # 已选但因离线只出现在列表里的设备，标出来免得以为它在线
        row._is_offline = not dev.online
        self._list_lay.addWidget(row)

    def _apply_device_filter(self, text: str) -> None:
        """设备页：关键字与房间两个条件取交集，只隐藏行、不动勾选状态。"""
        self._filter_rows(self._device_keys, text, use_room=True)

    def _filter_rows(self, keys: list[str], text: str,
                     *, use_room: bool) -> None:
        keyword = (text or "").strip().lower()
        room = self._room_combo.currentData() if use_room else None
        for key in keys:
            row = self._rows.get(key)
            if row is None:
                continue
            visible = not keyword or keyword in getattr(row, "_search_text", "")
            if visible and room is not None:
                visible = getattr(row, "_room_key", None) == room
            row.setVisible(visible)

    # ---------- 透明度 ----------

    def _make_opacity_section(self) -> QWidget:
        """透明度：滑块拖动即实时改 Board 窗口（所见即所得）。"""
        box, lay = self._make_section_box()
        head = QHBoxLayout()
        title = QLabel("透明度")
        title.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent; font-size: 9pt;")
        head.addWidget(title)
        self._opacity_hint = QLabel()
        self._opacity_hint.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        head.addStretch(1)
        head.addWidget(self._opacity_hint)
        lay.addLayout(head)
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(_OPACITY_MIN, _OPACITY_MAX)
        value = self._store.get_opacity()
        self._opacity_slider.setValue(round(value * 100))
        self._opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._opacity_slider.valueChanged.connect(self._on_opacity_changed)
        lay.addWidget(self._opacity_slider)
        self._refresh_opacity_hint(self._opacity_slider.value())
        return box

    def _on_opacity_changed(self, value: int) -> None:
        self._refresh_opacity_hint(value)
        # 落盘由对话框负责，预览信号只驱动卡片窗口，
        # 这样即使卡片创建失败/已隐藏，透明度的设置也不会丢
        self._store.set_opacity(value / 100.0)
        self.opacity_preview.emit(value / 100.0)

    def _refresh_opacity_hint(self, value: int) -> None:
        self._opacity_hint.setText(
            f"{value}%　悬停时不透明" if value < 100 else "100%")

    def opacity(self) -> float:
        return self._opacity_slider.value() / 100.0

    # ---------- 卡片尺寸 / 字段显隐 / 外观 ----------

    def _make_density_section(self) -> QWidget:
        box, lay = self._make_section_box()
        head = QHBoxLayout()
        title = QLabel("卡片尺寸")
        title.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent; font-size: 9pt;")
        head.addWidget(title)
        head.addStretch(1)
        self._density_hint = QLabel()
        self._density_hint.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        head.addWidget(self._density_hint)
        lay.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(6)
        self._density_chips: dict[str, QPushButton] = {}
        for key, text, tip in (("compact", "紧凑", "小卡片，一屏放更多设备"),
                               ("standard", "标准", "默认尺寸"),
                               ("large", "宽松", "卡片更大，名称更宽松")):
            chip = self._make_text_chip(text, tip)
            chip.clicked.connect(lambda _c=False, v=key: self._set_card_size(v))
            self._density_chips[key] = chip
            row.addWidget(chip)
        row.addStretch(1)
        lay.addLayout(row)
        self._refresh_density_ui()
        return box

    def _set_card_size(self, size: str) -> None:
        self._card_size = size
        self._store.set_card_size(size)
        self._refresh_density_ui()
        self.card_size_preview.emit(size)

    def _refresh_density_ui(self) -> None:
        for key, chip in getattr(self, "_density_chips", {}).items():
            chip.setChecked(key == self._card_size)
        label = {"compact": "紧凑", "standard": "标准", "large": "宽松"}.get(self._card_size, "标准")
        if hasattr(self, "_density_hint"):
            self._density_hint.setText(label)

    def _make_fields_section(self) -> QWidget:
        box, lay = self._make_section_box()
        head = QHBoxLayout()
        title = QLabel("卡片显示内容")
        title.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent; font-size: 9pt;")
        head.addWidget(title)
        head.addStretch(1)
        lay.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(6)
        self._field_chips: dict[str, QPushButton] = {}
        for key, text, init in (("room", "房间", self._show_room),
                                ("metric", "外显值", self._show_metric),
                                ("status", "在线状态", self._show_status)):
            chip = self._make_text_chip(text, f"是否在卡片上显示{text}")
            chip.setChecked(init)
            chip.clicked.connect(lambda _c=False: self._on_fields_changed())
            self._field_chips[key] = chip
            row.addWidget(chip)
        row.addStretch(1)
        lay.addLayout(row)
        return box

    def _on_fields_changed(self) -> None:
        state = {k: chip.isChecked() for k, chip in self._field_chips.items()}
        self._show_room = state["room"]
        self._show_metric = state["metric"]
        self._show_status = state["status"]
        self._store.set_show_room(self._show_room)
        self._store.set_show_metric(self._show_metric)
        self._store.set_show_status(self._show_status)
        self.fields_preview.emit(state)

    def _make_radius_section(self) -> QWidget:
        box, lay = self._make_section_box()
        head = QHBoxLayout()
        title = QLabel("外观")
        title.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent; font-size: 9pt;")
        head.addWidget(title)
        self._radius_hint = QLabel(f"圆角 {self._radius}")
        self._radius_hint.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        head.addStretch(1)
        head.addWidget(self._radius_hint)
        lay.addLayout(head)
        self._radius_slider = QSlider(Qt.Orientation.Horizontal)
        self._radius_slider.setRange(8, 24)
        self._radius_slider.setValue(self._radius)
        self._radius_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._radius_slider.valueChanged.connect(self._on_radius_changed)
        lay.addWidget(self._radius_slider)
        return box

    def _on_radius_changed(self, value: int) -> None:
        self._radius = value
        self._radius_hint.setText(f"圆角 {value}")
        self._store.set_radius(value)
        self.radius_preview.emit(value)

    # ---------- 背景色 ----------

    def _make_section_box(self) -> tuple[QFrame, QVBoxLayout]:
        """分区外框（与其他外观分区同款），返回框与内部布局。"""
        box = QFrame()
        box.setObjectName("boardSection")
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        box.setStyleSheet(
            f"QFrame#boardSection {{ background: {SiColors.CARD};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 10px; }}")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(6)
        return box, lay

    def _make_text_chip(self, text: str, tip: str) -> QPushButton:
        chip = QPushButton(text)
        chip.setCheckable(True)
        chip.setFixedHeight(_SWATCH)
        chip.setToolTip(tip)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setStyleSheet(self._text_chip_qss())
        return chip

    @staticmethod
    def _text_chip_qss() -> str:
        return (
            f"QPushButton {{ background: {SiColors.SURFACE}; border: 2px solid transparent;"
            " border-radius: 13px; padding: 0 10px; font-size: 8pt;"
            f" color: {SiColors.TEXT_PRIMARY}; }}"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}"
            f"QPushButton:checked {{ border: 2px solid {SiColors.THEME}; }}")

    # ---------- 底部按钮 ----------

    @staticmethod
    def _plain_btn_qss(primary: bool) -> str:
        # 主按钮文字固定白色（保存/确定这类"内容文字"不随主题翻转）
        if primary:
            return primary_button_qss()
        return secondary_button_qss()

    def _make_button_row(self) -> QWidget:
        row = QHBoxLayout()
        row.addStretch(1)
        if getattr(self, "_page", 0) == 1:
            # 外观设置全部即时生效并落盘，本窗只需一个出口
            close = QPushButton("完成")
            close.setCursor(Qt.CursorShape.PointingHandCursor)
            close.setStyleSheet(self._plain_btn_qss(True))
            close.clicked.connect(self.accept)
            row.addWidget(close)
            self._ok_btn = close
            self._cancel_btn = None
            holder = QWidget()
            holder.setLayout(row)
            return holder
        cancel = QPushButton("取消")
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(self._plain_btn_qss(False))
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        ok = QPushButton("保存")
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setStyleSheet(self._plain_btn_qss(True))
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        self._cancel_btn = cancel
        self._ok_btn = ok
        holder = QWidget()
        holder.setLayout(row)
        return holder

    # ---------- 行样式与结果 ----------

    def _reset_row_style(self, row) -> None:
        row.setStyleSheet(
            f"QFrame#boardRow {{ background: {SiColors.CARD};"
            f" border: 1px solid {SiColors.LINE}; border-radius: 10px; }}"
            f"QFrame#boardRow:hover {{ background: {SiColors.CARD_HOVER}; }}")

    def _checked_keys(self, keys: list[str]) -> list[str]:
        return [k for k in keys
                if (btn := self._checks.get(k)) is not None and btn.isChecked()]

    def selected_dids(self) -> list[str]:
        """已勾选的设备 did（设备页顺序）。"""
        return self._checked_keys(self._device_keys)

    def ordered_items(self) -> list[dict]:
        """设备展示顺序（写入 board.json 的 order）。

        本窗不再提供排序，保留打开时的既有顺序，只把新勾选的设备
        按设备页顺序追加到末尾。
        """
        checked = [{"type": "device", "id": k} for k in self.selected_dids()]
        keys = {(e["type"], e["id"]) for e in checked}
        order = [e for e in self._initial_order
                 if (e.get("type"), e.get("id")) in keys]
        seen = {(e["type"], e["id"]) for e in order}
        order += [e for e in checked if (e["type"], e["id"]) not in seen]
        return order

    # ---------- 窗口与拖拽 ----------

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "_title_bar", None) and event.type() in (
            event.Type.MouseButtonPress, event.Type.MouseMove,
            event.Type.MouseButtonRelease,
        ):
            if event.type() == event.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._header_drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if event.type() == event.Type.MouseMove:
                if self._header_drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                    self.move(event.globalPosition().toPoint() - self._header_drag_pos)
                return True
            if event.type() == event.Type.MouseButtonRelease:
                self._header_drag_pos = None
                return False
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._header_drag_pos = None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._header_drag_pos = None
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._header_drag_pos = None
        super().mouseReleaseEvent(event)

    # 面板四周内缩，给圆角投影留出绘制空间；不留则投影被窗口边界裁成直角
    _PANEL_INSET = 16

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        m = self._PANEL_INSET
        self._panel.setGeometry(m, m, max(1, self.width() - 2 * m),
                                max(1, self.height() - 2 * m))

    def retheme(self) -> None:
        """主题切换：面板内所有内联样式都是构造期求值，须逐控件重设。

        按各控件当前状态更新配色。
        """
        super().retheme()
        for row in self._rows.values():
            self._reset_row_style(row)
        self._search.setStyleSheet(self._search_qss())
        # 房间下拉：配色与自绘箭头都要跟着换
        apply_room_combo_theme(self._room_combo)
        for btn in self._checks.values():
            btn.setText("✓" if btn.isChecked() else "+")
            btn.setStyleSheet(check_toggle_qss(28))
        for label in (self._opacity_hint, self._radius_hint, self._density_hint, self._style_hint):
            if label is None:
                continue
            label.setStyleSheet(
                f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        self._subtitle.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        for box in self.findChildren(QFrame):
            if box.objectName() == "boardSection":
                box.setStyleSheet(
                    f"QFrame#boardSection {{ background: {SiColors.CARD};"
                    f" border: 1px solid {SiColors.LINE}; border-radius: 10px; }}")
        for chip in (*self._field_chips.values(), *self._density_chips.values()):
            chip.setStyleSheet(self._text_chip_qss())
        for btn in (getattr(self, "_cancel_btn", None), getattr(self, "_ok_btn", None)):
            if btn is not None:
                btn.setStyleSheet(self._plain_btn_qss(btn is self._ok_btn))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 设置项挪进「外观」页后，设备页可以把整块高度让给列表
        self._center_on_screen(360 + 32, (510 if self._page else 620) + 32)
        self.raise_()
        self._fade_in()
