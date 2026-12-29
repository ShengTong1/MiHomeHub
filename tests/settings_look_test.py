# -*- coding: utf-8 -*-
"""设置-主题页：外观模式与背景色合并为「外观颜色」，底色按明暗联动。"""
import os
import sys
import unittest
from PySide6.QtCore import QSize

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_app = QApplication.instance() or QApplication(sys.argv)
from mihomehub.ui.settings_dialog import SettingsDialog


class LookSectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dlg = SettingsDialog(None)

    @classmethod
    def tearDownClass(cls):
        cls.dlg.deleteLater()

    def test_merged_section_title(self):
        self.assertTrue(hasattr(self.dlg, "_look_item"))
        self.assertIn("外观颜色", self.dlg._look_label.text())

    def test_bg_presets(self):
        labels = [b.text() for b in self.dlg._bg_buttons.values()]
        self.assertEqual(labels, ["跟随主题", "米白", "深灰", "青瓷", "暖沙"])
        self.assertNotIn("雾蓝", labels)

    def test_features_page_drops_update_and_diag(self):
        self.assertFalse(hasattr(self.dlg, "_update_check_btn"))
        self.assertFalse(hasattr(self.dlg, "_diag_btn"))
        self.assertTrue(hasattr(self.dlg, "_update_toggle"))  # 自动检测新版本保留

    def test_mode_row_removed_and_all_bg_enabled(self):
        # 「明暗」行已删除：下拉仍存在但隐藏，且不再按模式禁用任何底色
        self.assertFalse(self.dlg._theme_combo.isVisible())
        self.dlg._update_bg_availability()
        self.assertTrue(all(b.isEnabled() for b in self.dlg._bg_buttons.values()))

    def test_effective_mode_follows_bg(self):
        self.dlg._pending_bg = None
        self.assertEqual(self.dlg._effective_mode(), "system")
        self.dlg._pending_bg = "#F5F2EC"
        self.assertEqual(self.dlg._effective_mode(), "light")
        self.dlg._pending_bg = "#20242A"
        self.assertEqual(self.dlg._effective_mode(), "dark")

    def test_dialog_backdrop_follows_bg(self):
        self.dlg._pending_bg = "#F5F2EC"
        self.dlg._apply_bg_preview()
        self.assertIn("#f5f2ec", self.dlg._panel.styleSheet().lower())
        self.dlg._pending_bg = None
        self.dlg._apply_bg_preview()
        self.assertIn("overlayPanel", self.dlg._panel.styleSheet())

    def test_bg_swatch_icons_are_rendered(self):
        # 底色 chip 统一 72×32；有固定底色的预设带 12px 自绘色点，
        # 「跟随主题」无固定底色，不显示色点（避免挤占 4 字文案）。
        for key, chip in self.dlg._bg_buttons.items():
            self.assertEqual(chip.size(), QSize(72, 32))
            if key is None:
                self.assertTrue(chip.icon().isNull())
            else:
                self.assertFalse(chip.icon().isNull())
                self.assertEqual(chip.iconSize().width(), 12)

    def test_theme_swatch_icons_match_bg_style(self):
        # 主题色预设也使用自绘「实心圆 + 描边」图标（不再用 qta 纯色点），
        # 尺寸与底色色点一致，避免两栏预览风格不同。
        for button in self.dlg._color_buttons.values():
            self.assertFalse(button.icon().isNull())
            self.assertEqual(button.iconSize().width(), 12)
        # 自定义色槽有 1px 描边，与底色栏的自定义色块一致
        self.dlg._on_custom_text_changed("#8B5CF6")
        # 选中自定义色时色块带主题色选中描边（2px），未选中时 1px 常规描边
        self.assertIn("solid", self.dlg._custom_swatch.styleSheet())
        self.assertEqual(self.dlg._custom_swatch.size(), self.dlg._bg_swatch.size())

    def test_compact_color_dialog_is_chinese_and_returns_color(self):
        from mihomehub.ui.color_picker_dialog import CompactColorDialog
        from PySide6.QtWidgets import QPushButton
        picker = CompactColorDialog("自定义主题色", "#8B5CF6", self.dlg)
        self.assertEqual(picker.windowTitle(), "自定义主题色")
        labels = {b.text() for b in picker.findChildren(QPushButton)}
        self.assertTrue({"确定", "取消"} <= labels)
        picker._hex_edit.setText("#22c55e")
        picker._on_hex_edited()
        self.assertEqual(picker.selected_color().lower(), "#22c55e")

    def test_theme_color_selection_repaints_palette(self):
        # 主题色切换后全局调色板立即更新（与底色一样的整体联动）
        from mihomehub.ui import si_theme
        self.dlg._on_color_selected("#EF4444")
        self.assertEqual(si_theme.accent_colors()["THEME"].lower(), "#ef4444")


if __name__ == "__main__":
    unittest.main()

