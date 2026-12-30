# SPDX-License-Identifier: GPL-3.0-or-later
"""定时任务全程使用隔离数据目录和假设备。"""

from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import Qt, QTime
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from mihomehub.core.scheduler import DAILY, WEEKDAYS, Rule, Scheduler
from mihomehub.ui.schedule_dialog import ScheduleDialog
from tests import availability_test

FRIDAY = datetime(2026, 12, 25, 23, 59)
SATURDAY = FRIDAY + timedelta(minutes=1)


@pytest.fixture
def scheduler():
    with TemporaryDirectory() as tmp:
        yield Scheduler(Path(tmp) / "schedules.json")


@pytest.mark.parametrize("days,first,second", [
    (DAILY, "2026-12-26", "2026-12-27"),
    (WEEKDAYS, "2026-12-28", "2026-12-29"),
    ((4, 6), "2026-12-27", "2027-01-01"),
    ((4,), "2027-01-01", "2027-01-08"),
])
def test_midnight_and_restart(scheduler, days, first, second):
    rule = Rule.create("lamp", "00:00", "on", days, now=FRIDAY)
    assert rule.next_date == first
    scheduler.put(rule)
    assert scheduler.tick(FRIDAY) == ([], [])
    now = datetime.fromisoformat(first) + timedelta(seconds=59)
    due, missed = Scheduler(scheduler.path).tick(now)
    assert not missed and len(due) == 1 and due[0].next_date == second
    assert Scheduler(scheduler.path).tick(now) == ([], [])


def test_once_and_rearm(scheduler):
    rule = Rule.create("lamp", "23:59", "off", (), now=FRIDAY)
    scheduler.put(rule)
    assert not scheduler.tick(FRIDAY)[0]
    due, missed = scheduler.tick(FRIDAY + timedelta(days=1))
    assert not missed and not due[0].enabled
    assert Scheduler(scheduler.path).tick(FRIDAY + timedelta(days=2)) == ([], [])
    scheduler.put(due[0].toggle(now=FRIDAY + timedelta(days=2)))
    assert scheduler.tick(FRIDAY + timedelta(days=3))[0]


@pytest.mark.parametrize("days", [(), DAILY, WEEKDAYS])
def test_missed_no_replay(scheduler, days):
    rule = Rule.create("lamp", "08:00", "on", days, now=FRIDAY)
    scheduler.put(rule)
    now = datetime(2026, 12, 29, 7)
    assert scheduler.tick(now) == ([], [rule])
    restored = Scheduler(scheduler.path)
    assert restored.tick(now) == ([], [])
    assert bool(restored.tick(now.replace(hour=8))[0]) == bool(days)


def test_v1_upgrade_and_disable(scheduler):
    raw = {"did": "lamp", "time": "0:0", "action": "off", "enabled": True}
    rules = [dict(raw, id="a", last_fired="2026-12-26"), dict(raw, id="b"),
             dict(raw, id="c", enabled=False)]
    scheduler.path.write_text(json.dumps({"version": 1, "rules": rules}), encoding="utf-8-sig")
    loaded = Scheduler(scheduler.path, SATURDAY.date())
    due, missed = loaded.tick(SATURDAY)
    assert not missed and [r.id for r in due] == ["b"]
    assert due[0].time == "00:00" and due[0].days == DAILY
    assert json.loads(scheduler.path.read_text())["version"] == 2
    assert Scheduler(scheduler.path).tick(SATURDAY) == ([], [])


@pytest.mark.parametrize("field,value", [
    ("action", "toggle"), ("time", "24:00"), ("days", [7]), ("enabled", "false"),
    ("did", ""), ("next_date", "invalid"),
])
def test_invalid_file_preserved(scheduler, field, value):
    rule = Rule.create("lamp", "00:00", "off", now=FRIDAY)
    scheduler.put(rule)
    data = json.loads(scheduler.path.read_text())
    data["rules"][0][field] = value
    payload = json.dumps(data)
    scheduler.path.write_text(payload)
    broken = Scheduler(scheduler.path)
    assert broken.error and not broken.rules
    with pytest.raises(OSError):
        broken.put(rule)
    assert scheduler.path.read_text() == payload


