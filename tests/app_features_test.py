# SPDX-License-Identifier: GPL-3.0-or-later
"""应用功能页的持久化、延迟任务与托盘生命周期。"""
from unittest.mock import Mock, patch

import pytest
from PySide6.QtWidgets import QMessageBox, QSystemTrayIcon

from mihomehub.core import settings_store as store
from mihomehub.core import update_checker
from mihomehub.core.models import DeviceInfo
from mihomehub.ui import update_flow
from mihomehub.ui.settings_dialog import SettingsDialog
from tests import availability_test


@pytest.fixture
def window():
    fixture = availability_test.AvailabilityTest()
    fixture.setUpClass()
    fixture.setUp()
    try:
        yield fixture.window
    finally:
        fixture.tearDown()
        fixture.doCleanups()


def test_source_save_never_touches_run_and_resets_child(window):
    store.set_start_minimized(True)
    dialog = SettingsDialog(window)
    assert not dialog._autostart_toggle.isEnabled()
    dialog._tray_toggle.click()
    assert not hasattr(dialog, "_start_min_toggle")
    assert not hasattr(dialog, "_hide_toggle")
    assert not hasattr(dialog, "_update_toggle")
    assert not store.get_minimize_to_tray()
    with patch.object(store, 'set_autostart') as write:
        dialog._done_btn.click()
        write.assert_not_called()
    assert dialog._closing
    assert not store.get_minimize_to_tray()
    assert not store.get_start_minimized()
    assert not dialog._tray_toggle.isChecked()


def test_failed_save_stays_open_and_preserves_preferences(window):
    dialog = SettingsDialog(window)
    with patch('mihomehub.core._json_store.os.replace', side_effect=PermissionError), \
            patch.object(QMessageBox, 'warning') as warning:
        dialog._tray_toggle.click()
    assert dialog._tray_toggle.isChecked()
    warning.assert_called_once()
    assert not dialog._closing
    assert store.get_minimize_to_tray()


def test_run_write_error_is_visible_and_other_changes_survive(window):
    with patch.object(store, 'autostart_supported', return_value=True), \
            patch.object(store, 'get_autostart', return_value=False), \
            patch.object(store, 'set_autostart', side_effect=PermissionError) as write, \
            patch.object(QMessageBox, 'warning') as warning:
        dialog = SettingsDialog(window)
        dialog._autostart_toggle.click()
        dialog._voice_fab_toggle.click()
        dialog._done_btn.click()
    write.assert_called_once_with(True)
    warning.assert_called_once()
    assert not store.get_voice_fab_enabled()


def test_disable_tray_closes_popup_and_cancels_retheme_reopen(window):
    tray = window._tray
    tray.show_quick()
    assert tray.is_quick_visible()
    tray._pending_show = True
    tray.set_tray_visible(False)
    tray.set_metrics({})
    assert not tray.is_quick_visible()
    assert not tray.is_available()


def test_missing_tray_closes_instead_of_hiding_unreachable_window(window):
    window.show()
    with patch.object(QSystemTrayIcon, 'isSystemTrayAvailable', return_value=False), \
            patch('PySide6.QtWidgets.QApplication.quit') as quit_app:
        assert window.close()
        quit_app.assert_called_once()


def test_legacy_hidden_devices_and_updates_are_ignored(window):
    store._write_raw(dict(version=1, hide_no_func_devices=True, check_update_enabled=True))
    window._all_devices = [DeviceInfo("s", "音箱", "xiaomi.wifispeaker.a", "家", "客厅", True)]
    window._current_home, window._current_room = "家", "客厅"
    assert window._visible_devices() == window._all_devices
    assert not window._footer.version.isEnabled()
    assert not any("更新" in action.text() for action in window._more_menu.actions())
    with patch.object(update_checker.UpdateChecker, 'check') as check:
        window.start()
        check.assert_not_called()


