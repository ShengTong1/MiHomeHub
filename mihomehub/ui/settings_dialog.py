# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""设置窗口：无边框可拖拽面板 + 背部暗色遮罩，与设备详情页同款观感。

设置项按「主题界面 / 应用功能」两分类展示：标题下方的横向 tab 切换
分类，内容区切页时做整体淡入过渡（与主页切换房间同款），避免直接
替换带来的生硬变化。
"""

from PySide6.QtCore import QEvent, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from mihomehub.core import board_store, settings_store
from mihomehub.core.models import is_speaker
from mihomehub.ui.overlay_dialog import OverlayDialog
from mihomehub.ui.si_theme import (
    SiColors,
    _contrast,
    _luminance,
    apply_combo_qss,
    themed_combo,
    themed_switch,
    themed_tab_button,
)

# 下拉文案 -> 设置值
_THEME_MODE_LABELS = {"system": "跟随系统", "light": "浅色模式", "dark": "深色模式"}
_THEME_LABEL_TO_MODE = {v: k for k, v in _THEME_MODE_LABELS.items()}
def _chip_border() -> str:
    """预设色块描边色：深色主题下 LINE 与卡片几乎同色，改用半透明次级文字色，
    保证每个色块的 1px 描边都看得清（此前被误当成“边框显示不全”）。"""
    from PySide6.QtGui import QColor
    c = QColor(SiColors.TEXT_SECONDARY)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, 115)"

_THEME_COLORS = {"green": ("绿色", "#00cc92"), "pink": ("粉色", "#db2777"),
                 "yellow": ("黄色", "#eab308"), "blue": ("蓝色", "#2563eb")}

_TAB_APPEARANCE, _TAB_FEATURES = 0, 1
_TAB_TITLES = ("主题界面", "应用功能")
# 切页淡入时长：与主页房间切换同款
_FADE_MS = 160


def _sync_switch(switch) -> None:
    """siui 开关进度同步：setChecked 后须手动对齐动画内部 current。"""
    switch.progress = 1 if switch.isChecked() else 0
    switch.progress_ani.fromProperty()


class _PagesHost(QWidget):
    """叠放两页的容器：尺寸变化时把两页同步铺满，保持完全重叠。

    两页刻意不进布局而是绝对定位，同一时刻只有一页可见，切换即
    hide/show + 新页淡入。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._pages: list[QWidget] = []

    def add_page(self, page: QWidget) -> None:
        page.setParent(self)
        self._pages.append(page)
        page.setGeometry(self.rect())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        for page in self._pages:
            page.setGeometry(self.rect())


