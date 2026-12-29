# SPDX-License-Identifier: GPL-3.0-or-later
"""主界面分布档位（紧凑/标准/宽松）+ 固定卡片尺寸的回归测试。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from mihomehub.core import settings_store
from mihomehub.core.models import DeviceInfo
from mihomehub.ui.device_card import _CARD_DENSITY_SIZES
from mihomehub.ui.main_window import MainWindow, _ALL_HOMES, _ALL_ROOMS
from mihomehub.ui.settings_dialog import SettingsDialog


class Monitor(QObject):
    changed = Signal(bool)
    online = True

    def check_now(self):
        pass


class DensityStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patcher = patch(
            "mihomehub.core._json_store.data_dir",
            return_value=Path(self.tmp.name))
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_default_is_standard(self):
        self.assertEqual(settings_store.get_device_card_density(), "standard")

    def test_roundtrip_and_invalid_fallback(self):
        for value in ("compact", "standard", "spacious"):
            settings_store.set_device_card_density(value)
            self.assertEqual(settings_store.get_device_card_density(), value)
        settings_store.set_device_card_density("bogus")
        self.assertEqual(settings_store.get_device_card_density(), "standard")


class DensityChipsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patcher = patch(
            "mihomehub.core._json_store.data_dir",
            return_value=Path(self.tmp.name))
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_appearance_page_chips_write_density_and_flag(self):
        dlg = SettingsDialog(None, devices=[])
        try:
            chips = getattr(dlg, "_density_chips", None)
            self.assertIsNotNone(chips)
            self.assertEqual(set(chips), {"compact", "standard", "spacious"})
            dlg._density_chips["compact"].click()
            self.assertEqual(settings_store.get_device_card_density(), "compact")
            self.assertTrue(getattr(dlg, "_density_changed", False))
            dlg._density_chips["standard"].click()
            self.assertEqual(settings_store.get_device_card_density(), "standard")
            # 只有切到不同档位才标记需要重排
            self.assertFalse(getattr(dlg, "_density_changed", False))
        finally:
            dlg.deleteLater()

    def _right_edge(self, dlg, widget, item):
        return widget.mapTo(item, widget.rect().topRight()).x()

    def test_density_chips_right_aligned_with_other_rows(self):
        """主界面分布 chips 与主题色/外观颜色尾端控件同缘右对齐。"""
        dlg = SettingsDialog(None, devices=[])
        dlg.resize(720, 520)
        dlg.show()
        QApplication.processEvents()
        try:
            last_chip = dlg._density_chips["spacious"]
            self.assertEqual(
                self._right_edge(dlg, last_chip, dlg._density_item),
                self._right_edge(dlg, dlg._custom_swatch, dlg._color_item))
            self.assertEqual(
                self._right_edge(dlg, dlg._bg_swatch, dlg._look_item),
                self._right_edge(dlg, dlg._custom_swatch, dlg._color_item))
        finally:
            dlg.hide()
            dlg.deleteLater()

    def test_density_chips_use_preset_chip_style(self):
        """密度选项与主题色/底色预设共用同一套 chip 样式（含选中态）。"""
        dlg = SettingsDialog(None, devices=[])
        try:
            qss = dlg._density_chips["standard"].styleSheet()
            self.assertIn("QPushButton:checked", qss)
            self.assertIn("border-radius: 8px", qss)
        finally:
            dlg.deleteLater()

    def test_density_item_matches_other_cards(self):
        """主界面分布卡片白底/标题/描述样式必须与其他设置项一致。

        此前 _apply_styles 的 item/label/desc 三个列表都漏了 density，
        导致该行没有白色卡片底、描述文字字体与颜色和别行不同。
        """
        from mihomehub.ui.si_theme import SiColors
        dlg = SettingsDialog(None, devices=[])
        try:
            self.assertIn(f"background: {SiColors.CARD}", dlg._density_item.styleSheet())
            self.assertIn("border-radius: 10px", dlg._density_item.styleSheet())
            label_qss = dlg._density_label.styleSheet()
            self.assertIn("font-size: 10pt", label_qss)
            self.assertIn(f"color: {SiColors.TEXT_PRIMARY}", label_qss)
            desc_qss = dlg._density_desc.styleSheet()
            self.assertIn("font-size: 8pt", desc_qss)
            self.assertIn(f"color: {SiColors.TEXT_SECONDARY}", desc_qss)
        finally:
            dlg.deleteLater()

    def _right_x(self, dlg, widget):
        return widget.mapTo(dlg, widget.rect().topRight()).x()

    def test_color_and_bg_rows_internal_right_alignment(self):
        """主题色与外观颜色两行右端元素逐个纵向对齐。

        两行右端都锚定在色块上；行间距统一 8px 后，末位色块
        （蓝色/暖沙）与「自定义」标签的右缘必须两两相等。
        """
        dlg = SettingsDialog(None, devices=[])
        dlg.resize(720, 520)
        dlg.show()
        QApplication.processEvents()
        try:
            blue = dlg._color_buttons["blue"]
            warm_sand = dlg._bg_buttons["#F1E7D8"]
            self.assertEqual(self._right_x(dlg, blue),
                             self._right_x(dlg, warm_sand),
                             "蓝色与暖沙未纵向对齐")
            self.assertEqual(self._right_x(dlg, dlg._custom_label),
                             self._right_x(dlg, dlg._bg_swatch) - 20 - 8,
                             "两个「自定义」标签未对齐")
            self.assertEqual(self._right_x(dlg, dlg._custom_swatch),
                             self._right_x(dlg, dlg._bg_swatch),
                             "两个自定义色块未对齐")
            # 密度行末位 chip 也应与两行色块同缘
            self.assertEqual(self._right_x(dlg, dlg._density_chips["spacious"]),
                             self._right_x(dlg, dlg._bg_swatch))
        finally:
            dlg.hide()
            dlg.deleteLater()

    def test_theme_custom_swatch_ring_visible_against_fill(self):
        """主题色自定义选中环不能与填充同色（否则环隐形）。"""
        dlg = SettingsDialog(None, devices=[])
        try:
            # 选一个自定义色：全局强调色变成该色，选中环必须仍可辨认
            for custom in ("#111111", "#FFEE00", "#00AAFF"):
                dlg._custom_edit.setText(custom)
                dlg._commit_custom_color()
                style = dlg._custom_swatch.styleSheet()
                self.assertIn("border: 2px solid", style)
                border = style.split("border: 2px solid ")[1].split(";")[0]
                fill = style.split("background: ")[1].split(";")[0]
                self.assertNotEqual(border.lower(), fill.lower(),
                                    f"环色与填充同色: {custom}")
        finally:
            dlg.deleteLater()


class MainWindowDensityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for target, kwargs in (
            ("mihomehub.core._json_store.data_file",
             {"side_effect": lambda n: Path(self.temp.name) / n}),
            ("mihomehub.core._json_store.data_dir",
             {"return_value": Path(self.temp.name)}),
            ("mihomehub.core.availability.NetworkMonitor", {"new": Monitor}),
            ("mihomehub.ui.main_window.MijiaService", {"return_value": Mock()}),
            ("mihomehub.ui.main_window.JobExecutor", {"return_value": Mock()}),
            ("PySide6.QtWidgets.QSystemTrayIcon.show", {}),
        ):
            p = patch(target, **kwargs)
            p.start()
            self.addCleanup(p.stop)
        self.window = MainWindow()
        self.addCleanup(self._teardown_window)
        self.window._all_devices = [
            DeviceInfo(f"d{i}", f"设备{i}", "test.light.test", "家", "客厅", True)
            for i in range(12)
        ]
        self.window._current_home = _ALL_HOMES
        self.window._current_room = _ALL_ROOMS
        self.window.show()
        self.app.processEvents()

    def _teardown_window(self):
        for t in (self.window._poll_timer, self.window._metrics_timer):
            t.stop()
        if getattr(self.window, "_tray", None) is not None:
            try:
                self.window._tray._tray.hide()
            except Exception:
                pass
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def _card_sizes(self):
        return sorted({(c.width(), c.height())
                       for c in self.window._cards.values()})

    def test_cards_use_fixed_density_size_after_rebuild_and_relayout(self):
        settings_store.set_device_card_density("standard")
        w, h = _CARD_DENSITY_SIZES["standard"]
        self.window.resize(1600, 820)
        self.app.processEvents()
        self.window._rebuild_grid()
        self.app.processEvents()
        self.assertEqual(self._card_sizes(), [(w, h)])

        # 触发重排路径（列数变化），卡片仍保持固定尺寸不拉伸
        self.window._grid_columns += 3
        self.window._on_resize_settled()
        self.app.processEvents()
        self.assertEqual(self._card_sizes(), [(w, h)])
        # 重排后网格需求宽度不超过宿主宽度（右列不被裁）
        grid_w = sum(_CARD_DENSITY_SIZES["standard"][0]
                     for _ in range(self.window._grid_columns)) \
            + (self.window._grid_columns - 1) * 8
        self.assertLessEqual(grid_w, self.window._scroll.viewport().width())

    def test_density_change_applies_new_fixed_size(self):
        self.window.resize(1600, 820)
        self.app.processEvents()
        settings_store.set_device_card_density("spacious")
        self.window._rebuild_grid()
        self.app.processEvents()
        w, h = _CARD_DENSITY_SIZES["spacious"]
        self.assertEqual(self._card_sizes(), [(w, h)])
        settings_store.set_device_card_density("compact")
        self.window._rebuild_grid()
        self.app.processEvents()
        w, h = _CARD_DENSITY_SIZES["compact"]
        self.assertEqual(self._card_sizes(), [(w, h)])

    def test_dialog_density_live_preview_and_cancel_restore(self):
        """设置页密度点击即实时预览（不点保存也生效），取消后还原。

        与主题色同语义：_on_density_selected 经 win.preview_density
        落档位并重排现有卡片；done(Rejected) 写回原档位并还原布局。
        """
        from PySide6.QtWidgets import QDialog
        original = settings_store.get_device_card_density()
        self.window.resize(1600, 820)
        self.app.processEvents()
        self.window._rebuild_grid()
        self.app.processEvents()
        before = self._card_sizes()

        dlg = SettingsDialog(self.window, devices=self.window._all_devices)
        try:
            other = "compact" if original != "compact" else "spacious"
            dlg._density_chips[other].click()
            # 不点保存：store 已实时切换，主窗卡片尺寸已按新档位重排
            self.assertEqual(settings_store.get_device_card_density(), other)
            self.assertNotEqual(self._card_sizes(), before)
            self.assertTrue(dlg._density_changed)

            dlg.done(QDialog.DialogCode.Rejected)
            self.app.processEvents()
            # 取消：档位与卡片尺寸还原为打开前状态
            self.assertEqual(settings_store.get_device_card_density(), original)
            self.assertEqual(self._card_sizes(), before)
        finally:
            dlg.deleteLater()
            self.app.processEvents()
            settings_store.set_device_card_density(original)


if __name__ == "__main__":
    unittest.main()
