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
from mihomehub.ui.main_window import MainWindow
from mihomehub.ui.tray.quick_window import TrayQuickWindow


class TrayQuickBehaviourTest(unittest.TestCase):
    def test_home_filter_freezes_geometry(self):
        src = inspect.getsource(TrayQuickWindow._set_home_filter)
        self.assertIn("_suppress_height_sync", src)
        self.assertIn("setGeometry(frozen)", src)

    def test_sync_height_honours_suppression(self):
        src = inspect.getsource(TrayQuickWindow._sync_tray_height)
        self.assertIn("_suppress_height_sync", src)

    def test_columns_toggle_is_binary(self):
        src = inspect.getsource(TrayQuickWindow._toggle_columns)
        self.assertIn("2 if self._columns == 1 else 1", src)

    def test_tray_manager_is_non_modal(self):
        src = inspect.getsource(MainWindow.show_tray_manager)
        self.assertIn("WindowModality.NonModal", src)
        self.assertNotIn("dlg.exec()", src)

    def test_home_switch_keeps_top_edge_fixed(self):
        """切家庭后音频栏/语音栏仍在，面板几何与子控件位置都不动。

        回归两件事：
        1. 2026-12 之前底边贴边算法把顶边推下去 95px；
        2. 音频栏/语音栏原本跟着家庭过滤走 —— 切到没有音箱的家庭时
           两条栏一起隐藏、内容骤减 139px，布局重排，用户看到「整条
           快捷栏跳一下」。音箱是全局输出偏好，不该随家庭过滤。
        """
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
        self.assertFalse(q._audio_bar.isHidden())

        q._set_home_filter('家')
        app.processEvents()
        # 音箱在办公室，但音频栏是全局输出控制，切家庭后必须保留
        self.assertFalse(q._audio_bar.isHidden(),
                         "音频栏不该跟着家庭过滤消失（会导致面板重排）")
        self.assertEqual(q.geometry(), geo0)
        self.assertEqual(
            q._drag_header.mapToGlobal(q._drag_header.rect().topLeft()).y(),
            header0, "切家庭后标题栏位置不得移动")

        q.set_devices(devices, {})
        app.processEvents()
        self.assertEqual(q.geometry(), geo0)

    def test_speaker_pool_ignores_home_filter(self):
        """音箱池取全量设备，不随家庭过滤缩小。"""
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
        # 卡片列表被过滤，但音箱仍可被选中
        self.assertEqual([d.did for d in q._devices], ['plug1'])
        self.assertIsNotNone(q._pick_speaker())
        self.assertEqual(q._pick_speaker().did, 'spk')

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
