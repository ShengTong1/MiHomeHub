# -*- coding: utf-8 -*-
"""管理桌面卡片：设备页与外观页拆成两个独立窗口，不再用页签切换。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


class BoardSplitWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch("mihomehub.core._json_store.data_dir",
                            return_value=Path(self._tmp.name))
        self._patch.start()
        from mihomehub.core.models import DeviceInfo
        from mihomehub.ui.board_manager import BoardManagerDialog
        self.DeviceInfo = DeviceInfo
        self.Dialog = BoardManagerDialog

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def _dialog(self, page):
        dev = self.DeviceInfo("d1", "灯", "yeelink.light.ceiling1", "我的家", "客厅", True)
        return self.Dialog([dev], None, initial_page=page)

    def test_device_window_has_no_tabs(self):
        dlg = self._dialog(0)
        self.assertEqual(dlg._page, 0)
        self.assertEqual(dlg._tab_buttons, [])
        self.assertEqual(dlg._stack.currentIndex(), 0)
        self.assertEqual(dlg.windowTitle(), "桌面卡片设置")
        self.assertTrue(hasattr(dlg, "_ok_btn"))
        dlg.deleteLater()

    def test_style_window_has_no_tabs_and_single_close(self):
        dlg = self._dialog(1)
        self.assertEqual(dlg._page, 1)
        self.assertEqual(dlg._tab_buttons, [])
        self.assertEqual(dlg._stack.currentIndex(), 1)
        self.assertEqual(dlg.windowTitle(), "桌面卡片设置")
        self.assertIsNone(dlg._cancel_btn)
        self.assertEqual(dlg._ok_btn.text(), "完成")
        dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
