# SPDX-License-Identifier: GPL-3.0-or-later
"""Click sequencing and first-run guidance without a tray or cloud account."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QElapsedTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QWidget
from mihomehub.core import settings_store
from mihomehub.ui.tray.controller import TrayController
from mihomehub.ui.tray_intro import start_with_tray_intro


class TrayActivationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def controller(self):
        controller = TrayController.__new__(TrayController)
        controller._last_tray_click = QElapsedTimer()
        quick = controller._quick = Mock()
        quick.isVisible.return_value = False
        quick.is_explicitly_visible.return_value = False
        return controller, quick

    def test_single_and_standalone_double_click_open_popup(self):
        for reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            controller, quick = self.controller()
            controller._on_activated(reason)
            quick.show_near_tray.assert_called_once()

    def test_adjustable_light_opens_in_unified_main_control_page(self):
        """灯也从托盘进入主窗口统一控制页，不再走快捷浮窗内嵌页。"""
        from mihomehub.core.models import DeviceInfo
        controller, quick = self.controller()
        device = DeviceInfo('light', '灯泡', 'test.light.color', '', '', True,
                            light_features=['brightness', 'temperature'])
        controller._main = Mock()
        controller._main.devices.return_value = [device]
        controller._on_open_device(device.did)
        quick.show_light_controls.assert_not_called()
        quick.hide.assert_called_once()
        controller._main._on_open_device.assert_called_once_with(device.did)

    def test_other_device_types_delegate_to_main_window(self):
        """热水器/净化器等品类在托盘里点开，必须交给主窗口，不能静默无反应。"""
        from mihomehub.core.models import DeviceInfo
        controller, quick = self.controller()
        heater = DeviceInfo('heater', '热水器', 'test.heater.v1', '', '', True)
        controller._main = Mock()
        controller._main.devices.return_value = [heater]
        controller._on_open_device(heater.did)
        controller._main._on_open_device.assert_called_once_with(heater.did)
        quick.show_light_controls.assert_not_called()

    def test_light_without_detail_features_delegates_instead_of_doing_nothing(self):
        """灯没有亮度/色温详情时，托盘内嵌控制页会直接 return；必须走主窗兜底。"""
        from mihomehub.core.models import DeviceInfo
        controller, quick = self.controller()
        light = DeviceInfo('light2', '灯', 'test.light.onoff', '', '', True)
        controller._main = Mock()
        controller._main.devices.return_value = [light]
        controller._on_open_device(light.did)
        quick.show_light_controls.assert_not_called()
        quick.hide.assert_called_once()
        controller._main._on_open_device.assert_called_once_with(light.did)

    def test_tray_uses_native_tooltip_without_hover_popup(self):
        window = QWidget()
        with patch.object(TrayController, '_create_quick_window'), \
             patch.object(QSystemTrayIcon, 'show'):
            controller = TrayController(Mock(), Mock(), window)
        self.assertEqual(controller._tray.toolTip(), '单击图标打开浮窗控制设备')
        self.assertFalse(hasattr(controller, '_hover_timer'))
        controller._tray.hide()
        window.deleteLater()

    def test_context_menu_has_board_submenu(self):
        window = QWidget()
        window._board_host = Mock()
        with patch.object(TrayController, '_create_quick_window'), \
             patch.object(QSystemTrayIcon, 'show'), \
             patch('mihomehub.core.boards_store.boards', return_value=[]):
            controller = TrayController(Mock(), Mock(), window)
        menu = controller._tray.contextMenu()
        subs = [a for a in menu.actions() if a.text() == '桌面卡片']
        self.assertEqual(len(subs), 1)
        self.assertIsNotNone(subs[0].menu())
        controller._rebuild_board_menu()
        texts = [a.text() for a in subs[0].menu().actions()]
        self.assertIn('全部显示', texts)
        self.assertIn('全部隐藏', texts)
        self.assertIn('桌面管理…', texts)
        controller._tray.hide()
        window.deleteLater()

    def test_board_submenu_toggles_one_board(self):
        window = QWidget()

        class _Host:
            def __init__(self):
                self.calls = []

            def set_board_visible(self, bid, checked):
                self.calls.append((bid, checked))

            def apply_visibility(self):
                pass

        host = _Host()
        window._board_host = host
        with patch.object(TrayController, '_create_quick_window'), \
             patch.object(QSystemTrayIcon, 'show'), \
             patch('mihomehub.core.boards_store.boards',
                   return_value=[{'id': 'b1', 'name': '客厅', 'enabled': True}]):
            controller = TrayController(Mock(), Mock(), window)
            controller._rebuild_board_menu()
            acts = dict((a.text(), a) for a in controller._board_menu.actions())
            acts['客厅'].setChecked(False)
        self.assertEqual(host.calls, [('b1', False)])
        controller._tray.hide()
        window.deleteLater()

    def test_windows_double_click_sequence_does_not_toggle_twice(self):
        controller, quick = self.controller()
        for reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick,
                       QSystemTrayIcon.Trigger):
            controller._on_activated(reason)
        quick.show_near_tray.assert_called_once()
        quick.hide.assert_not_called()

    def test_click_visible_popup_closes_it_and_context_click_leaves_it_alone(self):
        controller, quick = self.controller()
        quick.isVisible.return_value = True
        controller._on_activated(QSystemTrayIcon.Context)
        quick.hide.assert_not_called()
        controller._on_activated(QSystemTrayIcon.Trigger)
        quick.hide.assert_called_once()

    def test_first_run_shows_main_and_guidance_before_starting_login_jobs(self):
        with TemporaryDirectory() as folder, \
             patch('mihomehub.core._json_store.data_file', side_effect=lambda name: Path(folder) / name), \
             patch('mihomehub.core._json_store.data_dir', return_value=Path(folder)):
            settings_store.set_start_minimized(True)
            self.assertFalse(settings_store.should_start_hidden())
            window = QWidget()
            window.resize(900, 600)
            window.show()
            ready = Mock()
            guide = start_with_tray_intro(window, ready)
            self.assertTrue(guide.isVisible())
            self.assertTrue(window.isVisible())
            ready.assert_not_called()
            QTest.mouseClick(guide.dismiss, Qt.LeftButton)
            self.app.processEvents()
            ready.assert_called_once()
            self.assertTrue(settings_store.get_tray_intro_seen())
            settings_store.mark_version_started()
            self.assertTrue(settings_store.should_start_hidden())
            self.assertIsNone(start_with_tray_intro(window, ready))
            self.assertEqual(ready.call_count, 2)
            guide.deleteLater()
            window.close()
            window.deleteLater()

    def test_upgrade_shows_main_once_without_changing_tray_start_preference(self):
        with TemporaryDirectory() as folder, patch('mihomehub.core._json_store.data_file',
                side_effect=lambda name: Path(folder)/name):
            settings_store.set_start_minimized(True)
            settings_store.set_tray_intro_seen(True)
            # Missing version marker in an existing v1.0.2/v1.1.0 profile.
            self.assertFalse(settings_store.should_start_hidden())
            settings_store.mark_version_started('1.0.2')
            self.assertFalse(settings_store.should_start_hidden())
            settings_store.mark_version_started()
            self.assertTrue(settings_store.should_start_hidden())
            self.assertTrue(settings_store.get_start_minimized())


if __name__ == '__main__':
    unittest.main()