def test_duplicate_rule_ids_cannot_silently_overwrite_tasks(scheduler):
    scheduler.put(Rule.create("lamp", "00:00", "off", now=FRIDAY))
    data = json.loads(scheduler.path.read_text())
    data["rules"].append(dict(data["rules"][0], action="on"))
    payload = json.dumps(data)
    scheduler.path.write_text(payload)
    loaded = Scheduler(scheduler.path)
    assert loaded.error and loaded.tick(SATURDAY) == ([], [])
    assert scheduler.path.read_text() == payload


def test_no_command_if_cannot_record(scheduler):
    rule = Rule.create("lamp", "00:00", "on", now=FRIDAY)
    scheduler.put(rule)
    with patch("mihomehub.core._json_store.os.replace", side_effect=PermissionError):
        with pytest.raises(PermissionError):
            scheduler.tick(SATURDAY)
    assert scheduler.rules[rule.id] == rule


@pytest.fixture
def window():
    fixture = availability_test.AvailabilityTest()
    fixture.setUpClass()
    fixture.setUp()
    win = fixture.window
    win._logged_out = False
    win._all_devices = [fixture.light, fixture.speaker]
    win._board_host = Mock()
    win._tray.update_power_states = Mock()
    win._maybe_localize_names = Mock()
    with patch("mihomehub.ui.schedule_controller.Toast.info"), \
            patch("mihomehub.ui.schedule_controller.datetime") as clock:
        clock.now.return_value = SATURDAY
        try:
            yield win
        finally:
            win._board_host = None
            fixture.tearDown()
            fixture.doCleanups()


def queue(window, did="light"):
    controller = window._schedules
    rule = Rule.create(did, "00:00", "off", now=FRIDAY)
    controller.scheduler.put(rule)
    window._jobs.submit.reset_mock()
    controller.start()
    controller.tick()
    return rule.id


@pytest.mark.parametrize("readback,expected", [(False, False), (True, None), (None, None)])
def test_dispatch_and_publish(window, readback, expected):
    window._service.power_state.return_value = readback
    rid = queue(window)
    window._jobs.submit.assert_called_once()
    args, kwargs = window._jobs.submit.call_args
    kwargs["on_success"](args[0]())
    window._service.set_power_state.assert_called_once_with("light", False)
    assert window._known_power["light"] is expected
    window._board_host.apply_power_states.assert_called_once_with({"light": expected})
    window._tray.update_power_states.assert_called_once_with({"light": expected})
    scheduler = Scheduler(window._schedules.scheduler.path)
    assert scheduler.rules[rid].last_fired == "2026-12-26"
    assert scheduler.tick(SATURDAY) == ([], [])


@pytest.mark.parametrize("did", ["speaker", "missing", "light"])
def test_skip_uncontrollable(window, did):
    window._all_devices[0].online = False
    queue(window, did)
    window._jobs.submit.assert_not_called()
    window._service.set_power_state.assert_not_called()


@pytest.mark.parametrize("reason", ["disabled", "late", "failure", "logout"])
def test_queued_guards_and_failure(window, reason):
    rid = queue(window)
    scheduler = window._schedules.scheduler
    args, kwargs = window._jobs.submit.call_args
    if reason == "disabled":
        scheduler.put(scheduler.rules[rid].toggle())
    elif reason == "late":
        from mihomehub.ui import schedule_controller
        schedule_controller.datetime.now.return_value = SATURDAY + timedelta(minutes=1)
    elif reason == "logout":
        window._logged_out = True
    else:
        window._service.set_power_state.side_effect = RuntimeError("offline")
    with pytest.raises((RuntimeError, ValueError)) as exc:
        args[0]()
    kwargs["on_error"](exc.value)
    assert window._service.set_power_state.call_count == int(reason == "failure")
    window._board_host.apply_power_states.assert_not_called()
    restored = Scheduler(scheduler.path)
    assert not restored.rules[rid].last_fired and restored.tick(SATURDAY) == ([], [])


