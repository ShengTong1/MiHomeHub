# SPDX-License-Identifier: GPL-3.0-or-later
"""本地定时管理与设备开关编辑。"""

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QStackedWidget,
    QTimeEdit, QVBoxLayout, QWidget,
)

from mihomehub.core.device_controls import supports_card_power
from mihomehub.core.scheduler import DAILY, WEEKDAYS, Rule
from .check_box import SiCheckBox
from .si_theme import SiColors, primary_button_qss, secondary_button_qss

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
    btn.setStyleSheet(primary_button_qss() if primary else secondary_button_qss())
    btn.clicked.connect(slot)
    return btn


class ScheduleDialog(QDialog):
    def __init__(self, scheduler, devices, parent=None):
        super().__init__(parent)
        self.scheduler = scheduler
        self.devices = {d.did: d for d in devices if supports_card_power(d)}
        self.setWindowTitle("定时任务")
        self.resize(560, 425)
        self.setMinimumWidth(500)
        self.setStyleSheet(f"""
            QDialog {{ background: {SiColors.DIALOG_BG_1}; }}
            QLabel, QCheckBox {{ color: {SiColors.TEXT_PRIMARY}; }}
            QLabel#hint {{ color: {SiColors.TEXT_SECONDARY}; }}
            QListWidget, QComboBox, QTimeEdit, QAbstractItemView {{
                color: {SiColors.TEXT_PRIMARY}; background: {SiColors.SURFACE};
                border: 1px solid {SiColors.LINE}; border-radius: 8px; padding: 6px;
                selection-background-color: {SiColors.ACCENT_SURFACE};
                selection-color: {SiColors.TEXT_PRIMARY};
            }}
            QLineEdit {{ color: {SiColors.TEXT_PRIMARY}; background: transparent; }}
            QListWidget::item {{ padding: 9px; border: 1px solid transparent; border-radius: 6px; }}
            QListWidget::item:selected {{
                background: {SiColors.ACCENT_SURFACE}; border-color: {SiColors.ACCENT_BORDER};
                color: {SiColors.TEXT_PRIMARY};
            }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        self.title = QLabel("定时任务")
        self.title.setStyleSheet("font-size: 18px; font-weight: 600")
        layout.addWidget(self.title)
        hint = QLabel("按电脑本地时间执行。请保持应用运行并登录，错过指定分钟不补执行。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self._build_list()
        self._build_form()
        self.refresh()

    def _build_list(self):
        page = QWidget()
        self.pages.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tasks = QListWidget()
        self.tasks.currentItemChanged.connect(self._selection)
        self.tasks.itemDoubleClicked.connect(lambda _: self.edit())
        layout.addWidget(self.tasks)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.toggle_btn = button("停用", self.toggle)
        self.edit_btn = button("编辑", self.edit)
        self.delete_btn = button("删除", self.delete)
        for btn in (self.toggle_btn, self.edit_btn, self.delete_btn):
            row.addWidget(btn)
        row.addStretch()
        self.add_btn = button("新建定时", self.add, True)
        row.addWidget(self.add_btn)

    def _build_form(self):
        page = QWidget()
        self.pages.addWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.setSpacing(12)
        layout.addLayout(form)
        self.device = QComboBox()
        self.device.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.device.setEditable(True)
        self.device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.device.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.device.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.device.lineEdit().setPlaceholderText("输入名称或房间，选择匹配的设备")
        for d in self.devices.values():
            label = f"{d.name} · {d.home_name} / {d.room_name} · {d.did}"
            if d.online is not True:
                label += "（离线或未知）"
            self.device.addItem(label, d.did)
        form.addRow("设备", self.device)
        self.action = QComboBox()
        self.action.addItem("打开", "on")
        self.action.addItem("关闭", "off")
        form.addRow("动作", self.action)
        self.time = QTimeEdit()
        self.time.setDisplayFormat("HH:mm")
        form.addRow("时间", self.time)
        self.repeat = QComboBox()
        self.repeat.addItems([*PRESETS, "自定义星期"])
        form.addRow("重复", self.repeat)
        self.custom = QWidget()
        row = QHBoxLayout(self.custom)
        row.setContentsMargins(0, 0, 0, 0)
        self.days = [SiCheckBox("周" + name) for name in WEEK]
        for box in self.days:
            row.addWidget(box)
        form.addRow(self.custom)
        self.repeat.currentTextChanged.connect(lambda label: self.custom.setVisible(label not in PRESETS))
        layout.addStretch()
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addStretch()
        row.addWidget(button("取消", self.cancel))
        self.save_btn = button("保存", self.save, True)
        row.addWidget(self.save_btn)

    def selected(self):
        item = self.tasks.currentItem()
        return self.scheduler.rules.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _selection(self):
        rule = self.selected()
        for btn in (self.toggle_btn, self.edit_btn, self.delete_btn):
            btn.setEnabled(rule is not None)
        self.toggle_btn.setText("停用" if rule and rule.enabled else "启用")

    def refresh(self):
        selected = self.selected()
        self.tasks.clear()
        current = 0
        for rule in sorted(self.scheduler.rules.values(), key=lambda r: r.time):
            d = self.devices.get(rule.did)
            name = f"{d.name} · {d.room_name}" if d else "设备不可用"
            action = "打开" if rule.action == "on" else "关闭"
            when = "下次 " + rule.next_date if rule.enabled else "已停用"
            status = f"   ·   {rule.status}" if rule.status else ""
            text = (f"{rule.time}    {action}   {name}（{rule.did[-6:]}）\n"
                    f"{cycle(rule.days)}   ·   {when}{status}")
            item = QListWidgetItem(text, self.tasks)
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, rule.id)
            if rule == selected:
                current = self.tasks.count() - 1
        self.tasks.setCurrentRow(current)
        self._selection()
        self.add_btn.setEnabled(bool(self.devices) and not self.scheduler.error)
        if self.pages.currentIndex() == 0:
            hint = "" if self.tasks.count() else "暂无任务，点击「新建定时」添加设备开关。"
            if not self.devices:
                hint = "没有支持开关的设备，请登录并刷新设备列表。"
            self.message.setText(self.scheduler.error or hint)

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
        self.message.setText("已到或已过的时间从下个符合条件的日期开始。停用的任务保存后仍需启用。")

    def save(self):
        index = self.device.currentIndex()
        if index < 0 or self.device.currentText() != self.device.itemText(index):
            self.message.setText("请从匹配列表中选择一台设备。")
            return
        days = PRESETS.get(self.repeat.currentText())
        if days is None:
            days = tuple(i for i, box in enumerate(self.days) if box.isChecked())
            if not days:
                self.message.setText("请至少选择一天。")
                return
        if self.editing and self.scheduler.rules.get(self.editing.id) is not self.editing:
            self.message.setText("任务状态已变化，请取消后重新编辑。")
            return
        rule = Rule.create(self.device.currentData(), self.time.time().toString("HH:mm"),
                           self.action.currentData(), days, previous=self.editing)
        self._commit(lambda: self.scheduler.put(rule), rule.id)

    def _commit(self, operation, select_id=None):
        try:
            operation()
        except OSError:
            self.message.setText("保存失败，请检查数据目录权限。")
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
