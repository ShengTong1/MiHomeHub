# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""卡片外显属性选择对话框。

默认只显示温度和湿度，插座这类设备更关心功率。这里把设备上所有可读
的数值属性列出来，让用户挑最多两项显示在卡片副标题上。
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from mihomehub.core.service import is_color_metric
from mihomehub.core import spec_zh
from mihomehub.core.spec_zh import PROPERTY_ZH
from mihomehub.ui.check_box import SiCheckBox
from mihomehub.ui.overlay_dialog import OverlayDialog
from mihomehub.ui.si_theme import (
    SiColors,
    primary_button_qss,
    secondary_button_qss,
)

_PANEL_W = 380
_MAX_PICK = 2
# 参与外显的属性类型：布尔与字符串没法当数值展示
_NUMERIC_TYPES = ("int", "uint", "float")


class MetricsPickDialog(OverlayDialog):
    PANEL_TONE = 1
    # 这是一个轻量小面板：不要四周投影，避免圆角外露出一圈灰边。
    PANEL_SHADOW = False
    """返回选中的属性名列表；取消时 result 为 Rejected。"""

    def __init__(self, props, selected: list[str] | None, parent=None):
        # 外显选择是轻量级小面板，不铺全屏黑色遮罩；否则父窗口会被
        # rgba(0,0,0,140) 盖住，表现为一圈特别宽的黑色边框。
        super().__init__(parent, overlay=False)
        self.setWindowTitle("卡片外显")
        self._boxes: dict[str, SiCheckBox] = {}
        self._prop_info = {p.name: p for p in props}
        # selected 传 None 表示这台设备从未设置过，打开时按默认温湿度
        # 预勾；传空列表表示用户已明确选择不外显，保持全空。
        # _user_changed 用来区分"没碰过"和"主动改过"，没碰过就不写配置。
        self._saved = None if selected is None else list(selected)
        self._user_changed = False
        self._resetting = False
        # 恢复默认按钮按下后：勾选退回温湿度，同时标记要清掉自定义记录
        self._reset_to_default = False

        panel = self._panel
        panel.setFixedWidth(_PANEL_W)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        self._title = QLabel("卡片外显")
        lay.addWidget(self._title)

        self._hint = QLabel(f"选择在设备卡片上显示的值，最多 {_MAX_PICK} 项。")
        self._hint.setWordWrap(True)
        lay.addWidget(self._hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setFixedHeight(220)
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        box_lay = QVBoxLayout(host)
        box_lay.setContentsMargins(2, 2, 2, 2)
        box_lay.setSpacing(4)
        # 打包 RGB（color/rgb）虽然也是 uint，但它是 0xRRGGBB 的位图值，
        # 放到卡片上只会显示成「0」；外显选择里直接排除。
        # 只把“读数”类属性放进外显候选；渐变时长、延时、遥控器双击
        # 等属于配置项，放到卡片副标题上既看不懂也没有意义。
        _CONFIG_TOKENS = (
            "gradient", "delay", "focus", "rest", "recycle",
            "double-click", "duration", "-time", "-number", "default-",
        )
        # 枚举属性也允许外显（如灯的“模式”）：读取仍是整数，
        # 卡片上用 value-list 的描述显示，不会出现裸数字。
        numeric = [p for p in props
                   if p.readable and p.type in _NUMERIC_TYPES
                   and not is_color_metric(p.name)
                   and not any(token in p.name for token in _CONFIG_TOKENS)]
        # 候选少时不要留一大片空白：最多 220，按行数收紧。
        scroll.setFixedHeight(min(220, max(74, len(numeric) * 34 + 12)))
        initial = (self._default_names(numeric) if self._saved is None
                   else self._saved)
        for prop in numeric:
            # 用与卡片设置同款的自绘复选框：整个软件的勾选控件观感统一
            box = SiCheckBox(self._label_of(prop))
            box.setChecked(prop.name in initial)
            box.toggled.connect(self._on_toggle)
            box_lay.addWidget(box)
            self._boxes[prop.name] = box
        # 已保存但当前规格里找不到的属性（云端字段改名 / 详情未加载）也要
        # 显示出来，否则「已选 N 项」与列表可见项对不上，保存时静默丢项。
        for name in (self._saved or []):
            if name in self._boxes:
                continue
            label = PROPERTY_ZH.get(name) or name
            box = SiCheckBox(label)
            box.setChecked(True)
            box.toggled.connect(self._on_toggle)
            box_lay.addWidget(box)
            self._boxes[name] = box
            self._prop_info.setdefault(name, None)
        box_lay.addStretch(1)
        scroll.setWidget(host)
        lay.addWidget(scroll)

        if not numeric:
            self._hint.setText("这台设备没有可在卡片上显示的数值属性。")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._reset_btn = QPushButton("恢复默认")
        self._reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_btn.clicked.connect(self._reset)
        btn_row.addWidget(self._reset_btn)
        btn_row.addStretch(1)
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self._cancel_btn)
        self._ok_btn = QPushButton("确定")
        self._ok_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(self._ok_btn)
        lay.addLayout(btn_row)

        self._scroll = scroll
        self._refresh_hint()
        self._apply_styles()
        panel.adjustSize()
        # 在构造期就定死窗口尺寸，不能只依赖 showEvent：QDialog.exec()
        # 首次显示时 Qt 会按默认 900x640 建窗，再让 showEvent 改会闪一下，
        # 某些平台/主题下还会保持默认尺寸。
        panel_w, panel_h = panel.width(), panel.height()
        if panel_w <= 0 or panel_h <= 0:
            panel_w, panel_h = _PANEL_W, panel.sizeHint().height()
        self.setFixedSize(panel_w + 24, panel_h + 24)
        panel.setGeometry(12, 12, panel_w, panel_h)

    # ---------- 内容 ----------

    # 默认外显优先级：与 service._DEFAULT_PRIORITY 保持一致，
    # 打开对话框时勾中的就是卡片上实际显示的两项。
    _DEFAULT_ORDER = ("pm2.5-density", "hcho-density", "brightness",
                      "color-temperature", "power-consumption", "power",
                      "temperature", "relative-humidity", "humidity")

    @staticmethod
    def _default_names(props) -> list[str]:
        available = {p.name for p in props if p is not None}
        return [n for n in MetricsPickDialog._DEFAULT_ORDER if n in available][:2]

    @staticmethod
    def _label_of(prop) -> str:
        """属性展示名：优先中文描述，其次中文词表，最后才退回原始名。

        外显勾选面向普通用户，不应把 `brightness` 这类协议字段名
        直接摆在界面上；排查需要时看日志/规格即可。
        """
        label = spec_zh.translate_prop_desc(prop.name, prop.desc or "")
        return label or prop.name

    def _checked(self) -> list[str]:
        # 按属性在规格里的顺序输出，展示顺序稳定
        return [name for name in self._prop_info
                if self._boxes.get(name) is not None
                and self._boxes[name].isChecked()]

    def _on_toggle(self, checked: bool) -> None:
        self._user_changed = True
        if self._resetting:
            # 恢复默认是批量改选中态，中途会短暂超过上限，不该被回退
            return
        # 点过「恢复默认」之后又手动勾选：用户的新选择要覆盖恢复默认的语义，
        # 否则调用方会当成"恢复默认"把刚选的配置清掉
        self._reset_to_default = False
        if checked and len(self._checked()) > _MAX_PICK:
            # 超出上限时回退这次勾选，避免用户以为能选第三项
            sender = self.sender()
            if isinstance(sender, SiCheckBox):
                sender.setChecked(False)
            return
        self._refresh_hint()

    def _refresh_hint(self) -> None:
        chosen = len(self._checked())
        self._hint.setText(
            f"选择在设备卡片上显示的值，最多 {_MAX_PICK} 项（已选 {chosen} 项）。")

    def _reset(self) -> None:
        """恢复默认：退回温度 + 湿度，并清掉已保存的自定义选择。"""
        self._user_changed = True
        self._reset_to_default = True
        self._resetting = True
        defaults = self._default_names(list(self._prop_info.values()))
        for name, box in self._boxes.items():
            box.setChecked(name in defaults)
        self._resetting = False
        self._refresh_hint()

    # ---------- 结果 ----------

    def result_props(self) -> list[str]:
        """用户最终选中的属性列表，空列表表示不外显。"""
        return self._checked()

    def untouched_default(self) -> bool:
        """从未设置且用户也没改动：调用方应保持默认而不写配置。"""
        return self._saved is None and not self._user_changed

    def restored_default(self) -> bool:
        """用户点过「恢复默认」：调用方应删掉记录，回到默认温湿度。"""
        return self._reset_to_default

    # ---------- 样式 ----------

    def _apply_styles(self) -> None:
        self._title.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;"
            " font-size: 13pt; font-weight: 600;")
        self._hint.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent;"
            " font-size: 9pt;")
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: transparent; width: 6px; }"
            f"QScrollBar::handle:vertical {{ background: {SiColors.SCROLLBAR};"
            " border-radius: 3px; min-height: 30px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical"
            " { height: 0; }")
        for box in self._boxes.values():
            box.setStyleSheet("QCheckBox { background: transparent; }")
        for btn in (self._reset_btn, self._cancel_btn):
            btn.setStyleSheet(secondary_button_qss("6px 16px"))
        self._ok_btn.setStyleSheet(primary_button_qss("6px 18px"))

    def retheme(self) -> None:
        super().retheme()
        self._apply_styles()

    # ---------- 定位 ----------

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.setWindowOpacity(0.0)
        QTimer.singleShot(0, self._fill_and_place)

    def _fill_and_place(self) -> None:
        import shiboken6

        if not shiboken6.isValid(self) or self._closing:
            return
        self._center_on_parent()
        self._fade_in()

    def _center_on_parent(self) -> None:
        """窗口按内容收紧，并把面板摆到设备控制页的正中间。

        父控件就是设备控制页（WorkbenchPanel）。用父控件中心而不是主窗口
        中心定位，避免控制页左侧还有导航/标题栏时整体偏左上。
        """
        from PySide6.QtCore import QPoint

        panel = self._panel
        panel.adjustSize()
        pw = panel.width() if panel.width() > 0 else _PANEL_W
        ph = panel.height() if panel.height() > 0 else panel.sizeHint().height()
        self.setFixedSize(pw + 24, ph + 24)
        panel.setGeometry(12, 12, pw, ph)

        parent = self.parentWidget()
        if parent is None or not parent.isVisible():
            self._center_on_screen(self.width(), self.height())
            return
        anchor = parent.mapToGlobal(QPoint(0, 0))
        cx = anchor.x() + parent.width() // 2
        cy = anchor.y() + parent.height() // 2
        self.move(cx - self.width() // 2, cy - self.height() // 2)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_overlay()
        x = (self.width() - self._panel.width()) // 2
        y = (self.height() - self._panel.height()) // 2
        self._panel.move(max(0, x), max(0, y))
