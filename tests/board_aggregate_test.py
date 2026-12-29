# -*- coding: utf-8 -*-
"""折叠横条的聚合状态条：窄条放不下逐台状态点时不得抛异常。

回归 `_AggregateBar.__init__` 曾裸名引用 store / board_id / name（照抄
WidgetsBoard.__init__ 签名留下的死代码），导致「窄卡片 + 多设备」时
_sync_dots 走聚合分支必抛 NameError，状态条整条不渲染。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication


class AggregateBarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch("mihomehub.core._json_store.data_dir",
                            return_value=Path(self._tmp.name))
        self._patch.start()
        from mihomehub.core.jobs import JobExecutor
        from mihomehub.core.models import DeviceInfo
        from mihomehub.ui.widgets_board import WidgetsBoard
        self.DeviceInfo = DeviceInfo
        self.WidgetsBoard = WidgetsBoard
        self.jobs = JobExecutor()

        class _FakeSvc:
            pass

        self.board = WidgetsBoard(_FakeSvc(), self.jobs, None)

    def tearDown(self):
        self.board.deleteLater()
        self.jobs.shutdown()
        self._patch.stop()
        self._tmp.cleanup()

    def _collapse_with(self, count: int, width: int) -> None:
        """塞 count 台设备并把横条收成 width 宽的细条。"""
        devs = [self.DeviceInfo(f"d{i}", f"灯{i}", "yeelink.light.ceiling1",
                                "我的家", "客厅", True) for i in range(count)]
        self.board.set_devices(devs, {})
        self.board._dids = [d.did for d in devs]
        self.board._collapsed = True
        self.board.setMinimumSize(0, 0)
        self.board.resize(width, 32)

    def test_aggregate_bar_constructs_without_store(self):
        """聚合条只吃 parent，不该需要 store / board_id / 卡片名。"""
        from mihomehub.ui.widgets_board import _AggregateBar
        bar = _AggregateBar(None)
        self.assertEqual(bar._states, [])
        self.assertIsNone(bar._palette)
        bar.deleteLater()

    def test_narrow_bar_falls_back_to_aggregate(self):
        """宽度不足时 _dot_plan 返回 None，_sync_dots 必须走聚合条且不抛。"""
        from mihomehub.ui.widgets_board import _AggregateBar
        self._collapse_with(10, 120)
        self.assertIsNone(self.board._dot_plan(10), "120px 放不下 10 台状态点")

        self.board._sync_dots()  # 修复前此处抛 NameError: name 'store' is not defined

        bars = self.board._dot_host.findChildren(_AggregateBar)
        self.assertEqual(len(bars), 1)
        self.assertEqual(len(bars[0]._states), 10)
        self.assertIsNotNone(bars[0]._palette)
        self.assertEqual(self.board._dot_lay.count(), 1)

    def test_aggregate_states_follow_device_power(self):
        """聚合条每段颜色来自 (开合状态, 在线) 二元组。"""
        from mihomehub.ui.widgets_board import _AggregateBar
        self._collapse_with(8, 110)
        self.board._known_power = {f"d{i}": (i % 2 == 0) for i in range(8)}
        self.board._sync_dots()

        bar = self.board._dot_host.findChildren(_AggregateBar)[0]
        self.assertEqual([s for s, _ in bar._states],
                         [True, False] * 4)


if __name__ == "__main__":
    unittest.main()
