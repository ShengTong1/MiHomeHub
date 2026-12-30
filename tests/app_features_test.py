# SPDX-License-Identifier: GPL-3.0-or-later
"""应用功能页的持久化、延迟任务与托盘生命周期。"""
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import QTimer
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
    assert not dialog._start_min_toggle.isEnabled()
    assert not dialog._start_min_toggle.isChecked()
    dialog._hide_toggle.click()
    dialog._update_toggle.click()
    with patch.object(store, 'set_autostart') as write:
        dialog._done_btn.click()
        write.assert_not_called()
    assert dialog._closing
    assert not store.get_minimize_to_tray()
    assert not store.get_start_minimized()
    assert store.get_hide_no_func_devices()
    assert not store.get_check_update_enabled()


def test_failed_save_stays_open_and_preserves_preferences(window):
    dialog = SettingsDialog(window)
    dialog._tray_toggle.click()
    with patch('mihomehub.core._json_store.os.replace', side_effect=PermissionError), \
            patch.object(QMessageBox, 'warning') as warning:
        dialog._done_btn.click()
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
        dialog._hide_toggle.click()
        dialog._done_btn.click()
    write.assert_called_once_with(True)
    warning.assert_called_once()
    assert store.get_hide_no_func_devices()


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


def test_spec_arrives_after_room_selected(window):
    window._logged_out = False
    window._sync_access_ui()
    window.show()
    window._current_home = '家'
    window._hide_no_func = True
    capabilities = {'none': False, 'ok': True}
    window._service.spec_has_published_functions.side_effect = capabilities.get
    window._all_devices = [
        DeviceInfo(key, '模拟设备', 'test.light.demo', '家', key, True, key)
        for key in ('none', 'pending', 'ok')]
    window._rebuild_tabs()
    assert 'none' not in window._tab_buttons
    window._select_room('pending')
    assert set(window._cards) == {'pending'}
    capabilities['pending'] = False
    window._publish_power({})
    assert 'pending' not in window._tab_buttons
    assert set(window._cards) == {'ok'}
    assert [d.did for d in window._tray._quick._all_tray_devices] == ['ok']
    with patch.object(window, '_rebuild_grid') as rebuild:
        window._publish_power({})
        rebuild.assert_not_called()


def test_delayed_check_honors_opt_out_and_only_schedules_once(window):
    window._network_online = True
    with patch.object(QTimer, 'singleShot') as timer:
        window._maybe_check_update()
        window._maybe_check_update()
    timer.assert_called_once()
    store.set_check_update_enabled(False)
    with patch.object(update_flow, 'check_update') as check:
        timer.call_args.args[-1]()
        check.assert_not_called()
        window._check_update_manual()
        check.assert_called_once_with(window, manual=True)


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
    assert not store.get_hide_no_func_devices()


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
