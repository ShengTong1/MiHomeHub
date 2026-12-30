# SPDX-License-Identifier: GPL-3.0-or-later
"""把本地定时规则接到主窗口的串行控制队列和状态发布流程。"""

from dataclasses import replace
from datetime import datetime

import shiboken6
from PySide6.QtCore import QObject, QTimer, Signal

from mihomehub.core.device_controls import supports_card_power
from mihomehub.core.jobs import PRIORITY_CONTROL
from mihomehub.core.scheduler import Scheduler
from mihomehub.core.models import is_speaker
from mihomehub.ui.toast import Toast


class ScheduleController(QObject):
    changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.scheduler = Scheduler()
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.tick)
        self.write_failed = False

    def show_dialog(self):
        from .schedule_dialog import ScheduleDialog
        if not self.ready():
            Toast.info(self.window, "请登录并等待设备列表加载完成", 3500)
            return
        dialog = ScheduleDialog(self.scheduler, self.window._all_devices, self.window)
        self.changed.connect(dialog.refresh)
        dialog.exec()
        dialog.deleteLater()

    def start(self):
        if not self.timer.isActive():
            # 登录时 account_store 会切换当前账号的文件。
            self.scheduler = Scheduler()
        if self.scheduler.error:
            Toast.info(self.window, self.scheduler.error, 5000)
            return
        self.timer.start()
        self.tick()

    def ready(self):
        return (self.timer.isActive() and not self.window._account_transition
                and self.window._access_state() == "ready")

    def tick(self):
        if not self.ready():
            return
        now = datetime.now()
        try:
            due, missed = self.scheduler.tick(now)
        except OSError:
            if not self.write_failed:
                Toast.info(self.window, "定时记录保存失败，已暂停本次执行", 5000)
            self.write_failed = True
            return
        self.write_failed = False
        if due or missed:
            self.changed.emit()
        if missed:
            Toast.info(self.window, f"已错过 {len(missed)} 条定时任务，不补执行", 5000)
        for rule in due:
            self.dispatch(rule, now)

    def dispatch(self, rule, moment):
        window = self.window
        service = window._service
        device = next((d for d in window._all_devices if d.did == rule.did), None)

        def finish(status, message, state=None, submitted=False):
            if not shiboken6.isValid(window) or window._service is not service:
                return
            if submitted and any(d is device for d in window._all_devices):
                window._publish_power({rule.did: state})
                window._refresh_control_detail(rule.did)
            if self.scheduler.rules.get(rule.id) is rule:
                last = moment.date().isoformat() if submitted else rule.last_fired
                try:
                    self.scheduler.put(replace(rule, status=status, last_fired=last))
                except OSError:
                    message += "（结果保存失败）"
                self.changed.emit()
            Toast.info(window, f"定时 {rule.time} · {message}", 4500)

        if device is None or not supports_card_power(device):
            finish("设备不可用", "设备不存在或不支持开关")
            return
        if device.online is not True:
            finish("设备离线", f"「{device.name}」离线或状态未知")
            return

        def run():
            if (self.scheduler.rules.get(rule.id) is not rule
                    or window._service is not service or window._account_transition
                    or window._access_state() != "ready"
                    or not any(d is device for d in window._all_devices)
                    or not supports_card_power(device)):
                raise ValueError("任务、设备或账号已变化")
            if datetime.now().replace(second=0, microsecond=0) != moment.replace(second=0, microsecond=0):
                raise ValueError("已错过执行时间")
            if is_speaker(device) or device.online is not True:
                raise ValueError("该设备不可控制")
            expected = rule.action == "on"
            service.set_power_state(device.did, expected)
            label = "开启" if expected else "关闭"
            try:
                actual = service.power_state(device.did)
                if actual is not expected and device.online is True:
                    actual = service.power_state(device.did)
            except Exception:
                actual = None
            if actual is expected:
                return f"已确认「{device.name}」{label}", actual
            return f"已提交「{device.name}」{label}，状态尚未确认", None

        def done(result):
            message, state = result
            finish("已确认" if state is not None else "待确认", message, state, True)

        window._jobs.submit(run, on_success=done, priority=PRIORITY_CONTROL,
                            on_error=lambda err: finish("执行失败", f"「{device.name}」执行失败：{err}"))
