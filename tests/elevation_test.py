# -*- coding: utf-8 -*-
"""弹窗层次回归：叠在主窗口上的窗口必须有可区分的底色（用户反馈：两个窗口
颜色完全相同、边界和层次看不出来）。"""
import inspect
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication(sys.argv)

from mihomehub.ui.si_theme import SiColors


class ElevationTest(unittest.TestCase):
    def test_manager_dialog_has_elevation(self):
        from mihomehub.ui.tray.manager_dialog import TrayManagerDialog
        self.assertEqual(TrayManagerDialog.PANEL_TONE, 1)
        self.assertFalse(TrayManagerDialog.PANEL_SHADOW)

    def test_elevation_tones_are_layered(self):
        from mihomehub.ui.about_dialog import AboutDialog
        from mihomehub.ui.board_manager import BoardManagerDialog
        from mihomehub.ui.device_dialog import DeviceDetailDialog
        from mihomehub.ui.settings_dialog import SettingsDialog

        self.assertEqual(DeviceDetailDialog.PANEL_TONE, 1)
        self.assertEqual(SettingsDialog.PANEL_TONE, 2)
        self.assertEqual(BoardManagerDialog.PANEL_TONE, 2)
        self.assertEqual(AboutDialog.PANEL_TONE, 2)

    def test_light_controls_uses_dialog_tone_when_floating(self):
        from mihomehub.ui.light_controls import LightControlDialog
        src = inspect.getsource(LightControlDialog.retheme)
        self.assertIn("DIALOG_BG_1", src)
        self.assertIn("DIALOG_BORDER_1", src)

    def test_color_picker_uses_secondary_tone(self):
        from mihomehub.ui.color_picker_dialog import CompactColorDialog
        dlg = CompactColorDialog("测试", "#336699")
        try:
            self.assertIn(SiColors.DIALOG_BG_2, dlg.styleSheet())
        finally:
            dlg.deleteLater()

    def test_dialog_bg_tokens_differ_from_window_bg(self):
        self.assertNotEqual(SiColors.DIALOG_BG_1, SiColors.WINDOW_BG)
        self.assertNotEqual(SiColors.DIALOG_BG_2, SiColors.DIALOG_BG_1)


if __name__ == "__main__":
    unittest.main()
