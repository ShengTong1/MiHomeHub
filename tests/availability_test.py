# SPDX-License-Identifier: GPL-3.0-or-later
"""Logged-out/offline UI must not expose cached device or speaker controls."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QNetworkInformation
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from mihomehub.core.availability import MESSAGES, NetworkMonitor
from mihomehub.core.models import DeviceInfo
from mihomehub.core.service import MijiaService, ServiceError
from mihomehub.ui.main_window import MainWindow


class Monitor(QObject):
    changed = Signal(bool)
    online = True

    def check_now(self):
        pass


class AvailabilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for target, kwargs in (
            ('mihomehub.core._json_store.data_file', {'side_effect': lambda n: Path(self.temp.name) / n}),
            ('mihomehub.core._json_store.data_dir', {'return_value': Path(self.temp.name)}),
            ('mihomehub.core.availability.NetworkMonitor', {'new': Monitor}),
            ('mihomehub.ui.main_window.MijiaService', {'return_value': Mock()}),
            ('mihomehub.ui.main_window.JobExecutor', {'return_value': Mock()}),
            ('PySide6.QtWidgets.QSystemTrayIcon.show', {}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        from mihomehub.core import settings_store
        settings_store.set_speaker_enabled(False)
        self.window = MainWindow()
        self.quick = self.window._tray._quick
        self.speaker = DeviceInfo('speaker', 'Speaker', 'xiaomi.wifispeaker.test', 'Home', 'Room', True)
        self.light = DeviceInfo('light', 'Light', 'test.light.test', 'Home', 'Room', True)

    def tearDown(self):
        self.window._poll_timer.stop()
        self.window._metrics_timer.stop()
        self.window._tray._tray.hide()
        self.quick.hide()
        self.quick.deleteLater()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def test_no_login_shows_no_cached_scenes_devices_or_speaker(self):
        self.quick.set_devices([self.speaker, self.light], {'light': True})
        self.quick.show_near_tray()
        self.assertEqual(self.quick._empty.text(), MESSAGES['signed_out'])
        # 新契约：滚动区常驻占位（空状态提示在滚动区内部显示），
        # 避免 _scroll.hide() 收回 310px 导致内部布局重排、内容整体下移
        self.assertFalse(self.quick._scroll.isHidden())
        self.assertTrue(self.quick._empty.isVisible())
        self.assertTrue(self.quick._voice_frame.isHidden())
        self.assertTrue(self.window._scroll.isHidden())

    def test_logged_out_tray_click_opens_login_in_main_window(self):
        self.window._login_account = Mock()
        self.window._tray._on_activated(QSystemTrayIcon.Trigger)
        QTest.qWait(10)
        self.assertTrue(self.window.isVisible())
        self.window._login_account.assert_called_once()
        self.assertFalse(self.quick.isVisible())

    def test_disconnect_replaces_controls_with_message_without_reading_states(self):
        self.window._logged_out = False
        self.window._all_devices = [self.light, self.speaker]
        self.window._sync_access_ui()
        self.quick.set_devices([self.light, self.speaker], {'light': True})
        self.window._jobs.reset_mock()
        self.window._on_network_changed(False)
        self.quick.show_near_tray()
        self.assertEqual(self.quick._empty.text(), MESSAGES['offline'])
        self.assertFalse(self.quick._scroll.isHidden())
        self.assertTrue(self.quick._empty.isVisible())
        self.assertTrue(self.quick._voice_frame.isHidden())
        self.assertTrue(self.quick._drag_header.isHidden())
        self.assertTrue(self.window._scroll.isHidden())
        self.assertFalse(self.window._poll_timer.isActive())
        self.assertFalse(self.window._metrics_timer.isActive())
        self.window._refresh_power_states(True)
        self.window._refresh_metrics()
        self.window._jobs.submit.assert_not_called()

    def test_reconnect_waits_for_device_refresh_before_restoring_controls(self):
        self.window._logged_out = False
        self.window._on_network_changed(False)
        self.window.load_devices = Mock()
        self.window._on_network_changed(True)
        self.assertEqual(self.window._access_state(), 'loading')
        self.window.load_devices.assert_called_once()
        self.window._on_devices_loaded([self.light])
        self.assertEqual(self.window._access_state(), 'ready')
        self.assertFalse(self.window._scroll.isHidden())

    def test_assistant_does_not_require_a_speaker(self):
        self.window._logged_out = False
        self.window._reconnecting = False
        self.window._load_active = False
        self.speaker.online = False
        for devices in ([self.light], [self.speaker]):
            self.window._all_devices = devices
            self.window._sync_access_ui()
            self.quick.set_devices(devices, {})
            self.assertEqual(self.window._access_hint.text(), "")
            self.assertFalse(hasattr(self.quick, "_audio_bar"))
            self.assertFalse(self.quick._voice_frame.isHidden())
            self.assertFalse(self.window._voice_fab.isHidden())

    def test_both_inputs_use_only_local_power_and_publish_confirmed_state(self):
        from PySide6.QtCore import Qt
        self.window._logged_out = self.window._load_active = self.window._reconnecting = False
        self.light.name = "桌面显示器挂灯"
        self.window._all_devices = [self.speaker, self.light]
        self.window._sync_access_ui()
        self.quick.set_devices(self.window._all_devices, {})
        service = self.window._service
        service.power_state.return_value = False
        jobs = self.window._jobs
        for edit in (self.window._voice_fab._edit, self.quick._voice_edit):
            jobs.reset_mock()
            service.reset_mock()
            edit.setText("关闭显示器挂灯")
            QTest.keyClick(edit, Qt.Key_Return)
            jobs.submit.assert_called_once()
            task = jobs.submit.call_args
            result = task.args[0]()
            task.kwargs["on_success"](result)
            service.set_power_state.assert_called_once_with("light", False)
            service.run_action.assert_not_called()
            self.assertIs(self.window._known_power["light"], False)
            jobs.reset_mock()
            edit.setText("打开小爱音箱")
            QTest.keyClick(edit, Qt.Key_Return)
            jobs.submit.assert_not_called()

    def test_voice_feedback_tracks_latest_request_and_blocks_logout(self):
        from mihomehub.core.jobs import PRIORITY_CONTROL
        self.window._logged_out = self.window._load_active = self.window._reconnecting = False
        self.window._all_devices = [self.light]
        with patch("mihomehub.ui.main_window.VoiceFeedback.show_message") as notify:
            self.window._on_voice_command("打开Light")
            task = self.window._jobs.submit.call_args
            self.assertEqual(task.kwargs["priority"], PRIORITY_CONTROL)
            self.assertIn("正在执行", notify.call_args.args[1])
            self.window._on_voice_command("播放音乐")
            notify.reset_mock()
            task.kwargs["on_success"](("打开成功", True))
            QTest.qWait(420)
            self.assertEqual(notify.call_args.args[1], "打开成功")
            self.assertTrue(self.window._known_power["light"])
            self.window._account_transition = True
            with self.assertRaisesRegex(ValueError, "账号"):
                task.args[0]()
            self.window._service.set_power_state.assert_not_called()

    def test_system_theme_wins_over_legacy_board_on_first_show(self):
        from mihomehub.core import board_store, settings_store
        from mihomehub.ui import si_theme, theme_service
        old = si_theme.current_theme(), si_theme.window_bg_override()
        self.addCleanup(theme_service.apply_theme, old[0])
        self.addCleanup(si_theme.set_window_bg_override, old[1])
        settings_store.set_theme_mode("system")
        board_store.set_bg("#20242a")
        with patch.object(theme_service, "_windows_app_theme", return_value="light"):
            theme_service.apply_theme(settings_store.get_theme_mode())
            win = MainWindow()
            win.show()
            self.app.processEvents()
            self.assertEqual(win._theme_ctrl.mode(), "system")
            self.assertEqual(si_theme.current_theme(), "light")
            self.assertIsNone(si_theme.window_bg_override())
            self.assertEqual(win.grab().toImage().pixelColor(500, 18).name(), "#e9eff6")
            win._tray._quick.deleteLater()
            win.hide()
            win.deleteLater()

    def test_saved_custom_background_applies_on_first_show(self):
        from mihomehub.core import board_store, settings_store
        from mihomehub.ui import si_theme, theme_service
        old = si_theme.current_theme(), si_theme.window_bg_override()
        self.addCleanup(theme_service.apply_theme, old[0])
        self.addCleanup(si_theme.set_window_bg_override, old[1])
        self.addCleanup(settings_store.set_theme_mode, settings_store.get_theme_mode())
        self.addCleanup(board_store.set_bg, board_store.get_bg())
        settings_store.set_theme_mode("dark")
        board_store.set_bg("#20242a")
        with patch.object(theme_service, "_windows_app_theme", return_value="light"):
            win = MainWindow()
            win.show()
            self.app.processEvents()
            self.assertEqual(win._theme_ctrl.mode(), "dark")
            self.assertEqual(si_theme.current_theme(), "dark")
            self.assertEqual(si_theme.window_bg_override(), "#20242a")
            win._tray._quick.deleteLater()
            win.hide()
            win.deleteLater()

    def test_voice_brightness_busy_then_result_and_metrics(self):
        from PySide6.QtCore import Qt
        from mihomehub.core.models import DeviceDetail, PropInfo
        from mihomehub.ui.toast import Toast
        w = self.window
        w._logged_out = w._load_active = w._reconnecting = False
        self.light.name = "桌面显示器挂灯"
        w._all_devices = [self.light]
        w._sync_access_ui()
        w.show()
        self.quick.set_devices(w._all_devices, {})
        prop = PropInfo("brightness", "", "uint", True, True, (1, 100, 1))
        w._service.device_detail.return_value = DeviceDetail("light", "", "", [prop], [])
        w._service.read_props.return_value = {"brightness": 20}
        w._service.read_metrics.return_value = {"light": "亮度 20%"}
        w._board_host = Mock()
        for host, edit in ((w, w._voice_fab._edit), (self.quick, self.quick._voice_edit)):
            if host is w:
                w._voice_fab.expand()
            else:
                self.quick.show_near_tray()
            QTest.qWait(240)
            w._jobs.reset_mock()
            w._service.reset_mock()
            edit.setText("   ")
            QTest.keyClick(edit, Qt.Key_Return)
            w._jobs.submit.assert_not_called()
            edit.setText("将显示器挂灯亮度调整至20%")
            QTest.keyClick(edit, Qt.Key_Return)
            self.assertTrue(host._voice_feedback.isVisible())
            self.assertIn("正在执行", host._voice_feedback._label.text())
            w._on_voice_command("将显示器挂灯亮度调整至20%", host)
            w._jobs.submit.assert_called_once()
            task = w._jobs.submit.call_args
            task.kwargs["on_success"](task.args[0]())
            w._service.write_prop.assert_called_once_with("light", "brightness", 20)
            refresh = w._jobs.submit.call_args
            refresh.kwargs["on_success"](refresh.args[0]())
            QTest.qWait(420)
            Toast.info(host, "刷新完成")
            self.assertTrue(host._voice_feedback.isVisible())
            self.assertIn("亮度 20%", host._voice_feedback._label.text())
            self.assertEqual(self.quick._metrics["light"], "亮度 20%")
            w._board_host.set_metrics.assert_called()
        w._board_host = None

    def test_voice_timeout_failure_and_stale_result(self):
        w = self.window
        w._logged_out = w._load_active = w._reconnecting = False
        w._all_devices = [self.light]
        with patch("mihomehub.ui.main_window._VOICE_TIMEOUT_MS", 10):
            w._on_voice_command("打开Light")
        old = w._jobs.submit.call_args
        QTest.qWait(430)
        self.assertIn("超时", w._voice_feedback._label.text())
        with self.assertRaisesRegex(ValueError, "过期"):
            old.args[0]()
        w._on_voice_command("关闭Light")
        w._jobs.submit.call_args.kwargs["on_error"](RuntimeError("private"))
        old.kwargs["on_success"](("旧消息", True))
        QTest.qWait(420)
        self.assertIn("执行失败", w._voice_feedback._label.text())
        self.assertNotIn("private", w._voice_feedback._label.text())
        w._on_voice_command("播放音乐")
        QTest.qWait(420)
        self.assertIn("暂不支持", w._voice_feedback._label.text())
        w._service.set_power_state.assert_not_called()

    def test_account_switch_discards_queued_command(self):
        self.window._logged_out = self.window._load_active = self.window._reconnecting = False
        self.window._all_devices = [self.light]
        self.window._on_voice_command("打开Light")
        task = self.window._jobs.submit.call_args.args[0]
        self.window._all_devices = []
        with self.assertRaisesRegex(ValueError, "账号"):
            task()
        self.window._service.set_power_state.assert_not_called()

    def test_blocked_service_does_not_execute_previously_queued_controls(self):
        service = MijiaService.__new__(MijiaService)
        service._api = Mock()
        service.set_control_access(MESSAGES['offline'])
        for operation in (lambda: service.set_power_state('light', True),
                          lambda: service.write_prop('light', 'on', True),
                          lambda: service.run_action('speaker', 'play'),
                          lambda: service.power_states(['light'])):
            with self.assertRaises(ServiceError):
                operation()
        # 读属性属于只读操作：与米家一致，控制受限时仍允许读取温湿度等展示数据
        self.assertFalse(service._api.mock_calls)

    def test_system_network_reachability_does_not_treat_unknown_as_logout(self):
        reach = QNetworkInformation.Reachability
        for status in (reach.Disconnected, reach.Local, reach.Site):
            self.assertFalse(NetworkMonitor._is_online(status))
        for status in (reach.Unknown, reach.Online):
            self.assertTrue(NetworkMonitor._is_online(status))

    def test_failed_probe_overrides_windows_online_and_recovery_requires_http(self):
        class Reply(QObject):
            finished = Signal()
            status = None
            def attribute(self, _):
                return self.status
            def abort(self):
                self.finished.emit()

        class Backend(QObject):
            reachabilityChanged = Signal(object)
            def reachability(self):
                return QNetworkInformation.Reachability.Online

        first, second = Reply(), Reply()
        manager = Mock()
        manager.head.side_effect = [first, second]
        with patch('mihomehub.core.availability.QNetworkInformation.loadDefaultBackend'), \
             patch('mihomehub.core.availability.QNetworkInformation.instance', return_value=Backend()), \
             patch('mihomehub.core.availability.QNetworkAccessManager', return_value=manager):
            monitor = NetworkMonitor()
        self.app.processEvents()  # consume the initial scheduled probe
        changes = []
        monitor.changed.connect(changes.append)
        try:
            monitor.check_now()
            monitor.check_now()
            self.assertEqual(manager.head.call_count, 1)  # single flight
            first.finished.emit()  # no HTTP response, despite Windows Online
            self.assertFalse(monitor.online)
            monitor._changed(QNetworkInformation.Reachability.Online)
            self.assertFalse(monitor.online)
            second.status = 404  # real HTTP response, root need not be a page
            second.finished.emit()
            self.assertTrue(monitor.online)
            self.assertEqual(changes, [False, True])
            request = manager.head.call_args.args[0]
            self.assertEqual(request.url().host(), 'api.io.mi.com')
            self.assertEqual(request.transferTimeout(), 2500)
        finally:
            monitor._timer.stop()
            monitor.deleteLater()


if __name__ == '__main__':
    unittest.main()