def test_manage_dialog(window):
    assert "定时任务" in [a.text() for a in window._more_menu.actions()]
    scheduler = window._schedules.scheduler
    dlg = ScheduleDialog(scheduler, window._all_devices, window)
    dlg.show()
    try:
        dlg.add_btn.click()
        assert dlg.device.count() == 1 and dlg.device.currentIndex() == -1
        dlg.device.setEditText("不存在")
        dlg.save_btn.click()
        assert not scheduler.rules
        dlg.device.setCurrentIndex(0)
        dlg.time.setTime(QTime(7, 31))
        dlg.repeat.setCurrentText("自定义星期")
        for i, box in enumerate(dlg.days):
            box.setChecked(i in (1, 3))
        dlg.save_btn.click()
        assert dlg.selected().days == (1, 3) and dlg.selected().time == "07:31"
        dlg.tasks.itemWidget(dlg.tasks.currentItem()).switch.click()
        assert not dlg.selected().enabled
        assert not Scheduler(scheduler.path).rules[dlg.selected().id].enabled
        from PySide6.QtWidgets import QMenu
        dlg.tasks.itemWidget(dlg.tasks.currentItem()).more.click()
        menu = QApplication.activePopupWidget()
        assert isinstance(menu, QMenu)
        assert [a.text() for a in menu.actions()] == ["启用", "编辑", "删除"]
        menu.actions()[1].trigger()
        menu.close()
        dlg.action.setCurrentIndex(1)
        dlg.save_btn.click()
        assert dlg.selected().action == "off" and not dlg.selected().enabled
        dlg.tasks.itemWidget(dlg.tasks.currentItem()).switch.click()
        assert dlg.selected().enabled
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dlg._context_menu(dlg.tasks.visualItemRect(dlg.tasks.currentItem()).center())
            menu = QApplication.activePopupWidget()
            assert menu.actions()[0].text() == "停用"
            menu.actions()[2].trigger()
            menu.close()
        assert not Scheduler(scheduler.path).rules
    finally:
        dlg.close()
        dlg.deleteLater()


@pytest.fixture
def editor(window):
    dlg = ScheduleDialog(window._schedules.scheduler, window._all_devices, window)
    dlg.show()
    dlg.add()
    QApplication.processEvents()
    try:
        yield dlg
    finally:
        dlg.close()
        dlg.deleteLater()


def test_schedule_editor_validation_and_escape(editor):
    editor.save()
    assert editor.message.isVisible() and editor.device.hasFocus()
    assert editor.message.parentWidget() is editor.device_card.parentWidget()
    editor.device.setCurrentIndex(0)
    assert editor.message.isHidden()
    editor.repeat.setCurrentText("自定义星期")
    for day in editor.days:
        day.setChecked(False)
    editor.save()
    assert editor.message.isVisible() and editor.days[0].hasFocus()
    assert not editor.scheduler.rules
    QTest.keyClick(editor.days[0], Qt.Key.Key_Space)
    assert editor.message.isHidden()
    QTest.keyClick(editor.days[0], Qt.Key.Key_Escape)
    assert editor.pages.currentIndex() == 0 and not editor.scheduler.rules


def test_schedule_editor_enable_and_return(editor):
    editor.device.setCurrentIndex(0)
    editor.repeat.setCurrentText("仅一次")
    editor.enabled.click()
    editor.save_btn.setFocus()
    QTest.keyClick(editor.save_btn, Qt.Key.Key_Return)
    saved = editor.selected()
    assert not saved.enabled and saved.days == ()
    editor.edit()
    assert not editor.enabled.isChecked()
    editor.enabled.click()
    editor.save()
    assert Scheduler(editor.scheduler.path).rules[saved.id].enabled
    editor.edit()
    editor.scheduler.put(editor.selected().toggle())
    editor.save()
    assert "状态已变化" in editor.message.text()
    assert not editor.selected().enabled


