# -*- coding: utf-8 -*-
"""列数变化时复用卡片重排，不销毁重建（防卡顿/重影的回归测试）。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
from mihomehub.core.models import DeviceInfo
from mihomehub.ui.main_window import MainWindow, _ALL_HOMES, _ALL_ROOMS


class Monitor(QObject):
    changed = Signal(bool)
    online = True

    def check_now(self):
        pass


class GridRelayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for target, kwargs in (
            ("mihomehub.core._json_store.data_file",
             {"side_effect": lambda n: Path(self.temp.name) / n}),
            ("mihomehub.core._json_store.data_dir", {"return_value": Path(self.temp.name)}),
            ("mihomehub.core.availability.NetworkMonitor", {"new": Monitor}),
            ("mihomehub.ui.main_window.MijiaService", {"return_value": Mock()}),
            ("mihomehub.ui.main_window.JobExecutor", {"return_value": Mock()}),
            ("PySide6.QtWidgets.QSystemTrayIcon.show", {}),
        ):
            p = patch(target, **kwargs)
            p.start()
            self.addCleanup(p.stop)
        self.window = MainWindow()
        self.window._all_devices = [
            DeviceInfo(f"d{i}", f"设备{i}", "test.light.test", "家", "客厅", True)
            for i in range(12)
        ]
        self.window._current_home = _ALL_HOMES
        self.window._current_room = _ALL_ROOMS
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        for t in (self.window._poll_timer, self.window._metrics_timer):
            t.stop()
        self.window._tray._tray.hide()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def test_column_change_reuses_cards(self):
        self.window.resize(1700, 820)
        self.app.processEvents()
        self.window._rebuild_grid()
        self.app.processEvents()
        wide_cols = self.window._grid_columns
        self.assertGreaterEqual(wide_cols, 2)
        before = {did: id(card) for did, card in self.window._cards.items()}
        self.assertEqual(len(before), 12)

        # 制造列数变化：把已记录列数改成一个与实际宽度不符的值，
        # _on_resize_settled 会走「列数变了」的重排分支
        self.window._grid_columns = wide_cols + 3
        self.window.resize(760, 820)
        self.app.processEvents()
        self.window._on_resize_settled()
        self.app.processEvents()
        self.assertNotEqual(self.window._grid_columns, wide_cols + 3)
        after = {did: id(card) for did, card in self.window._cards.items()}
        # 卡片对象必须原样复用：重建会换新对象（id 变化）并拖慢拖动响应
        self.assertEqual(before, after)
        self.assertEqual(self.window._grid.count(), 12)

    def test_cards_shrink_when_window_narrows_without_column_change(self):
        """Same-column resize must not retain a stale fixed card width."""
        self.window.resize(1600, 820)
        self.app.processEvents()
        self.window._rebuild_grid()
        self.app.processEvents()

        # Force the normal relayout path, which historically called setFixedWidth.
        self.window._grid_columns += 1
        self.window._on_resize_settled()
        self.app.processEvents()
        cols = self.window._grid_columns
        self.assertGreaterEqual(cols, 2)

        # Narrow the window while preserving its column count. The old fixed
        # widths stayed at the previous viewport size and the last card clipped.
        for width in (1500, 1400, 1300, 1200):
            self.window.resize(width, 820)
            self.app.processEvents()
            self.window._on_resize_settled()
            self.app.processEvents()
            if self.window._grid_columns != cols:
                continue
            viewport_width = self.window._scroll.viewport().width()
            first_row = [self.window._cards[d.did]
                         for d in self.window._visible_devices()[:cols]]
            right_edge = max(card.geometry().right() for card in first_row)
            self.assertLessEqual(
                right_edge, self.window._grid_host.width() - 1,
                f"last card exceeds grid host at width={width}: "
                f"right={right_edge}, host={self.window._grid_host.width()}, "
                f"viewport={viewport_width}")


if __name__ == "__main__":
    unittest.main()
