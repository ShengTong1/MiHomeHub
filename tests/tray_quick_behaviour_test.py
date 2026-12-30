# -*- coding: utf-8 -*-
"""托盘快捷窗口行为回归：切换家庭不跳位、编辑卡片不阻塞主窗口、
单列/双列切换状态正确。"""
import inspect
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from mihomehub.core.models import DeviceInfo
from mihomehub.ui.tray.quick_window import TrayQuickWindow


class TrayQuickBehaviourTest(unittest.TestCase):
    def test_home_filter_freezes_geometry(self):
        src = inspect.getsource(TrayQuickWindow._set_home_filter)
        self.assertIn("_suppress_height_sync", src)
        self.assertIn("setGeometry(frozen)", src)

    def test_sync_height_honours_suppression(self):
        frozen = SimpleNamespace(_suppress_height_sync=True, resize=Mock())
        TrayQuickWindow._sync_tray_height(frozen)
        frozen.resize.assert_not_called()

    def test_columns_toggle_is_binary(self):
        src = inspect.getsource(TrayQuickWindow._toggle_columns)
        self.assertIn("2 if self._columns == 1 else 1", src)

    def test_tray_manager_is_non_modal(self):
        from PySide6.QtCore import Qt
        from mihomehub.ui.tray.manager_dialog import TrayManagerDialog
        QApplication.instance() or QApplication([])
        dlg = TrayManagerDialog([])
        self.addCleanup(dlg.deleteLater)
        self.assertEqual(dlg.windowModality(), Qt.NonModal)
        self.assertFalse(dlg.isModal())

    def test_home_switch_keeps_top_edge_fixed(self):
        """切换家庭仅更新列表，保留指令条及标题位置。"""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        paths = patch('mihomehub.core._json_store.data_file',
                      side_effect=lambda name: Path(temp.name) / name)
        paths.start()
        self.addCleanup(paths.stop)
        app = QApplication.instance() or QApplication([])
        q = TrayQuickWindow(SimpleNamespace(), SimpleNamespace(submit=Mock()))
        self.addCleanup(q.deleteLater)

        def dev(did, model, home):
            return DeviceInfo(did=did, name=did, model=model, home_name=home,
                              room_name="客厅", online=True)
        devices = [dev('spk', 'xiaomi.wifispeaker.l09a', '办公室'),
                   dev('plug1', 'lumi.plug.maeu01', '家'),
                   dev('plug2', 'lumi.plug.maeu01', '家')]
        from mihomehub.core import tray_store
        tray_store.save(['plug1', 'plug2', 'spk'])
        q.set_devices(devices, {})
        q._show_immediately()
        app.processEvents()
        geo0 = q.geometry()
        header0 = q._drag_header.mapToGlobal(q._drag_header.rect().topLeft()).y()
        self.assertFalse(q._voice_frame.isHidden())

        q._set_home_filter('家')
        app.processEvents()
        self.assertFalse(q._voice_frame.isHidden())
        self.assertEqual(q.geometry(), geo0)
        self.assertEqual(
            q._drag_header.mapToGlobal(q._drag_header.rect().topLeft()).y(),
            header0, "切家庭后标题栏位置不得移动")

        q.set_devices(devices, {})
        app.processEvents()
        self.assertEqual(q.geometry(), geo0)

    def test_command_uses_selected_home(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        paths = patch('mihomehub.core._json_store.data_file',
                      side_effect=lambda name: Path(temp.name) / name)
        paths.start()
        self.addCleanup(paths.stop)
        QApplication.instance() or QApplication([])
        q = TrayQuickWindow(SimpleNamespace(), SimpleNamespace(submit=Mock()))
        self.addCleanup(q.deleteLater)

        def dev(did, model, home):
            return DeviceInfo(did=did, name=did, model=model, home_name=home,
                              room_name="客厅", online=True)
        q.set_devices([dev('spk', 'xiaomi.wifispeaker.l09a', '办公室'),
                       dev('plug1', 'lumi.plug.maeu01', '家')], {})
        q._set_home_filter('家')
        self.assertEqual([d.did for d in q._devices], ['plug1'])
        callback = Mock()
        q.voice_submitted.connect(callback)
        q._voice_edit.setText("打开插座")
        q._emit_voice()
        callback.assert_called_once_with("打开插座", "家")

    def test_return_never_activates_default_button(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from mihomehub.core import tray_store
        from mihomehub.ui.power_button import PowerButton
        app = QApplication.instance() or QApplication([])
        jobs = SimpleNamespace(submit=Mock())
        with TemporaryDirectory() as temp, patch("mihomehub.core._json_store.data_file",
                                                 side_effect=lambda name: Path(temp) / name):
            tray_store.save(["plug"])
            q = TrayQuickWindow(SimpleNamespace(), jobs)
            self.addCleanup(q.deleteLater)
            q.set_devices([DeviceInfo("plug", "插座", "test.plug.x", "家", "卧室", True),
                           DeviceInfo("s", "小爱", "xiaomi.wifispeaker.a", "家", "卧室", True)],
                          {"plug": True})
            q.show_near_tray()
            app.processEvents()
            power = q.findChild(PowerButton)
            self.assertFalse(power.autoDefault())
            power.setDefault(True)  # 即使主题或插件指定了默认按钮，也不能触发它。
            callback = Mock()
            q.voice_submitted.connect(callback)
            q._voice_edit.setFocus()
            for key in (Qt.Key_Return, Qt.Key_Enter):
                q._voice_edit.setText("未知指令")
                QTest.keyClick(q._voice_edit, key)
                QTest.keyClick(q._voice_edit, key)  # 空输入
            self.assertEqual(callback.call_count, 2)
            jobs.submit.assert_not_called()
            q.hide()

    def test_height_recalc_uses_popup_bottom_baseline(self):
        """高度重算的让位基准必须与呼出位置同源。

        回归：_sync_tray_height 曾用 availableGeometry().bottom()-10，
        而 _popup_position 用 bottom()+1，相差 11px。任何一次高度重算
        都会把窗口凭空上顶 11px。
        """
        from PySide6.QtGui import QGuiApplication
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        paths = patch('mihomehub.core._json_store.data_file',
                      side_effect=lambda name: Path(temp.name) / name)
        paths.start()
        self.addCleanup(paths.stop)
        app = QApplication.instance() or QApplication([])
        q = TrayQuickWindow(SimpleNamespace(), SimpleNamespace(submit=Mock()))
        self.addCleanup(q.deleteLater)

        devices = [DeviceInfo(did=f'p{i}', name=f'插座{i}',
                              model='lumi.plug.maeu01', home_name='家',
                              room_name='客厅', online=True) for i in range(6)]
        from mihomehub.core import tray_store
        tray_store.save([d.did for d in devices])
        q.set_devices(devices, {})
        q._show_immediately()
        app.processEvents()
        top0 = q.geometry().top()
        h0 = q.geometry().height()

        q._sync_tray_height()
        app.processEvents()
        self.assertEqual(q.geometry().top(), top0, "高度重算不得移动顶边")

        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.assertLessEqual(q.geometry().top() + q.geometry().height(),
                             scr.bottom() + 1, "底边不得越过可用区")
        self.assertEqual(q.geometry().height(), h0)


if __name__ == "__main__":
    unittest.main()
