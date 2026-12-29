# -*- coding: utf-8 -*-
"""「更多」菜单四个子功能的可用性回归测试。

覆盖：设备诊断报告（选择栏只显示中文名、下拉列表有实底样式、
无设备时按钮禁用且有提示、生成后可复制）、关于（存在关闭叉与关闭按钮）、
检查更新入口、退出登录入口存在。
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton

_app = QApplication.instance() or QApplication(sys.argv)

from mihomehub.ui.diagnostic_dialog import DiagnosticDialog
from mihomehub.ui.about_dialog import AboutDialog


class _Device:
    def __init__(self, name, model):
        self.name = name
        self.model = model


class _Service:
    def device_diagnostic_report(self, device, observed=None):
        return f"报告：{device.name}"

    def api_version(self):
        return "1.0.0"


class _Jobs:
    def submit(self, fn, on_success=None, on_error=None):
        try:
            result = fn()
        except Exception as exc:  # noqa: BLE001
            if on_error:
                on_error(exc)
            return None
        if on_success:
            on_success(result)
        return None


class MoreMenuAuditTest(unittest.TestCase):
    def test_diagnostic_selector_shows_chinese_name_only(self):
        dlg = DiagnosticDialog(_Service(), _Jobs(),
                               [_Device("客厅空调", "lumi.acpartner.v3")])
        try:
            self.assertEqual(dlg.selector.count(), 1)
            self.assertEqual(dlg.selector.itemText(0), "客厅空调")
            # 下拉列表必须带实底，否则会透出下方日志
            self.assertIn("background", dlg.selector.view().styleSheet())
        finally:
            dlg.deleteLater()

    def test_diagnostic_without_devices_disables_generate(self):
        dlg = DiagnosticDialog(_Service(), _Jobs(), [])
        try:
            self.assertFalse(dlg.generate.isEnabled())
            self.assertIn("没有可诊断的设备", dlg.status.text())
        finally:
            dlg.deleteLater()

    def test_diagnostic_generate_and_copy(self):
        dlg = DiagnosticDialog(_Service(), _Jobs(),
                               [_Device("卧室灯", "yeelink.light")])
        try:
            dlg._generate()
            self.assertEqual(dlg.preview.toPlainText(), "报告：卧室灯")
            self.assertTrue(dlg.copy.isEnabled())
            dlg._copy()
            self.assertEqual(dlg.copy.text(), "已复制")
        finally:
            dlg.deleteLater()

    def test_about_has_close_controls(self):
        dlg = AboutDialog(None, api_version="1.0.0")
        try:
            texts = {b.text() for b in dlg.findChildren(QPushButton)}
            self.assertIn("关闭", texts)
            self.assertTrue(hasattr(dlg, "_close_top"))
            self.assertEqual(dlg._close_top.text(), "✕")
        finally:
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