def test_ignore_automatic_result_after_opt_out(window):
    window._on_update_available = Mock()
    with patch.object(update_checker.UpdateChecker, 'check', autospec=True) as start:
        update_flow.check_update(window, manual=False)
        checker = start.call_args.args[0]
        store.set_check_update_enabled(False)
        checker.check_finished.emit(update_checker.ReleaseInfo('v99.0.0', '', ''), None)
    window._on_update_available.assert_not_called()


def test_worker_can_finish_after_parent_destroyed(window):
    import shiboken6
    checker = update_checker.UpdateChecker(window)
    shiboken6.delete(checker)
    with patch.object(update_checker, 'fetch_latest_release', side_effect=TimeoutError):
        checker._run()


def test_string_false_never_enables_hidden_start_or_network_check(window):
    store._write_raw(dict(version=1, minimize_to_tray='false', start_minimized='false',
                          check_update_enabled='false', hide_no_func_devices='false'))
    assert not store.get_minimize_to_tray()
    assert not store.get_start_minimized()
    assert not store.get_check_update_enabled()
    assert "hide_no_func_devices" not in store._read_raw()


def test_tray_hover_filter_survives_tip_shutdown_and_releases_widget(window):
    import shiboken6
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QWidget
    from mihomehub.ui import floating_tip

    widget = QWidget(window._tray._quick)
    key = id(widget)
    floating_tip.install(widget, '旧提示')
    old = floating_tip._FILTERS[key]
    floating_tip.install(widget, '新提示')
    shiboken6.delete(old)
    current = floating_tip._FILTERS[key]
    current._tip = floating_tip.FloatingTip()
    shiboken6.delete(current._tip)
    assert not current.eventFilter(widget, QEvent(QEvent.Hide))
    shiboken6.delete(widget)
    assert key not in floating_tip._FILTERS


def test_speaker_preference_instant_switches_and_offline_fallback(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    store._write_raw({"version": 1})
    assert store.get_speaker_enabled()
    window._logged_out = window._load_active = window._reconnecting = False
    first, other = window._all_devices = [
        DeviceInfo(did, "小爱", "xiaomi.WiFiSpeaker.test", "家", room, True)
        for did, room in (("first", "客厅"), ("other", "书房"))]
    window._sync_access_ui()
    dialog = SettingsDialog(window, devices=window._all_devices)
    dialog._speaker_combo.setCurrentIndex(2)
    assert store.get_default_speaker_did() == "other"
    assert "书房" in dialog._speaker_combo.currentText()
    assert not window._voice_fab.isHidden()
    dialog._voice_fab_toggle.click()
    assert window._voice_fab.isHidden() and not store.get_voice_fab_enabled()
    dialog._voice_fab_toggle.click()
    quick = window._tray._quick
    for edit, expected in ((window._voice_fab._edit, "other"), (quick._voice_edit, "first")):
        window._jobs.reset_mock()
        window._service.reset_mock()
        edit.setText("原文  123！")
        QTest.keyClick(edit, Qt.Key_Return)
        window._jobs.submit.assert_called_once()
        job = window._jobs.submit.call_args
        job.kwargs["on_success"](job.args[0]())
        window._service.run_action.assert_called_once_with(
            expected, "execute-text-directive", _in=["原文  123！", 0])
        window._service.read_metrics.assert_not_called()
        other.online = False
    assert store.get_default_speaker_did() == ""
    first.online = False
    window._update_voice_fab()
    assert window._voice_fab.isHidden()
    dialog._speaker_toggle.click()
    assert not window._voice_fab.isHidden()
    dialog.reject()
    assert not store.get_speaker_enabled()


def test_queued_speaker_directive_is_cancelled_on_mode_change(window):
    from mihomehub.core.voice_command import CommandError
    window._logged_out = window._load_active = window._reconnecting = False
    window._all_devices = [DeviceInfo("s", "小爱", "xiaomi.wifispeaker.a", "家", "书房", True)]
    store.set_speaker_enabled(True)
    window._on_voice_command("模拟指令")
    job = window._jobs.submit.call_args
    store.set_speaker_enabled(False)
    with pytest.raises(CommandError):
        job.args[0]()
    window._service.run_action.assert_not_called()
