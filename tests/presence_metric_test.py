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
    """云端 isOnline 滞后时的只读探测兜底。"""

    def _service(self, specs, rets):
        service = object.__new__(MijiaService)
        service._api = Mock()
        service._api.get_devices_prop.return_value = rets
        service._specs_for = lambda _dids: specs
        return service

    @staticmethod
    def _spec(did):
        return {did: {"properties": [
            {"name": "power", "rw": "rw", "method": {"siid": 2, "piid": 1}},
        ]}}

    def test_readable_property_reports_online(self):
        service = self._service(
            self._spec("p1"),
            [{"did": "p1", "siid": 2, "piid": 1, "code": 0, "value": True}])
        self.assertEqual(service._probe_offline_dids(["p1"]), {"p1"})

    def test_error_code_keeps_offline(self):
        service = self._service(
            self._spec("p1"),
            [{"did": "p1", "siid": 2, "piid": 1, "code": -704042011}])
        self.assertEqual(service._probe_offline_dids(["p1"]), set())

    def test_spec_lookup_failure_is_silent(self):
        service = object.__new__(MijiaService)
        service._api = Mock()

        def boom(_dids):
            raise RuntimeError("network")

        service._specs_for = boom
        self.assertEqual(service._probe_offline_dids(["p1"]), set())


if __name__ == "__main__":
    unittest.main()
