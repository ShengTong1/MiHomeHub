# SPDX-License-Identifier: GPL-3.0-or-later
"""本地定时管理与设备开关编辑。"""

from dataclasses import replace

import qtawesome as qta
from PySide6.QtCore import Qt, QTime, QSize
from PySide6.QtWidgets import (
    QAbstractSpinBox, QComboBox, QCompleter, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QTimeEdit, QVBoxLayout, QWidget,
)

from mihomehub.core.device_controls import supports_card_power
from mihomehub.core.scheduler import DAILY, WEEKDAYS, Rule
from .device_card import device_icon_name
from .overlay_dialog import OverlayDialog
from .si_theme import (
    SiColors, check_toggle_qss, primary_button_qss, secondary_button_qss,
    themed_combo, themed_switch,
)

WEEK = "一二三四五六日"
PRESETS = {"每天": DAILY, "工作日（周一至周五）": WEEKDAYS, "仅一次": ()}


def cycle(days):
    for label, preset in PRESETS.items():
        if days == preset:
            return label
    return "周" + "、".join(WEEK[i] for i in days)


def button(text, slot, primary=False):
    btn = QPushButton(text)
    btn.setAutoDefault(False)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    style = primary_button_qss if primary else secondary_button_qss
    btn.setStyleSheet(style("7px 18px") + f"QPushButton:focus {{ border: 1px solid {SiColors.THEME_DIM}; }}")
    btn.clicked.connect(slot)
    return btn


class _TimeEdit(QTimeEdit):
    def wheelEvent(self, event):
        # 和设置页下拉框一样，滚动表单时不修改值。
        event.ignore()