class SettingsDialog(OverlayDialog):
    PANEL_TONE = 2
    """设置对话框：暗色遮罩 + 居中圆角面板，可拖拽。"""

    diagnostics_requested = Signal()
    update_check_requested = Signal()
    about_requested = Signal()

    def __init__(self, parent=None, devices=None):
        super().__init__(parent)
        self._devices = devices or []
        self.setWindowTitle("设置")
        # 尺寸由 showEvent 按主窗口显隐决定：可见时覆盖主窗口，隐藏时铺满屏幕
        self._header_drag_pos = None
        self._current_tab = _TAB_APPEARANCE

        # ---- 圆角面板：居中显示 ----
        # 直接用基类的 overlayPanel 对象名与配套样式；改名会让
        # 基类样式表的选择器对不上，面板退化为透明底
        panel = self._panel
        # 分类展示后单项行更少，面板放大到主窗口约八成，减少滚动
        if parent is not None:
            pw = max(720, int(parent.width() * 0.78))
            ph = max(520, int(parent.height() * 0.82))
        else:
            pw, ph = 720, 520
        panel.setFixedSize(pw, ph)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(20, 14, 20, 18)
        lay.setSpacing(12)

        # ---- 标题栏：可拖拽 ----
        title_bar = QFrame(panel)
        title_bar.setObjectName("settingsTitleBar")
        title_bar.setStyleSheet("QFrame#settingsTitleBar { background: transparent; }")
        title_bar.setCursor(Qt.CursorShape.OpenHandCursor)
        self._title_bar = title_bar
        title_bar.installEventFilter(self)

        header = QHBoxLayout(title_bar)
        header.setContentsMargins(4, 2, 4, 2)
        header.setSpacing(8)
        self._title_label = QLabel("设置")
        self._title_label.setFont(QFont("Microsoft YaHei UI", 13, QFont.Weight.DemiBold))
        header.addWidget(self._title_label)
        header.addStretch(1)
        lay.addWidget(title_bar)

        # ---- 分类 tab：标题下方靠左横向排布 ----
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(4, 0, 4, 0)
        tab_row.setSpacing(8)
        self._tab_buttons: list = []
        for index, title in enumerate(_TAB_TITLES):
            btn = themed_tab_button(title)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(32)
            btn.clicked.connect(lambda _, i=index: self._switch_tab(i))
            tab_row.addWidget(btn)
            self._tab_buttons.append(btn)
        tab_row.addStretch(1)
        lay.addLayout(tab_row)

        # ---- 内容区：两页叠放，靠动画切隐 ----
        self._pages_host = _PagesHost(panel)
        lay.addWidget(self._pages_host, stretch=1)

        self._appearance_scroll = self._build_appearance_page()
        self._features_scroll = self._build_features_page()
        self._pages_host.add_page(self._appearance_scroll)
        self._pages_host.add_page(self._features_scroll)

        # ---- 底部按钮 ----
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        # 取消：不落盘并把即时预览（主题/主题色/底色）回滚到打开前的值，
        # 与保存按钮成套出现（之前只有保存，误点后无法撤回）。
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setAutoDefault(False)
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self._cancel_btn)
        self._done_btn = QPushButton("保存设置")
        self._done_btn.setAutoDefault(False)
        self._done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._done_btn.clicked.connect(self._save_and_accept)
        btn_row.addWidget(self._done_btn)
        lay.addLayout(btn_row)

        # 全部内联样式集中一处：构造与主题切换（retheme）共用
        self._apply_styles()
        self._on_tray_toggled(self._tray_toggle.isChecked())
        self._apply_voice_fab_state(self._has_speaker)
        self._apply_speaker_state(self._has_speaker)
        self._apply_autostart_state(self._autostart_supported)
        self._sync_tab_style()
        self._show_tab(_TAB_APPEARANCE, animated=False)

    def show_tab(self, index: int) -> None:
        """外部入口：直接切到指定分类页（0 主题 / 1 功能 / 2 卡片 / 3 托盘）。"""
        if 0 <= index < len(_TAB_TITLES):
            self._switch_tab(index)

    # ---------- 页面构建 ----------

    def _make_item(self, title: str, desc: str):
        """设置项卡片外壳：返回 (卡片, 标题, 描述, 行布局)，控件由调用方塞入行。"""
        item = QFrame()
        row = QHBoxLayout(item)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(4)
        texts.addStretch(1)
        label = QLabel(title)
        texts.addWidget(label)
        desc_label = QLabel(desc)
        desc_label.setWordWrap(True)
        desc_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        texts.addWidget(desc_label)
        texts.addStretch(1)
        row.addLayout(texts, stretch=1)
        return item, label, desc_label, row

    def _build_scroll(self, items: list[QFrame]) -> QScrollArea:
        """一组设置项卡片装进滚动区：项数增多/高缩放时滚动代替裁切。"""
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        body = QVBoxLayout(host)
        body.setContentsMargins(8, 6, 8, 0)
        body.setSpacing(8)
        for item in items:
            body.addWidget(item)
        body.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: transparent; width: 6px; margin: 0; }"
            f"QScrollBar::handle:vertical {{ background: {SiColors.SCROLLBAR};"
            " border-radius: 3px; min-height: 30px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { height: 0; background: none; }")
        scroll.setWidget(host)
        return scroll

    def _build_appearance_page(self) -> QScrollArea:
        """主题界面：主题配色、界面缩放比例、小爱悬浮对话按钮。

        每块设置由独立的 _build_*_section 负责建行并把行控件记到 self 上，
        这里只按顺序装配。新增设置项时只加一个 section，不再往一个
        两百多行的方法里继续塞。
        """
        self._build_look_section()
        self._build_density_section()
        self._build_scale_section()
        self._build_fab_section()
        return self._build_scroll([
            self._look_item, self._color_item, self._density_item,
            self._scale_item, self._fab_item,
        ])

    def _build_look_section(self) -> None:
        """外观颜色（明暗模式 + 主题色 + 底色合并为一栏）。

        原「外观模式」「背景颜色」两行并列，观感割裂，还可能配出深色+米白
        的冲突组合。合并成一栏：先选明暗，再挑底色，并按明暗自动禁用不搭
        的底色；底色仍统一作用于主窗口与桌面卡片。
        """
        self._look_item, self._look_label, self._look_desc, look_row = self._make_item(
            "外观颜色",
            "浅底配浅色、深底配深色，也可填入自定义 HEX 底色")
        self._theme_item = self._bg_item = self._look_item
        self._theme_label = self._bg_label = self._look_label
        self._theme_desc = self._bg_desc = self._look_desc

        look_box = QWidget()
        look_v = QVBoxLayout(look_box)
        look_v.setContentsMargins(0, 0, 0, 0)
        look_v.setSpacing(8)

        look_v.addWidget(self._build_mode_row())

        self._color_item, self._color_label, self._color_desc, color_row = self._make_item(
            "主题色", "为按钮、选中项和浮窗搭配统一色系，支持深浅模式")
        # 行间距与「外观颜色」行统一为 8px：两行右端都以色块锚定在同一
        # 右缘，间距一致后倒数第二个元素（末位色块/「自定义」标签）才能
        # 纵向对齐；12px 时蓝色与暖沙错开 8px、两个「自定义」错开 4px。
        color_row.setSpacing(8)
        self._build_color_row(color_row)

        look_v.addWidget(self._build_bg_row())
        look_row.addWidget(look_box, 1)
        self._refresh_bg_buttons()
        self._update_bg_availability()

    def _build_mode_row(self) -> QWidget:
        """明暗下拉（「明暗」标签行已删除，combo 保留供统一样式代码引用）。"""
        self._original_mode = settings_store.get_theme_mode()
        self._pending_mode = self._original_mode
        self._theme_combo = themed_combo(
            [_THEME_MODE_LABELS[m] for m in ("system", "light", "dark")],
            current=_THEME_MODE_LABELS[self._pending_mode])
        self._theme_combo.currentTextChanged.connect(self._on_theme_selected)

        box = QWidget()
        mode_row = QHBoxLayout(box)
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(8)
        mode_tag = QLabel("明暗")
        mode_tag.setStyleSheet(
            f"background: transparent; color: {SiColors.TEXT_SECONDARY}; font-size: 8pt;")
        mode_row.addWidget(mode_tag)
        mode_row.addWidget(self._theme_combo)
        mode_row.addStretch(1)
        # 「明暗」行已删除：底色直接决定界面明暗（浅底→浅色、深底→深色、
        # 跟随系统→system），此处 combo 仅保留给统一样式代码引用，不显示。
        self._theme_combo.setVisible(False)
        return box

    def _build_color_row(self, color_row: QHBoxLayout) -> None:
        """主题色：预设色块 + 自定义色槽 + HEX 输入框。"""
        self._original_color = settings_store.get_theme_color()
        self._pending_color = self._original_color
        self._color_group = QButtonGroup(self)
        # 预设色右对齐：行首放弹性空间，色块整体靠右
        color_row.addStretch(1)
        self._color_buttons = {}
        for key, (label, color) in _THEME_COLORS.items():
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.setCheckable(True)
            button.setFixedSize(72, 32)
            button.setCursor(Qt.PointingHandCursor)
            # 与「底色」栏一致：自绘实心圆 + 1px 描边，浅色主题下也看得清轮廓
            button.setIcon(self._accent_swatch_icon(color))
            button.setIconSize(QSize(12, 12))
            self._color_group.addButton(button)
            button.clicked.connect(lambda _, value=key: self._on_color_selected(value))
            self._color_buttons[key] = button
            color_row.addWidget(button)

        self._custom_value = settings_store.get_custom_theme_color()
        if self._pending_color.startswith("#"):
            self._custom_value = self._pending_color
        custom_label = QLabel("自定义")
        custom_label.setStyleSheet("background: transparent;")
        color_row.addWidget(custom_label)
        self._custom_label = custom_label
        self._custom_swatch = QPushButton()
        self._custom_swatch.setFixedSize(20, 20)
        self._custom_swatch.setAutoDefault(False)
        self._custom_swatch.setCursor(Qt.PointingHandCursor)
        self._custom_swatch.clicked.connect(self._open_color_picker)
        color_row.addWidget(self._custom_swatch)
        self._custom_edit = QLineEdit(self._custom_value)
        self._custom_edit.setFixedSize(100, 30)
        self._custom_edit.setMaxLength(7)
        self._custom_edit.setPlaceholderText("#333333")
        self._custom_edit.setAccessibleName("自定义主题色 HEX 色值")
        self._custom_edit.installEventFilter(self)
        self._custom_edit.textChanged.connect(self._on_custom_text_changed)
        self._custom_edit.textEdited.connect(self._preview_custom_color)
        self._custom_edit.returnPressed.connect(self._commit_custom_color)
        # 十六进制输入框按需求隐藏（保留控件与逻辑，仅不显示）
        self._custom_edit.setVisible(False)
        color_row.addWidget(self._custom_edit)
        self._color_picker = None
        # 初始化色槽外观（否则首次打开是空白方块，与底色栏不一致）
        self._on_custom_text_changed(self._custom_edit.text())

    def _build_bg_row(self) -> QWidget:
        """底色行（与明暗同一栏）：预设底色 + 自定义色块 + HEX 输入。"""
        bg_wrap = QWidget()
        bg_row = QHBoxLayout(bg_wrap)
        bg_row.setContentsMargins(0, 0, 0, 0)
        bg_row.setSpacing(8)
        bg_tag = QLabel("底色")
        bg_tag.setStyleSheet(
            f"background: transparent; color: {SiColors.TEXT_SECONDARY}; font-size: 8pt;")
        # 需求：删除「底色」二字（控件保留但不显示）
        bg_tag.setVisible(False)
        bg_row.addWidget(bg_tag)
        bg_row.addStretch(1)
        self._original_bg = board_store.get_bg()
        self._pending_bg = self._original_bg
        self._bg_group = QButtonGroup(self)
        self._bg_buttons = {}
        # (值, 名称, 色点, 适用明暗) 跟随主题不锁明暗；浅底只配浅色，深底只配深色
        _bg_presets = (
            (None, "跟随主题", None, "any"),
            ("#F5F2EC", "米白", "#F5F2EC", "light"),
            ("#20242A", "深灰", "#20242A", "dark"),
            ("#DDE9E3", "青瓷", "#DDE9E3", "light"),
            ("#F1E7D8", "暖沙", "#F1E7D8", "light"),
        )
        for key, label, swatch, _kind in _bg_presets:
            chip = QPushButton(label)
            chip.setAutoDefault(False)
            chip.setCheckable(True)
            # 统一 84×30：「跟随主题」4 字 + 无图标时也不再被裁切，
            # 与「主题色」一行宽度协调。
            chip.setFixedSize(72, 32)
            chip.setCursor(Qt.PointingHandCursor)
            # 自绘 12px 色点：实底 + 1px 深色描边，浅色底也看得清；
            # 「跟随主题」不带色点（它没有固定底色，图标反而挤占文字）。
            if swatch:
                chip.setIcon(self._bg_swatch_icon(swatch))
            chip.setIconSize(QSize(12, 12))
            self._bg_group.addButton(chip)
            chip.clicked.connect(lambda _=False, v=key: self._on_bg_selected(v))
            chip.setProperty("bgKind", _kind)
            self._bg_buttons[key] = chip
            bg_row.addWidget(chip)
        _bg_custom_label = QLabel("自定义")
        _bg_custom_label.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        bg_row.addWidget(_bg_custom_label)
        # 与「主题色」行一致：标签 + 可点色块 + HEX 输入框
        self._bg_swatch = QPushButton()
        self._bg_swatch.setFixedSize(20, 20)
        self._bg_swatch.setAutoDefault(False)
        self._bg_swatch.setCursor(Qt.PointingHandCursor)
        self._bg_swatch.clicked.connect(self._open_bg_picker)
        bg_row.addWidget(self._bg_swatch)
        self._bg_edit = QLineEdit("" if not self._pending_bg else self._pending_bg.upper())
        self._bg_edit.setFixedSize(100, 30)
        self._bg_edit.setMaxLength(7)
        self._bg_edit.setPlaceholderText("#RRGGBB")
        self._bg_edit.setAccessibleName("自定义背景颜色 HEX 色值")
        self._bg_edit.textEdited.connect(self._on_bg_text_edited)
        self._bg_edit.returnPressed.connect(self._commit_bg_edit)
        self._bg_edit.setVisible(False)
        bg_row.addWidget(self._bg_edit)
        return bg_wrap

    def _build_density_section(self) -> None:
        """主界面分布（设备卡片密度：紧凑/标准/宽松）。

        卡片尺寸固定为三档，点击档位即实时预览生效（与主题色一致），
        取消时由 done() 还原；只有离开初始档位才置 _density_changed。
        """
        self._density_item, self._density_label, self._density_desc, density_row = \
            self._make_item(
                "主界面分布",
                "调整主界面设备卡片的间距与大小，切换后立即生效")
        self._density_changed = False
        self._original_density = settings_store.get_device_card_density()
        self._pending_density = self._original_density
        # 与「主题色/外观颜色」行同款布局：行首弹性空间，选项整体右对齐，
        # 尾端与其他设置项的开关/下拉对齐在同一右缘。
        density_row.addStretch(1)
        # 与主题色/外观颜色行的 chip 间距一致（8px），观感统一
        density_row.setSpacing(8)
        self._density_chips = {}
        for key, label in (
            ("compact", "紧凑"),
            ("standard", "标准"),
            ("spacious", "宽松"),
        ):
            chip = QPushButton(label)
            chip.setAutoDefault(False)
            chip.setCheckable(True)
            chip.setFixedSize(72, 32)
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, v=key: self._on_density_selected(v))
            self._density_chips[key] = chip
            density_row.addWidget(chip)
        self._refresh_density_chips()
        self._apply_density_chip_style()

    def _build_scale_section(self) -> None:
        """界面缩放比例（高 DPI 屏幕微调；更改后重启生效）。"""
        self._scale_item, self._scale_label, self._scale_desc, scale_row = self._make_item(
            "界面缩放比例",
            "100% 跟随 Windows 系统缩放，不额外放大。可调整界面整体元素大小，适用于高 DPI 屏幕使用"
            "较高系统缩放时觉得界面偏大的情况；可从下拉选档位或直接键入任意"
            "百分比，更改后需重启应用生效")
        self._original_ui_scale = settings_store.get_ui_scale()
        self._pending_ui_scale = self._original_ui_scale
        # 可编辑下拉：预设档位 + 直接键入任意百分比（无级调整，50-200）
        scale_labels = [f"{round(s * 100):d}%" for s in sorted(settings_store.UI_SCALES)]
        # 用 :g 保留小数（重启后回显 137.5% 而非 round 取整的 138%）
        current_pct = f"{self._pending_ui_scale * 100:g}%"
        self._scale_combo = themed_combo(scale_labels, current=current_pct, editable=True)
        # 输入校验：不设 validator——任何 validator 都会在校验中间态时
        # 干扰增量输入（QDoubleValidator 范围校验拒绝"1"、"12"这类中间值，
        # 正是「打字没反应」的根因）。输入完全自由，非法值在提交时
        # _on_scale_edited 用 float() 解析并回显兜底。
        # 聚焦自动全选已由 themed_combo 内部 _SelectAllLineEdit 处理。
        # 回车/失焦提交解析；选档位用 activated（仅用户从弹出列表点选时
        # 触发，不会因输入过程中 currentText 变化而误触发覆盖输入）
        self._scale_combo.lineEdit().returnPressed.connect(self._on_scale_edited)
        self._scale_combo.lineEdit().editingFinished.connect(self._on_scale_edited)
        self._scale_combo.activated.connect(self._on_scale_selected)
        scale_row.addWidget(self._scale_combo)

    def _build_fab_section(self) -> None:
        """小爱同学悬浮对话按钮。"""
        self._has_speaker = any(is_speaker(d) and d.online for d in self._devices)
        self._fab_item, self._fab_label, self._fab_desc, fab_row = self._make_item(
            "小爱同学悬浮对话按钮",
            "启用位于主界面右下角的小爱同学对话悬浮按钮（需设备里有小爱音箱）")
        self._voice_fab_toggle = themed_switch()
        self._voice_fab_toggle.setChecked(settings_store.get_voice_fab_enabled())
        _sync_switch(self._voice_fab_toggle)
        fab_row.addWidget(self._voice_fab_toggle)

    def _on_density_selected(self, key: str) -> None:
        # 实时预览：与主题色一致，点击档位立即生效；取消时由 done()
        # 还原。主窗口存在时经 preview_density 落档位并复用现有卡片
        # 重排；无主窗口（offscreen 测试）时保持旧的直接写 store 行为。
        self._pending_density = key
        self._refresh_density_chips()
        win = self.parent()
        if hasattr(win, "preview_density"):
            win.preview_density(key)
        else:
            current = settings_store.get_device_card_density()
            if key != current:
                settings_store.set_device_card_density(key)
        self._density_changed = key != self._original_density

    def _apply_density_chip_style(self) -> None:
        """主界面分布与主题色/底色预设共用同一套 chip 样式，观感统一。"""
        for chip in self._density_chips.values():
            chip.setStyleSheet(
                f"QPushButton {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_SECONDARY};"
                f" border: 1px solid {_chip_border()}; border-radius: 8px; font-size: 8pt;"
                " padding: 0 10px; }"
                f"QPushButton:hover {{ border-color: {SiColors.ACCENT_BORDER}; }}"
                f"QPushButton:checked {{ background: {SiColors.ACCENT_SURFACE}; color: {SiColors.THEME_DIM};"
                f" border: 1px solid {SiColors.THEME}; font-weight: 600; }}")

    def _refresh_density_chips(self) -> None:
        current = getattr(self, "_pending_density", None) or \
            settings_store.get_device_card_density()
        for key, chip in self._density_chips.items():
            chip.setChecked(key == current)

    def _build_features_page(self) -> QScrollArea:
        """应用功能：开机自启动、默认指挥的音箱、系统托盘、托盘方式启动、隐藏无功能设备。"""
        # ── 开机自启动（写注册表 HKCU Run，默认关闭） ──
        self._autostart_item, self._autostart_label, self._autostart_desc, autostart_row = \
            self._make_item("开机自启动", "")
        self._autostart_toggle = themed_switch()
        # 自启动仅构建版支持：开发模式置灰并提示，保存时清理残留注册项
        self._autostart_supported = settings_store.autostart_supported()
        if self._autostart_supported:
            self._autostart_desc.setText(
                "开启后，Windows 登录时自动启动米家（可与「以系统托盘方式启动」搭配静默运行）")
            self._autostart_toggle.setChecked(settings_store.get_autostart())
        else:
            self._autostart_desc.setText(
                "仅构建版（build.ps1 产物 dist/MiHomeHub.exe）支持；当前为源码运行模式，"
                "保存设置时将清除残留的自启动注册项")
        _sync_switch(self._autostart_toggle)
        self._autostart_toggle.setEnabled(self._autostart_supported)
        autostart_row.addWidget(self._autostart_toggle)

        # ── 默认输出音箱（小爱指令发往哪台音箱） ──
        self._speaker_item, self._speaker_label, self._speaker_desc, speaker_row = self._make_item(
            "默认指挥的音箱",
            "小爱语音指令默认发往的音箱；选择「自动」时使用设备列表中第一个在线音箱")
        # 全部音箱（含离线，离线时运行中自动回退）；在线优先排序
        speakers = sorted(
            (d for d in self._devices if is_speaker(d)),
            key=lambda d: (0 if d.online else 1, d.name, d.did),
        )
        self._speaker_options: list[tuple[str, str]] = [
            ("", "自动（第一个在线音箱）"),
        ] + [(d.did, f"{d.name}（{d.room_name}）") for d in speakers]
        current_did = settings_store.get_default_speaker_did()
        cur_label = next(
            (label for did, label in self._speaker_options if did == current_did),
            self._speaker_options[0][1],
        )
        self._speaker_combo = themed_combo(
            [label for _, label in self._speaker_options], current=cur_label)
        # 音箱名含房间号可能较长：按最长选项文本自适应宽度
        # （字体度量 + 箭头/内边距余量），避免选项被裁切
        fm = self._speaker_combo.fontMetrics()
        option_labels = [label for _, label in self._speaker_options]
        text_w = max((fm.horizontalAdvance(t) for t in option_labels), default=120)
        self._speaker_combo.setFixedWidth(min(max(text_w + 48, 150), 300))
        speaker_row.addWidget(self._speaker_combo)

        # ── 带快捷操作面板的系统托盘 ──
        self._tray_item, self._tray_label, self._tray_desc, tray_row = self._make_item(
            "带快捷操作面板的系统托盘",
            "开启后，关闭主窗口时将最小化到系统托盘并启用托盘快捷操作面板")
        self._tray_toggle = themed_switch()
        self._tray_toggle.setChecked(settings_store.get_minimize_to_tray())
        _sync_switch(self._tray_toggle)
        tray_row.addWidget(self._tray_toggle)
        self._tray_toggle.toggled.connect(self._on_tray_toggled)

        # ── 以系统托盘方式启动（子设置，依赖父开关） ──
        self._start_min_item, self._start_min_label, self._start_min_desc, start_min_row = \
            self._make_item(
                "以系统托盘方式启动",
                "开启后，启动软件时将以系统托盘的方式静默启动，不唤出主界面（该功能需开启系统托盘功能可选）")
        self._start_min_toggle = themed_switch()
        self._start_min_toggle.setChecked(settings_store.get_start_minimized())
        _sync_switch(self._start_min_toggle)
        start_min_row.addWidget(self._start_min_toggle)

        # ── 隐藏无可控制功能的设备 ──
        self._hide_item, self._hide_label, self._hide_desc, hide_row = self._make_item(
            "隐藏无可控制功能的设备",
            "无公开功能规格或规格无属性的设备（如部分蓝牙类产品）将不在主页显示")
        self._hide_toggle = themed_switch()
        self._hide_toggle.setChecked(settings_store.get_hide_no_func_devices())
        _sync_switch(self._hide_toggle)
        hide_row.addWidget(self._hide_toggle)

        # ── 自动检测新版本 ──
        self._update_item, self._update_label, self._update_desc, update_row = self._make_item(
            "自动检测新版本",
            "开启时，会在每次启动应用时自动从 Github 仓库获取新版本信息，"
            "有则提示更新")
        self._update_toggle = themed_switch()
        self._update_toggle.setChecked(settings_store.get_check_update_enabled())
        _sync_switch(self._update_toggle)
        update_row.addWidget(self._update_toggle)

        return self._build_scroll([
            self._autostart_item, self._speaker_item, self._tray_item,
            self._start_min_item, self._hide_item, self._update_item,
        ])

    # ---------- 分类切换 ----------

    def _sync_tab_style(self) -> None:
        for index, btn in enumerate(self._tab_buttons):
            # siui 切换按钮的选中观感由 checked 状态自绘驱动
            if btn.isChecked() != (index == self._current_tab):
                btn.setChecked(index == self._current_tab)

    def _switch_tab(self, index: int) -> None:
        same = (index == self._current_tab)
        self._current_tab = index
        # 先纠正 checked：SiToggleButtonRefactor 可点击取消选中，
        # 反复点同一 tab 会让高亮丢失，这里无条件重新同步
        self._sync_tab_style()
        if same:
            return
        self._show_tab(index, animated=True)

    def _show_tab(self, index: int, animated: bool) -> None:
        """切页：直接替换后新页整体淡入（与主页房间切换同款观感）。"""
        pages = (self._appearance_scroll, self._features_scroll)
        for i, page in enumerate(pages):
            if i != index:
                page.hide()
        incoming = pages[index]
        # 清掉可能残留的旧效果，避免快速连续切换时叠在新一轮动画上
        incoming.setGraphicsEffect(None)
        incoming.show()
        if not animated:
            return
        effect = QGraphicsOpacityEffect(incoming)
        effect.setOpacity(0.0)
        incoming.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(_FADE_MS)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)

        def _cleanup() -> None:
            # 快速连续切换时旧动画的 finished 会迟到，只清理仍属
            # 自己的效果，避免误删新一轮动画的透明度效果
            if incoming.graphicsEffect() is effect:
                incoming.setGraphicsEffect(None)

        anim.finished.connect(_cleanup)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def _wire_board_page(self, page) -> None:
        """把卡片页的即时预览信号接到主窗口，与旧独立入口行为一致。"""
        parent = self.parent()
        mapping = {
            'content_changed': '_on_board_content_changed',
            'enable_changed': '_on_board_enable_changed',
            'opacity_changed': '_on_board_opacity_preview',
            'columns_changed': '_on_board_columns_preview',
            'background_changed': '_on_board_background_preview',
            'topmost_changed': '_on_board_topmost_preview',
            'locked_changed': '_on_board_lock_preview',
            'card_size_changed': '_on_board_card_size_preview',
            'radius_changed': '_on_board_radius_preview',
            'accent_changed': '_on_board_accent_preview',
            'snap_changed': '_on_board_snap_preview',
            'blur_changed': '_on_board_blur_preview',
            'bgimage_changed': '_on_board_bgimage_preview',
            'icon_size_changed': '_on_board_icon_size_preview',
        }
        for signal_name, method_name in mapping.items():
            signal = getattr(page, signal_name, None)
            method = getattr(parent, method_name, None)
            if signal is not None and callable(method):
                signal.connect(method)

    # ---------- 样式 ----------

    def _apply_styles(self) -> None:
        """主题相关内联样式：构造与 retheme 共用。"""
        panel_card = f"QFrame {{ background: {SiColors.CARD}; border-radius: 10px; }}"
        for item in (self._tray_item, self._start_min_item, self._fab_item,
                     self._theme_item, self._color_item, self._autostart_item,
                     self._speaker_item, self._hide_item, self._scale_item,
                     self._update_item, self._density_item):
            item.setStyleSheet(panel_card)
            # 高度按内容自适应（不固定）：长描述换行后行自然变高，
            # 不会被固定 64px 裁掉；短描述保持紧凑。QScrollArea 负责
            # 项数多/高缩放时的整体滚动。
            # 用 sizeHint 作为最小高度：卡片永不被纵向压缩，1px 描边
            # 与圆角不会被裁掉（此前最小高度 0，项多时首张卡上边框被切）。
            item.setSizePolicy(QSizePolicy.Policy.Preferred,
                               QSizePolicy.Policy.Minimum)
        self._title_label.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        for label in (self._tray_label, self._start_min_label, self._fab_label,
                      self._theme_label, self._color_label, self._custom_label, self._autostart_label,
                      self._speaker_label, self._hide_label, self._scale_label,
                      self._update_label, self._density_label):
            label.setStyleSheet(
                f"color: {SiColors.TEXT_PRIMARY}; background: transparent; font-size: 10pt;")
        for desc in (self._tray_desc, self._start_min_desc, self._fab_desc,
                     self._theme_desc, self._color_desc, self._autostart_desc,
                     self._speaker_desc, self._hide_desc, self._scale_desc,
                     self._update_desc, self._density_desc):
            desc.setStyleSheet(
                f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        if getattr(self, "_cancel_btn", None) is not None:
            self._cancel_btn.setStyleSheet(
                f"QPushButton {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_PRIMARY};"
                f" border: 1px solid {_chip_border()}; border-radius: 8px;"
                " padding: 7px 18px; font-weight: 500; }"
                f"QPushButton:hover {{ border-color: {SiColors.ACCENT_BORDER}; }}")
        self._done_btn.setStyleSheet(
            f"QPushButton {{ background: {SiColors.THEME}; border: none; border-radius: 8px; "
            f"padding: 7px 18px; color: {SiColors.ON_THEME_TEXT}; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {SiColors.THEME_HOVER}; }}")
        apply_combo_qss(self._theme_combo)
        self._color_group.setExclusive(False)
        for key, button in self._color_buttons.items():
            button.setChecked(key == self._pending_color or (key == "custom" and self._pending_color.startswith("#")))
            button.setStyleSheet(
                f"QPushButton {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_SECONDARY};"
                f" border: 1px solid {_chip_border()}; border-radius: 8px; font-size: 8pt; }}"
                f"QPushButton:hover {{ border-color: {SiColors.ACCENT_BORDER}; }}"
                f"QPushButton:checked {{ background: {SiColors.ACCENT_SURFACE}; color: {SiColors.THEME_DIM};"
                f" border: 1px solid {SiColors.THEME}; font-weight: 600; }}")
        self._color_group.setExclusive(True)
        self._apply_bg_chip_style()
        if getattr(self, "_density_chips", None):
            self._apply_density_chip_style()
        custom_border = SiColors.THEME if self._pending_color.startswith("#") else SiColors.LINE
        self._custom_label.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 8pt;")
        self._custom_edit.setStyleSheet(
            f"QLineEdit {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_PRIMARY};"
            f" border: 1px solid {custom_border}; border-radius: 7px; padding: 0 8px; font-size: 9pt;"
            f" selection-background-color: {SiColors.THEME}; selection-color: {SiColors.ON_THEME_TEXT}; }}"
            f"QLineEdit:focus {{ border-color: {SiColors.THEME}; }}"
            f"QLineEdit:disabled {{ color: {SiColors.TEXT_DISABLED}; }}")
        self._on_custom_text_changed(self._custom_edit.text())
        for switch in (self._voice_fab_toggle, self._autostart_toggle,
                       self._tray_toggle, self._start_min_toggle, self._hide_toggle, self._update_toggle):
            from PySide6.QtGui import QColor
            switch.style_data.background_color_starting = QColor(SiColors.THEME)
            switch.style_data.background_color_ending = QColor(SiColors.THEME)
            switch.style_data.thumb_color_checked = QColor(SiColors.SWITCH_THUMB)
            switch.update()
        self._theme_combo.set_arrow_color(SiColors.TEXT_SECONDARY)
        # 界面缩放下拉同样随主题刷新（遗漏曾致切主题后仍保持旧深色样式）
        apply_combo_qss(self._scale_combo, editable=True)
        self._scale_combo.set_arrow_color(SiColors.TEXT_SECONDARY)
        # 分类 tab 颜色随主题刷新（style_data 是构造期求值的内联色）
        for btn in self._tab_buttons:
            from PySide6.QtGui import QColor
            btn.style_data.button_color = QColor("#00" + SiColors.CARD[1:])
            btn.style_data.text_color = QColor(SiColors.TEXT_SECONDARY)
            btn.style_data.toggled_button_color = QColor(SiColors.ACCENT_SURFACE)
            btn.style_data.toggled_text_color = QColor(SiColors.THEME_DIM)
            btn.style_data.hover_color = QColor("#1a" + SiColors.THEME[1:])
            btn.style_data.idle_color = QColor("#00" + SiColors.THEME[1:])
            btn.style_data.click_color = QColor("#40" + SiColors.THEME[1:])
            btn.reloadStyleData()

    def _apply_autostart_state(self, supported: bool) -> None:
        """开发模式下灰置自启动行（开关透明度 + 文字变灰）。"""
        color = SiColors.TEXT_PRIMARY if supported else SiColors.TEXT_DISABLED
        desc_color = SiColors.TEXT_SECONDARY if supported else SiColors.TEXT_FAINT
        self._autostart_label.setStyleSheet(
            f"color: {color}; background: transparent; font-size: 10pt;")
        self._autostart_desc.setStyleSheet(
            f"color: {desc_color}; background: transparent; font-size: 8pt;")
        if supported:
            self._autostart_toggle.setGraphicsEffect(None)
        else:
            eff = QGraphicsOpacityEffect(self._autostart_toggle)
            eff.setOpacity(0.35)
            self._autostart_toggle.setGraphicsEffect(eff)
            self._autostart_toggle.setChecked(False)

    def retheme(self) -> None:
        """主题切换：重设面板底色、全部内联样式与联动灰置态。"""
        super().retheme()
        self._apply_styles()
        self._on_tray_toggled(self._tray_toggle.isChecked())
        self._apply_voice_fab_state(self._has_speaker)
        self._apply_speaker_state(self._has_speaker)
        self._apply_autostart_state(self._autostart_supported)

    def _on_theme_selected(self, text: str) -> None:
        """下拉选择即预览生效（宿主主窗口负责应用与重建）。"""
        mode = _THEME_LABEL_TO_MODE.get(text, "system")
        if mode == self._pending_mode:
            return
        self._pending_mode = mode
        # 明暗变化后重新校准底色可用性；当前底色不可用时回退「跟随主题」
        self._update_bg_availability()
        win = self.parent()
        if hasattr(win, "apply_theme_mode"):
            win.apply_theme_mode(mode)

    def _on_color_selected(self, color: str) -> None:
        if color == "custom":
            color = self._custom_value
        if color == self._pending_color:
            return
        self._pending_color = color
        win = self.parent()
        # 主题色整体联动走主窗口单次通道：apply_theme_color 内部
        # set_accent 应用一次全局 QSS，theme_changed 信号触发唯一一次
        # 结构重建。此前本函数自行 apply_theme 一遍、再调
        # win.apply_theme_color（内部又两遍）与 apply_app_bg（一遍），
        # 一次点击共五遍全量 QSS 重排 + 三遍网格重建，是切色延迟近
        # 2 秒的根因；收敛为单遍后点击即时换色。
        if hasattr(win, "apply_theme_color"):
            win.apply_theme_color(color)
        else:
            # 无主窗口（offscreen 测试）兜底：仍需落全局强调色供色块渲染
            try:
                from mihomehub.ui import si_theme, theme_service
                si_theme.set_accent(color)
                theme_service.apply_theme(self._effective_mode(), color)
            except Exception:
                pass
        # 不再调 apply_app_bg：底色 override 状态在 si_theme 中持久，
        # set_accent 的 apply_theme 已带底色重建一次，无需重复
        self.retheme()
        self._apply_bg_chip_style()
        self._refresh_bg_buttons()
        self._on_custom_text_changed(self._custom_edit.text())

    def _on_custom_text_changed(self, text: str) -> None:
        value = settings_store.normalize_theme_color(text)
        valid = bool(value and value.startswith("#"))
        swatch = value if valid else self._custom_value
        # 注意：必须带 QPushButton 选择器与花括号，否则 Qt 解析失败会
        # 静默忽略整条样式，色槽退化成默认灰色小方块（看着像一条黑线）。
        _custom_on = bool(self._pending_color and self._pending_color.startswith("#"))
        if _custom_on:
            # 选中环不能用强调色：选自定义色后全局强调色已变成自定义色
            # 本身，环色=填充色，环完全隐形（外观颜色栏填充的是底色所以
            # 看得见）。改用与填充色高对比的环色，保证任何自定义色都
            # 能看到选中标识。
            _bd = SiColors.THEME if _contrast(swatch, SiColors.THEME) >= 1.6 else (
                "#ffffff" if _luminance(swatch) < 0.45 else "#111111")
        else:
            _bd = SiColors.LINE
        _bw = 2 if _custom_on else 1
        self._custom_swatch.setStyleSheet(
            f"QPushButton {{ background: {swatch};"
            f" border: {_bw}px solid {_bd}; border-radius: 6px; }}")
        self._custom_swatch.setToolTip(f"点击打开取色色盘 · {swatch}")
        self._custom_edit.setToolTip("" if valid else "请输入完整的 #RRGGBB，例如 #333333")

    def _preview_custom_color(self, text: str) -> None:
        value = settings_store.normalize_theme_color(text)
        if value and value.startswith("#"):
            self._custom_value = value
            self._on_color_selected(value)

    def _open_color_picker(self) -> None:
        """简洁中文取色面板（替代系统 QColorDialog）。"""
        from mihomehub.ui.color_picker_dialog import CompactColorDialog
        picker = CompactColorDialog("自定义主题色", self._custom_value, self)
        if picker.exec() == QDialog.DialogCode.Accepted:
            self._custom_edit.setText(picker.selected_color().upper())
            self._commit_custom_color()

    def _commit_custom_color(self) -> bool:
        value = settings_store.normalize_theme_color(self._custom_edit.text())
        if not value or not value.startswith("#"):
            self._custom_edit.setFocus()
            return False
        self._custom_value = value
        self._custom_edit.setText(value)
        self._on_color_selected(value)
        return True

    # ---------- 背景颜色 ----------

    def _refresh_bg_buttons(self) -> None:
        current = (self._pending_bg or "").lower()
        # 独占 QButtonGroup 下无法直接把全部按钮取消选中，必须先临时关闭
        # 互斥，否则选「自定义」时旧预设仍保留选中框。
        self._bg_group.setExclusive(False)
        for key, chip in self._bg_buttons.items():
            chip.setChecked((key is None and not current)
                            or (key is not None and key.lower() == current))
        self._bg_group.setExclusive(True)
        self._apply_bg_chip_style()
        self._bg_edit.setText("" if not self._pending_bg else self._pending_bg.upper())

    def _open_bg_picker(self) -> None:
        """底色自定义色块：与「主题色」行的色块按钮同一交互。"""
        from mihomehub.ui.color_picker_dialog import CompactColorDialog
        picker = CompactColorDialog("自定义底色", self._pending_bg or "#F5F2EC", self)
        if picker.exec() == QDialog.DialogCode.Accepted:
            self._pending_bg = picker.selected_color().upper()
            self._refresh_bg_buttons()
            self._apply_bg_preview()

    def _apply_bg_chip_style(self) -> None:
        """背景预设与主题色预设共用同一套 chip 样式，避免两行观感不一。"""
        self._bg_group.setExclusive(False)
        for chip in self._bg_buttons.values():
            chip.setStyleSheet(
                f"QPushButton {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_SECONDARY};"
                f" border: 1px solid {_chip_border()}; border-radius: 8px; font-size: 8pt;"
                " padding: 0 10px; }"
                f"QPushButton:hover {{ border-color: {SiColors.ACCENT_BORDER}; }}"
                f"QPushButton:checked {{ background: {SiColors.ACCENT_SURFACE}; color: {SiColors.THEME_DIM};"
                f" border: 1px solid {SiColors.THEME}; font-weight: 600; }}")
        # 自定义色块与「主题色」行同款：实心色点，未设置时虚线空框
        swatch = getattr(self, "_bg_swatch", None)
        if swatch is not None:
            if self._pending_bg:
                _custom_on = self._pending_bg.upper() not in {
                    (k or "").upper() for k in self._bg_buttons if k}
                _bd = SiColors.THEME if _custom_on else _chip_border()
                _bw = 2 if _custom_on else 1
                swatch.setStyleSheet(
                    f"QPushButton {{ background: {self._pending_bg};"
                    f" border: {_bw}px solid {_bd}; border-radius: 6px; }}")
            else:
                swatch.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: 1px dashed {SiColors.LINE};"
                    " border-radius: 6px; }}")
        self._bg_group.setExclusive(True)

    def _update_bg_availability(self) -> None:
        """底色决定明暗后不再禁用任何预设：全部可选，直接按亮度推导模式。"""
        for chip in self._bg_buttons.values():
            chip.setEnabled(True)
            chip.setToolTip("")
        self._apply_bg_chip_style()
        return

    def _on_bg_selected(self, value) -> None:
        self._pending_bg = value
        self._refresh_bg_buttons()
        self._apply_bg_preview()

    def _on_bg_text_edited(self, text: str) -> None:
        value = text.strip()
        if value and not value.startswith("#"):
            value = "#" + value
        if len(value) == 7:
            color = QColor(value)
            if color.isValid():
                self._pending_bg = color.name()
                self._refresh_bg_buttons()
                self._apply_bg_preview()

    def _commit_bg_edit(self) -> bool:
        value = self._bg_edit.text().strip()
        if not value:
            self._pending_bg = None
            self._refresh_bg_buttons()
            self._apply_bg_preview()
            return True
        if not value.startswith("#"):
            value = "#" + value
        color = QColor(value)
        if not color.isValid():
            self._bg_edit.setFocus()
            return False
        self._pending_bg = color.name()
        self._refresh_bg_buttons()
        self._apply_bg_preview()
        return True

    def _apply_bg_preview(self) -> None:
        self._apply_dialog_backdrop()
        win = self.parent()
        if hasattr(win, "apply_app_bg"):
            win.apply_app_bg(self._pending_bg)
        if hasattr(win, "apply_theme_mode"):
            win.apply_theme_mode(self._effective_mode())

    def _effective_mode(self) -> str:
        """由底色亮度推导明暗：无底色→system；暗底→dark；亮底→light。"""
        bg = self._pending_bg
        if not bg:
            return "system"
        color = QColor(bg)
        if not color.isValid():
            return "system"
        lum = (0.2126 * color.red() + 0.7152 * color.green()
               + 0.0722 * color.blue()) / 255.0
        return "dark" if lum < 0.5 else "light"

    def _apply_dialog_backdrop(self) -> None:
        """让设置窗口本体的面板底色跟随所选底色，替代已删除的明暗栏。"""
        bg = self._pending_bg
        if not bg:
            self._panel.setStyleSheet(self._panel_qss())
            return
        color = QColor(bg)
        if not color.isValid():
            return
        lum = (0.2126 * color.red() + 0.7152 * color.green()
               + 0.0722 * color.blue()) / 255.0
        border = QColor("#000000")
        border.setAlpha(150)
        self._panel.setStyleSheet(
            f"QFrame#overlayPanel {{ background: {color.name()};"
            f" border: 1px solid {border.name(QColor.NameFormat.HexArgb)};"
            " border-radius: 16px; }}")

    def _bg_swatch_icon(self, swatch: str | None) -> QIcon:
        """底色色点图标：实色圆或「跟随系统」双色圆，12×12 带描边。"""
        size = 12
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.0, 1.0, size - 2.0, size - 2.0)
        if swatch:
            painter.setPen(QPen(QColor(0, 0, 0, 100), 1))
            painter.setBrush(QColor(swatch))
            painter.drawEllipse(rect)
        else:
            path = QPainterPath()
            path.addEllipse(rect)
            painter.setClipPath(path)
            painter.fillRect(0, 0, size // 2, size, QColor("#2B3038"))
            painter.fillRect(size // 2, 0, size, size, QColor("#F3F5F9"))
            painter.setClipping(False)
            painter.setPen(QPen(QColor(0, 0, 0, 100), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect)
        painter.end()
        return QIcon(pm)

    def _accent_swatch_icon(self, color: str) -> QIcon:
        """主题色色点：实心圆 + 1px 描边，和底色色点同一视觉语言。"""
        size = 12
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.0, 1.0, size - 2.0, size - 2.0)
        painter.setPen(QPen(QColor(0, 0, 0, 100), 1))
        painter.setBrush(QColor(color))
        painter.drawEllipse(rect)
        painter.end()
        return QIcon(pm)

    def _on_scale_selected(self, index: int) -> None:
        """用户从下拉点选预设档位（activated 信号）：更新值并回显。"""
        combo = self._scale_combo
        if index < 0 or index >= combo.count():
            return
        text = combo.itemText(index)
        try:
            value = float(text.strip().rstrip("%")) / 100.0
        except ValueError:
            return
        self._pending_ui_scale = value
        # blockSignals：避免 setCurrentText 再触发信号递归
        combo.blockSignals(True)
        combo.setCurrentText(self._scale_pct_text(value))
        combo.blockSignals(False)

    def _scale_pct_text(self, value: float) -> str:
        """缩放值(小数) → 百分比显示文本，保留小数但去尾零（137.5→137.5%, 1.0→100%）。"""
        return f"{value * 100:g}%"

    def _on_scale_edited(self) -> None:
        """键入完成后规范化显示：非法值回显、超范围钳制。"""
        combo = self._scale_combo
        raw = combo.currentText().strip().rstrip("%")
        if not raw:
            return
        try:
            value = float(raw) / 100.0
        except ValueError:
            # 非法输入回显当前值
            combo.blockSignals(True)
            combo.setCurrentText(self._scale_pct_text(self._pending_ui_scale))
            combo.blockSignals(False)
            return
        # 钳制到允许范围（设置页 50%-200%；超出按边界）
        low, high = settings_store._UI_SCALE_MIN, settings_store._UI_SCALE_MAX
        value = min(max(value, low), high)
        # 值未变（如回显规范化）直接返回，避免 setCurrentText 递归
        if abs(value - self._pending_ui_scale) < 1e-9 and \
                combo.currentText() == self._scale_pct_text(value):
            return
        self._pending_ui_scale = value
        # 回显规范化文本；blockSignals 避免 setCurrentText 再触发
        # _on_scale_selected 用舍入值覆盖刚保存的精确值（如 137.5→138）
        combo.blockSignals(True)
        combo.setCurrentText(self._scale_pct_text(value))
        combo.blockSignals(False)

    def _save_and_accept(self) -> None:
        if self._pending_color.startswith("#") and not self._commit_custom_color():
            return
        if self._bg_edit.text().strip() and not self._commit_bg_edit():
            return
        board_store.set_bg(self._pending_bg)
        settings_store.set_minimize_to_tray(self._tray_toggle.isChecked())
        # 子开关仅在父开关开启时有效，关闭时强制写入 False
        if self._tray_toggle.isChecked():
            settings_store.set_start_minimized(self._start_min_toggle.isChecked())
        else:
            settings_store.set_start_minimized(False)
        # 默认输出音箱：下拉文案反查 did；无音箱时被灰置为「自动」存空串
        idx = self._speaker_combo.currentIndex()
        if 0 <= idx < len(self._speaker_options):
            settings_store.set_default_speaker_did(self._speaker_options[idx][0])
        # 语音浮浮球仅在带设备上下文时落盘：设备列表为空（如启动早期
        # 打开设置）时 has_speaker 恒 False 会强制取消勾选，若照常
        # 落盘会把用户已开启的设置静默抹成关闭
        if self._devices:
            settings_store.set_voice_fab_enabled(self._voice_fab_toggle.isChecked())
        settings_store.set_hide_no_func_devices(self._hide_toggle.isChecked())
        settings_store.set_check_update_enabled(self._update_toggle.isChecked())
        settings_store.set_theme_mode(self._effective_mode())
        settings_store.set_theme_color(self._pending_color)
        settings_store.set_custom_theme_color(self._custom_value)
        # 密度：预览时已实时落盘（见 preview_density），此处按 pending
        # 显式兜底一次，覆盖「无主窗口预览路径」与取消后重开再保存
        settings_store.set_device_card_density(self._pending_density)
        # 界面缩放：记录是否变化，供保存后提示重启
        old_scale = self._original_ui_scale
        self._scale_changed = abs(self._pending_ui_scale - old_scale) >= 1e-6
        settings_store.set_ui_scale(self._pending_ui_scale)
        # 开机自启动写注册表：失败不阻断其余设置保存。
        # 开发模式开关已置灰为关，此处顺带清掉历史残留的无效注册项
        try:
            settings_store.set_autostart(self._autostart_toggle.isChecked())
        except OSError:
            pass
        self.accept()

    def done(self, result) -> None:  # noqa: N802
        if self._color_picker is not None:
            self._color_picker.hide()
        if result == QDialog.DialogCode.Rejected and self._pending_bg != self._original_bg:
            self._pending_bg = self._original_bg
            win = self.parent()
            if hasattr(win, "apply_app_bg"):
                win.apply_app_bg(self._original_bg)
        if result == QDialog.DialogCode.Rejected and self._pending_color != self._original_color:
            self._pending_color = self._original_color
            win = self.parent()
            if hasattr(win, "apply_theme_color"):
                win.apply_theme_color(self._original_color)
        # 取消时还原为打开前的密度档位（选择时已实时预览）
        if result == QDialog.DialogCode.Rejected and self._pending_density != self._original_density:
            self._pending_density = self._original_density
            settings_store.set_device_card_density(self._original_density)
            win = self.parent()
            if hasattr(win, "preview_density"):
                win.preview_density(self._original_density)
        # 取消时还原为打开前的主题（选择时已即时预览）
        if result == QDialog.DialogCode.Rejected and self._pending_mode != self._original_mode:
            self._pending_mode = self._original_mode
            win = self.parent()
            if hasattr(win, "apply_theme_mode"):
                win.apply_theme_mode(self._original_mode)
        super().done(result)

    def _apply_speaker_state(self, has_speaker: bool) -> None:
        """有在线音箱时可选择；无则灰置下拉并强制「自动」。"""
        self._speaker_combo.setEnabled(has_speaker)
        color = SiColors.TEXT_PRIMARY if has_speaker else SiColors.TEXT_DISABLED
        desc_color = SiColors.TEXT_SECONDARY if has_speaker else SiColors.TEXT_FAINT
        self._speaker_label.setStyleSheet(
            f"color: {color}; background: transparent; font-size: 10pt;")
        self._speaker_desc.setStyleSheet(
            f"color: {desc_color}; background: transparent; font-size: 8pt;")
        if has_speaker:
            self._speaker_combo.setGraphicsEffect(None)
        else:
            eff = QGraphicsOpacityEffect(self._speaker_combo)
            eff.setOpacity(0.35)
            self._speaker_combo.setGraphicsEffect(eff)
            self._speaker_combo.setCurrentIndex(0)

    def _apply_voice_fab_state(self, has_speaker: bool) -> None:
        """有音箱时可交互，无音箱时灰置且强制关闭。"""
        self._voice_fab_toggle.setEnabled(has_speaker)
        label_color = SiColors.TEXT_PRIMARY if has_speaker else SiColors.TEXT_DISABLED
        desc_color = SiColors.TEXT_SECONDARY if has_speaker else SiColors.TEXT_FAINT
        self._fab_label.setStyleSheet(
            f"color: {label_color}; background: transparent; font-size: 10pt;")
        self._fab_desc.setStyleSheet(
            f"color: {desc_color}; background: transparent; font-size: 8pt;")
        if has_speaker:
            self._voice_fab_toggle.setGraphicsEffect(None)
        else:
            eff = QGraphicsOpacityEffect(self._voice_fab_toggle)
            eff.setOpacity(0.35)
            self._voice_fab_toggle.setGraphicsEffect(eff)
            self._voice_fab_toggle.setChecked(False)

    def _on_tray_toggled(self, enabled: bool) -> None:
        """父开关变化时启用/禁用子设置项。"""
        self._start_min_toggle.setEnabled(enabled)
        label_color = SiColors.TEXT_PRIMARY if enabled else SiColors.TEXT_DISABLED
        desc_color = SiColors.TEXT_SECONDARY if enabled else SiColors.TEXT_FAINT
        self._start_min_label.setStyleSheet(
            f"color: {label_color}; background: transparent; font-size: 10pt;")
        self._start_min_desc.setStyleSheet(
            f"color: {desc_color}; background: transparent; font-size: 8pt;")
        # SiSwitchRefactor 自绘不响应 setEnabled，用透明度灰化开关
        if enabled:
            self._start_min_toggle.setGraphicsEffect(None)
        else:
            eff = QGraphicsOpacityEffect(self._start_min_toggle)
            eff.setOpacity(0.35)
            self._start_min_toggle.setGraphicsEffect(eff)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._fill_parent_window():
            # 主界面可见：覆盖主窗口，遮罩只遮住主窗口区域
            self.raise_()
            self._fade_in()
            return
        # 托盘触发且主窗口隐藏：铺满可用屏幕，面板可在整个屏幕内拖动
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.availableGeometry())
        self.raise_()
        self._fade_in()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 遮罩层铺满整个窗口
        self._place_overlay()
        # 面板居中放置
        pw, ph = self._panel.width(), self._panel.height()
        x = (self.width() - pw) // 2
        y = (self.height() - ph) // 2
        self._panel.move(x, y)

    # ---------- 拖拽 ----------

    # 设置窗口按需求固定位置，不允许拖动
    _window_draggable = False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._header_drag_pos = None
        super().mousePressEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "_custom_edit", None) and event.type() == QEvent.Type.MouseButtonPress:
            self._commit_custom_color()
        # _title_bar 在 __init__ 后段才创建，早期事件可能先到（此前会在
        # 测试/启动阶段抛 AttributeError，被上层吞掉或直接崩）。
        if obj is getattr(self, "_title_bar", None) and event.type() in (
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease
        ):
            if event.type() == QEvent.Type.MouseButtonPress:
                if self._window_draggable and event.button() == Qt.MouseButton.LeftButton:
                    # 拖拽移动面板（非整个对话框），对话框铺满屏幕不动
                    self._header_drag_pos = event.globalPosition().toPoint() - self._panel.pos()
                return True
            if event.type() == QEvent.Type.MouseMove:
                if (self._window_draggable and self._header_drag_pos is not None
                        and event.buttons() & Qt.MouseButton.LeftButton):
                    self._panel.move(event.globalPosition().toPoint() - self._header_drag_pos)
                    # 面板移动后同步遮罩几何并整体重绘，否则旧遮罩/投影缓存
                    # 会留在原处，看起来像「阴影没跟着窗口一起移动」。
                    self._sync_overlay_geometry()
                    self._panel.update()
                    self.update()
                return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                self._header_drag_pos = None
                return True
        return super().eventFilter(obj, event)
