# -*- coding: utf-8 -*-
"""在线状态合并与卡片副标题富文本的回归测试。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mihomehub.core.service import MijiaService, merge_device_entries  # noqa: E402


class MergeDeviceEntriesTest(unittest.TestCase):
    def test_duplicate_did_keeps_order_and_or_online(self):
        rows = [
            {"did": "a", "name": "净化器", "isOnline": False, "model": "m1"},
            {"did": "b", "name": "台灯", "isOnline": False},
            {"did": "a", "isOnline": True, "spec_type": "s1"},
        ]
        merged = merge_device_entries(rows)
        self.assertEqual([d["did"] for d in merged], ["a", "b"])
        self.assertTrue(merged[0]["isOnline"])
        self.assertEqual(merged[0]["name"], "净化器")
        self.assertEqual(merged[0]["spec_type"], "s1")

    def test_later_empty_fields_do_not_override(self):
        rows = [
            {"did": "a", "name": "客厅灯", "model": "m"},
            {"did": "a", "name": "", "model": "", "isOnline": True},
        ]
        merged = merge_device_entries(rows)
        self.assertEqual(merged[0]["name"], "客厅灯")
        self.assertEqual(merged[0]["model"], "m")

    def test_missing_did_is_dropped(self):
        self.assertEqual(merge_device_entries([{"name": "无 did"}]), [])


class MetricLineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch("mihomehub.core._json_store.data_dir",
                            return_value=Path(self._tmp.name))
        self._patch.start()
        from mihomehub.core.jobs import JobExecutor
        from mihomehub.ui.widgets_board import WidgetsBoard, _MetricLine

        class _FakeSvc:
            pass

        self.jobs = JobExecutor()
        self.board = WidgetsBoard(_FakeSvc(), self.jobs, None)
        self.line = _MetricLine(self.board)

    def tearDown(self):
        self.line.deleteLater()
        self.board.deleteLater()
        self.jobs.shutdown()
        self._patch.stop()
        self._tmp.cleanup()

    def test_parse_room_and_values(self):
        self.line.set_text("主卧 | 23.5°C 45%")
        prefix, tokens = self.line._parts()
        self.assertEqual(prefix, "主卧")
        self.assertEqual(tokens, [("23.5", "°C"), ("45", "%")])

    def test_parse_without_room(self):
        self.line.set_text("27%")
        self.assertEqual(self.line._parts(), ("", [("27", "%")]))

    def test_unit_colors(self):
        self.assertEqual(self.line._unit_color("°C"), "#E0894C")
        self.assertEqual(self.line._unit_color("%"), "#5AA6E0")
        self.assertNotEqual(self.line._unit_color(""), "#E0894C")

    def test_paint_survives_empty_and_long_text(self):
        for text in ("", "离线", "超长房间名字测试 | 123.4°C 100% 9999K"):
            self.line.set_text(text)
            self.line.resize(120, 18)
            self.line.grab()  # 触发 paintEvent，不应抛异常


class OfflineProbeTest(unittest.TestCase):
    def setUp(self):
        self.service = object.__new__(MijiaService)
        self.api = self.service._api = Mock()
        self.api.get_shared_devices_list.return_value = []

    def test_cached_success_cannot_override_offline(self):
        self.api.get_devices_list.return_value = [{"did": "p1", "isOnline": False}]
        self.api.get_devices_prop.return_value = [{"did": "p1", "code": 0, "value": True}]
        self.assertEqual(self.service.refresh_online_flags(), {"p1": False})
        self.api.get_devices_prop.assert_not_called()

    def test_unrecognized_status_is_unknown(self):
        self.api.get_devices_list.return_value = [{"did": "p1"}, {"did": "p2", "isOnline": "?"}]
        self.assertEqual(self.service.refresh_online_flags(), {"p1": None, "p2": None})

    def test_string_false_and_zero_are_offline(self):
        self.api.get_devices_list.return_value = [{"did": "p1", "isOnline": "false"}]
        self.api.get_shared_devices_list.return_value = [{"did": "p1", "isOnline": "0"}]
        self.assertEqual(self.service.refresh_online_flags(), {"p1": False})


if __name__ == "__main__":
    unittest.main()
