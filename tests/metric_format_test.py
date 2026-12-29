# -*- coding: utf-8 -*-
"""卡片外显文案的量纲与可读性回归测试。"""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mihomehub.core.service import (  # noqa: E402
    _is_enum_property, format_metric, format_metrics_text, is_color_metric,
    is_displayable_metric,
)


class ColorMetricTest(unittest.TestCase):
    def test_packed_rgb_is_not_a_readable_card_value(self):
        self.assertTrue(is_color_metric("color"))
        self.assertTrue(is_color_metric("rgb"))
        self.assertTrue(is_color_metric("color-2"))
        self.assertFalse(is_color_metric("color-temperature"))
        self.assertFalse(is_displayable_metric("color", 0))

    def test_brightness_plus_rgb_no_longer_prints_bare_zero(self):
        # 旧实现把 color=0 拼成「1% 0」，卡片副标题像是坏了
        text = format_metrics_text({"brightness": 1, "color": 0})
        self.assertEqual(text, "亮度 1%")

    def test_rgb_formats_as_hex_when_asked_directly(self):
        self.assertEqual(format_metric("color", 0x12AB34), "#12AB34")
        self.assertEqual(format_metric("color", 0), "#000000")


class TemperatureMetricTest(unittest.TestCase):
    def test_zero_kelvin_is_hidden(self):
        self.assertFalse(is_displayable_metric("color-temperature", 0))
        self.assertTrue(is_displayable_metric("color-temperature", 2700))
        self.assertEqual(format_metrics_text(
            {"brightness": 40, "color-temperature": 0}), "亮度 40%")
        self.assertEqual(format_metrics_text(
            {"brightness": 40, "color-temperature": 2700}),
            "亮度 40% · 色温 2700K")


class EnumMetricTest(unittest.TestCase):
    def test_value_list_properties_are_not_numeric_metrics(self):
        self.assertTrue(_is_enum_property({"value-list": [{"value": 0}]}))
        self.assertTrue(_is_enum_property({"value_list": [{"value": 1}]}))
        self.assertFalse(_is_enum_property({"value-list": None}))

    def test_workbench_panel_imports_settings_store(self):
        # 回归：_emit_metrics 曾在函数内局部 import，模块级名字缺失，
        # 每次刷新都抛 NameError，卡片外显永远不更新。
        from mihomehub.ui import workbench_panel
        self.assertTrue(hasattr(workbench_panel, "settings_store"))


if __name__ == "__main__":
    unittest.main()