def test_schedule_editor_small_window(editor):
    editor.resize(540, 380)
    editor.repeat.setCurrentText("自定义星期")
    QApplication.processEvents()
    assert editor.scroll.verticalScrollBar().maximum() > 0
    assert editor.scroll.horizontalScrollBar().maximum() == 0
    assert editor.save_btn.isVisibleTo(editor)
    assert editor._panel.rect().contains(editor.save_btn.mapTo(editor._panel, editor.save_btn.rect().bottomRight()))


def test_account_switch_isolates_schedules(window):
    from mihomehub.core import account_store
    controller = window._schedules
    account_store.activate("alpha")
    rule = Rule.create("light", "08:00", "on", now=FRIDAY)
    controller.scheduler.put(rule)
    account_store.deactivate()
    account_store.activate("beta")
    controller.start()
    assert not controller.scheduler.rules and not controller.scheduler.error
    controller.timer.stop()
    account_store.deactivate()
    account_store.activate("alpha")
    controller.start()
    assert controller.scheduler.rules == {rule.id: rule}


def test_packaged_migration_does_not_overwrite(scheduler, monkeypatch):
    from mihomehub.core import _json_store
    root = scheduler.path.parent
    monkeypatch.setenv("LOCALAPPDATA", str(root))
    monkeypatch.setenv("MIHOMEHUB_DATA_DIR", str(root / "MiHomeHub"))
    monkeypatch.setattr(_json_store, "_KNOWN_FILES", ("schedules.json",))
    source = root / "MiHome-Windows" / "schedules.json"
    source.parent.mkdir()
    source.write_text('{"version":1,"rules":[]}')
    _json_store._migrate_legacy_files()
    dest = _json_store.data_dir() / "schedules.json"
    assert dest.read_bytes() == source.read_bytes()
    dest.write_text("existing")
    _json_store._migrate_legacy_files()
    assert dest.read_text() == "existing" and source.exists()


def test_schedule_rows_hide_did_toggle_target_and_rollback(window):
    scheduler = window._schedules.scheduler
    lamp = window._all_devices[0]
    lamp.did = "123456789"
    first, second = [Rule.create(lamp.did, t, "on") for t in ("06:30", "20:00")]
    scheduler.put(first)
    scheduler.put(second)
    dlg = ScheduleDialog(scheduler, window._all_devices, window)
    try:
        assert lamp.did not in dlg.device.itemText(0)
        assert lamp.did[-6:] not in dlg.tasks.item(1).toolTip()
        dlg.tasks.itemWidget(dlg.tasks.item(1)).switch.click()
        restored = Scheduler(scheduler.path)
        assert restored.rules[first.id].enabled and not restored.rules[second.id].enabled
        assert "已停用" in dlg.tasks.item(1).toolTip()
        with patch.object(scheduler, "put", side_effect=OSError):
            dlg.tasks.itemWidget(dlg.tasks.item(1)).switch.click()
        assert not dlg.tasks.itemWidget(dlg.tasks.item(1)).switch.isChecked()
        assert "保存失败" in dlg.message.text()
    finally:
        dlg.deleteLater()


def test_keyboard_current_row_is_not_a_selection(window):
    scheduler = window._schedules.scheduler
    for time in ("07:00", "18:00"):
        scheduler.put(Rule.create(window._all_devices[0].did, time, "on"))
    dlg = ScheduleDialog(scheduler, window._all_devices, window)
    try:
        dlg.show()
        dlg.tasks.setFocus()
        QApplication.processEvents()
        for key, expected in [(Qt.Key_Down, "18:00"), (Qt.Key_Up, "07:00")]:
            QTest.keyClick(dlg.tasks, key)
            assert dlg.selected().time == expected
            assert not dlg.tasks.selectedItems()
        QTest.keyClick(dlg.tasks, Qt.Key_Down)
        scheduler.put(dlg.selected().toggle())
        dlg.refresh()
        assert dlg.selected().time == "18:00"
        assert not dlg.selected().enabled
    finally:
        dlg.close()
        dlg.deleteLater()