class ScheduleDialog(OverlayDialog):
    PANEL_TONE = 2

    def __init__(self, scheduler, devices, parent=None):
        super().__init__(parent)
        self.scheduler = scheduler
        self.devices = {d.did: d for d in devices if supports_card_power(d)}
        self.setWindowTitle("定时任务")
        self.setStyleSheet(f"""
            QLabel {{ color: {SiColors.TEXT_PRIMARY}; background: transparent; font-size: 10pt; }}
            QLabel#hint {{ color: {SiColors.TEXT_SECONDARY}; font-size: 8pt; }}
            QFrame#scheduleCard {{ background: {SiColors.CARD}; border-radius: 10px; }}
            QScrollArea, QWidget#formHost, QListWidget {{ background: transparent; border: none; }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {SiColors.SCROLLBAR}; border-radius: 3px; min-height: 30px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ height: 0; background: none; }}
            QListWidget {{ color: {SiColors.TEXT_PRIMARY}; outline: none; }}
            QListWidget::item {{ padding: 0; margin-bottom: 6px; background: {SiColors.CARD};
                                 border: 1px solid transparent; border-radius: 10px; }}
            QListWidget::item:hover {{ background: {SiColors.BTN_HOVER}; }}
            QTimeEdit {{ color: {SiColors.TEXT_PRIMARY}; background: {SiColors.SURFACE};
                border: 1px solid {SiColors.LINE}; border-radius: 8px; font-size: 11pt; }}
            QTimeEdit:focus, QComboBox:focus {{ border-color: {SiColors.THEME}; }}
            QTimeEdit QLineEdit {{ color: {SiColors.TEXT_PRIMARY}; background: transparent; }}
        """)
        layout = QVBoxLayout(self._panel)
        layout.setContentsMargins(20, 16, 20, 18)
        layout.setSpacing(12)
        header = QHBoxLayout()
        self.title = QLabel("定时任务")
        self.title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        header.addWidget(self.title, 1)
        close = self._make_close_button()
        close.setAutoDefault(False)
        close.setAccessibleName("关闭定时任务")
        header.addWidget(close)
        layout.addLayout(header)
        hint = QLabel("按电脑本地时间执行。请保持应用运行并登录，错过的任务不会补执行。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {SiColors.ERROR_TEXT}; font-size: 9pt;")
        layout.addWidget(self.message)
        self._build_list()
        self._build_form()
        self.refresh()
        (self.tasks if self.tasks.count() else self.add_btn).setFocus()

    def showEvent(self, event):
        if not self._fill_parent_window():
            self._center_on_screen(680, 600)
        super().showEvent(event)
        self._fade_in()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w, h = min(620, self.width() - 32), min(508, self.height() - 32)
        self._panel.setGeometry((self.width() - w) // 2, (self.height() - h) // 2, w, h)
        self._place_overlay()

    def keyPressEvent(self, event):
        if (not self.pages.currentIndex() and self.selected()
                and (event.key() == Qt.Key_Menu
                     or event.key() == Qt.Key_F10 and event.modifiers() & Qt.ShiftModifier)):
            item = self.tasks.currentItem()
            pos = self.tasks.visualItemRect(item).center()
            self._show_menu(item, self.tasks.viewport().mapToGlobal(pos))
        elif event.key() == Qt.Key.Key_Escape and self.pages.currentIndex():
            self.cancel()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            focus = self.focusWidget()
            if isinstance(focus, QPushButton):
                focus.click()
            elif self.pages.currentIndex():
                self.save()
            elif self.selected():
                self.edit()
        else:
            super().keyPressEvent(event)

    def _build_list(self):
        page = QWidget()
        self.pages.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tasks = QListWidget()
        # 当前行仍用于键盘导航和菜单定位，选中状态不参与绘制。
        self.tasks.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.tasks.setMouseTracking(True)
        self.tasks.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tasks.customContextMenuRequested.connect(self._context_menu)
        self.tasks.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tasks.itemDoubleClicked.connect(lambda _: self.edit())
        layout.addWidget(self.tasks)
        self.empty = QLabel()
        self.empty.setObjectName("hint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty, 1)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addStretch()
        self.add_btn = button("新建定时", self.add, True)
        row.addWidget(self.add_btn)

    def _card(self, title, description, control):
        card = QFrame()
        card.setObjectName("scheduleCard")
        card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        row = QHBoxLayout()
        layout.addLayout(row)
        labels = QVBoxLayout()
        labels.setSpacing(3)
        labels.addWidget(QLabel(title))
        hint = QLabel(description)
        hint.setObjectName("hint")
        labels.addWidget(hint)
        row.addLayout(labels, 1)
        control.setAccessibleName(title)
        row.addWidget(control, 2 if control is self.device else 0)
        self.body.addWidget(card)
        return layout

    def _build_form(self):
        page = QWidget()
        self.pages.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("formHost")
        self.body = QVBoxLayout(host)
        self.body.setContentsMargins(0, 0, 4, 0)
        self.body.setSpacing(8)
        self.scroll.setWidget(host)
        layout.addWidget(self.scroll)
        self.device = themed_combo([], editable=True)
        self.device.setMinimumWidth(180)
        self.device.setMaximumWidth(360)
        self.device.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.device.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.device.lineEdit().setPlaceholderText("搜索设备名称或房间")
        for d in self.devices.values():
            label = " · ".join(filter(None, (d.name, d.room_name)))
            if d.online is not True:
                label += "（离线或未知）"
            self.device.addItem(qta.icon(device_icon_name(d.model), color=SiColors.THEME_DIM), label, d.did)
        completer = QCompleter(self.device.model(), self.device)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.device.setCompleter(completer)
        self.device.activated.connect(lambda: self.device.lineEdit().setCursorPosition(0))
        completer.popup().setStyleSheet(f"""
            QListView {{ background: {SiColors.CARD}; color: {SiColors.TEXT_PRIMARY};
                border: 1px solid {SiColors.LINE}; selection-background-color: {SiColors.ACCENT_SURFACE};
                selection-color: {SiColors.TEXT_PRIMARY}; }}
            QListView::item {{ padding: 6px; }}
        """)
        self.device_card = self._card("设备", "仅显示支持开关的设备", self.device)
        self.action = themed_combo([])
        self.action.addItem("打开", "on")
        self.action.addItem("关闭", "off")
        self.action.setFixedWidth(176)
        self._card("执行动作", "到点后切换设备电源", self.action)

        self.time = _TimeEdit()
        self.time.setAccessibleName("执行时间")
        self.time.setDisplayFormat("HH:mm")
        self.time.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time.setFixedSize(96, 32)
        clock = QWidget()
        steps = QHBoxLayout(clock)
        steps.setContentsMargins(0, 0, 0, 0)
        steps.setSpacing(8)
        for delta, symbol, name in ((-1, "−", "减少一分钟"), (1, "+", "增加一分钟")):
            step = button(symbol, lambda _, n=delta: self.time.setTime(self.time.time().addSecs(n * 60)))
            step.setFixedSize(32, 32)
            step.setAutoRepeat(True)
            step.setAccessibleName(name)
            step.setToolTip(name)
            step.setStyleSheet(secondary_button_qss("0px", font_size="12pt"))
            steps.addWidget(step)
        steps.insertWidget(1, self.time)
        self._card("执行时间", "24 小时制，已过的时间顺延至下个执行日", clock)
        self.repeat = themed_combo([*PRESETS, "自定义星期"])
        self.repeat.setFixedWidth(176)
        self.repeat_card = self._card("重复", "选择执行频率或指定星期", self.repeat)
        self.custom = QWidget()
        row = QHBoxLayout(self.custom)
        row.setContentsMargins(0, 4, 0, 0)
        row.addStretch()
        self.days = []
        for name in WEEK:
            day = QPushButton(name)
            day.setAccessibleName("周" + name)
            day.setAutoDefault(False)
            day.setCheckable(True)
            day.setCursor(Qt.CursorShape.PointingHandCursor)
            day.setFixedSize(32, 32)
            day.setStyleSheet(check_toggle_qss(32) + f"QPushButton:focus {{ border: 2px solid {SiColors.THEME_DIM}; }}")
            self.days.append(day)
            row.addWidget(day)
        self.repeat_card.addWidget(self.custom)
        self.repeat.currentTextChanged.connect(lambda label: self.custom.setVisible(label not in PRESETS))
        self.enabled = themed_switch()
        self.enabled.setAutoDefault(False)
        self._card("启用定时", "关闭后保留任务，暂停执行", self.enabled)
        self.device.currentIndexChanged.connect(self._clear_field_error)
        self.repeat.currentIndexChanged.connect(self._clear_field_error)
        for day in self.days:
            day.toggled.connect(self._clear_field_error)
        self.body.addStretch()
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addStretch()
        row.addWidget(button("取消", self.cancel))
        self.save_btn = button("保存定时", self.save, True)
        row.addWidget(self.save_btn)

    def _clear_field_error(self):
        if self.message.parentWidget() is not self._panel:
            self._error("")

    def _error(self, text, control=None):
        target = self._panel.layout()
        if control is self.device:
            target = self.device_card
        elif control is not None:
            target = self.repeat_card
        if self.message.parentWidget() is not target.parentWidget():
            target.addWidget(self.message)
        self.message.setText(text)
        self.message.setVisible(bool(text))
        if control is not None:
            control.setFocus()
            self.scroll.ensureWidgetVisible(control)

    def selected(self):
        item = self.tasks.currentItem()
        return self.scheduler.rules.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _context_menu(self, pos):
        item = self.tasks.itemAt(pos)
        if item:
            self._show_menu(item, self.tasks.viewport().mapToGlobal(pos))

    def _show_menu(self, item, position):
        self.tasks.setCurrentItem(item)
        rule = self.selected()
        if not rule:
            return
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.setStyleSheet(
            f"QMenu {{ background: {SiColors.CARD}; color: {SiColors.TEXT_PRIMARY};"
            f" border: 1px solid {SiColors.LINE}; padding: 5px; }}"
            "QMenu::item { padding: 7px 22px; border-radius: 5px; }"
            f"QMenu::item:selected {{ background: {SiColors.ACCENT_SURFACE}; }}")
        for title, operation in (("停用" if rule.enabled else "启用", self.toggle),
                                 ("编辑", self.edit), ("删除", self.delete)):
            # 列表可能在菜单弹出后被定时器刷新，不能误操作新选中的任务。
            menu.addAction(title).triggered.connect(
                lambda _, op=operation: op() if self.selected() is rule else None)
        menu.popup(position)

    def _row(self, item, rule, device, text):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(14, 6, 14, 10)
        layout.setSpacing(10)
        color = SiColors.THEME_DIM if rule.enabled else SiColors.TEXT_MUTED
        if device:
            icon = QLabel()
            icon.setPixmap(qta.icon(device_icon_name(device.model), color=color).pixmap(22, 22))
            layout.addWidget(icon)
        labels = QVBoxLayout()
        labels.setSpacing(3)
        for i, line in enumerate(text.split("\n", 1)):
            label = QLabel(line)
            label.setTextFormat(Qt.PlainText)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            fg = (SiColors.TEXT_PRIMARY if not i else SiColors.TEXT_SECONDARY) if rule.enabled else color
            label.setStyleSheet(f"color: {fg}; font-size: {10 if not i else 9}pt;")
            labels.addWidget(label)
        layout.addLayout(labels, 1)
        more = button("⋯", lambda: self._show_menu(item, more.mapToGlobal(more.rect().bottomLeft())))
        more.setAccessibleName("定时任务菜单")
        more.setToolTip("编辑、删除或启停任务")
        more.setStyleSheet(secondary_button_qss("3px 9px"))
        layout.addWidget(more)
        switch = themed_switch()
        switch.setAutoDefault(False)
        switch.setAccessibleName("停用任务" if rule.enabled else "启用任务")
        switch.setChecked(rule.enabled)
        switch.setProgressImmediate(float(rule.enabled))

        def toggle_row():
            self.tasks.setCurrentItem(item)
            self.toggle()

        switch.clicked.connect(toggle_row)
        layout.addWidget(switch)
        row.switch = switch
        row.more = more
        item.setSizeHint(QSize(0, max(76, layout.sizeHint().height() + 8)))
        self.tasks.setItemWidget(item, row)

    def refresh(self):
        selected = self.tasks.currentItem()
        selected_id = selected.data(Qt.UserRole) if selected else None
        self.tasks.clear()
        current = 0
        for rule in sorted(self.scheduler.rules.values(), key=lambda r: r.time):
            d = self.devices.get(rule.did)
            name = " · ".join(filter(None, (d.name, d.room_name))) if d else "设备不可用"
            action = "打开" if rule.action == "on" else "关闭"
            when = "下次 " + rule.next_date if rule.enabled else "已停用"
            status = f"   ·   {rule.status}" if rule.status else ""
            text = (f"{rule.time}    {action}   {name}\n"
                    f"{cycle(rule.days)}   ·   {when}{status}")
            item = QListWidgetItem(self.tasks)
            item.setData(Qt.AccessibleTextRole, text)
            self._row(item, rule, d, text)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, rule.id)
            if rule.id == selected_id:
                current = self.tasks.count() - 1
        self.tasks.setCurrentRow(current)
        self.add_btn.setEnabled(bool(self.devices) and not self.scheduler.error)
        if self.pages.currentIndex() == 0:
            hint = "" if self.tasks.count() else "暂无任务，点击「新建定时」添加设备开关。"
            if not self.devices:
                hint = "没有支持开关的设备，请登录并刷新设备列表。"
            self.empty.setText(hint)
            self.empty.setVisible(not self.tasks.count())
            self.tasks.setVisible(bool(self.tasks.count()))
            self._error(self.scheduler.error)

    def toggle(self):
        rule = self.selected()
        if rule:
            self._commit(lambda: self.scheduler.put(rule.toggle()))

    def delete(self):
        rule = self.selected()
        if rule and QMessageBox.question(self, "删除定时", "确定删除所选定时任务？",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self._commit(lambda: self.scheduler.remove(rule.id))

    def add(self):
        self._open_form(None)

    def edit(self):
        if rule := self.selected():
            self._open_form(rule)

    def _open_form(self, rule):
        self.editing = rule
        self.title.setText("编辑定时" if rule else "新建定时")
        self.device.setCurrentIndex(self.device.findData(rule.did) if rule else -1)
        if self.device.currentIndex() < 0:
            self.device.clearEditText()
        self.action.setCurrentIndex(int(bool(rule and rule.action == "off")))
        self.time.setTime(QTime.fromString(rule.time, "HH:mm") if rule else QTime.currentTime().addSecs(300))
        days = rule.days if rule else DAILY
        label = cycle(days)
        self.repeat.setCurrentText(label if label in PRESETS else "自定义星期")
        self.custom.setVisible(label not in PRESETS)
        for i, box in enumerate(self.days):
            box.setChecked(i in days)
        self.pages.setCurrentIndex(1)
        self.enabled.setChecked(rule.enabled if rule else True)
        self.enabled.setProgressImmediate(float(self.enabled.isChecked()))
        self._error("")
        self.scroll.verticalScrollBar().setValue(0)
        if rule:
            self.device.lineEdit().setCursorPosition(0)
            self.action.setFocus()
        else:
            self.device.setFocus()

    def save(self):
        index = self.device.currentIndex()
        if index < 0 or self.device.currentText() != self.device.itemText(index):
            self._error("请从匹配列表中选择一台设备。", self.device)
            return
        days = PRESETS.get(self.repeat.currentText())
        if days is None:
            days = tuple(i for i, box in enumerate(self.days) if box.isChecked())
            if not days:
                self._error("请至少选择一天。", self.days[0])
                return
        if self.editing and self.scheduler.rules.get(self.editing.id) is not self.editing:
            self._error("任务状态已变化，请取消后重新编辑。")
            return
        rule = Rule.create(self.device.currentData(), self.time.time().toString("HH:mm"),
                           self.action.currentData(), days, previous=self.editing)
        rule = replace(rule, enabled=self.enabled.isChecked())
        self._commit(lambda: self.scheduler.put(rule), rule.id)

    def _commit(self, operation, select_id=None):
        try:
            operation()
        except OSError:
            if self.pages.currentIndex() == 0:
                self.refresh()
            self._error("保存失败，请检查数据目录权限。")
            return
        self.cancel()
        if select_id:
            for row in range(self.tasks.count()):
                if self.tasks.item(row).data(Qt.ItemDataRole.UserRole) == select_id:
                    self.tasks.setCurrentRow(row)
                    break

    def cancel(self):
        self.title.setText("定时任务")
        self.pages.setCurrentIndex(0)
        self.refresh()
        (self.tasks if self.tasks.count() else self.add_btn).setFocus()
