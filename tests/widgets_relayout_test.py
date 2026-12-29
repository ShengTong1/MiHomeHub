# -*- coding: utf-8 -*-
"""卡片换列时复用卡片，不重建（防卡顿/重影回归）。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication
from mihomehub.core.models import DeviceInfo
from mihomehub.ui.widgets_board import WidgetsBoard


class WidgetsRelayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.board = WidgetsBoard(Mock(), Mock())
        devs = [DeviceInfo(f"b{i}", f"灯{i}", "test.light.test", "家", "客厅", True)
                for i in range(6)]
        dids = [d.did for d in devs]
        self._p1 = patch("mihomehub.ui.widgets_board.board_store.load_devices",
                         return_value=list(dids))
        self._p2 = patch("mihomehub.ui.widgets_board.board_store.load_order",
                         return_value=[{"type": "device", "id": d} for d in dids])
        self._p1.start(); self._p2.start()
        self.addCleanup(self._p1.stop); self.addCleanup(self._p2.stop)
        self.board.set_devices(devs, {})
        self.board.show()
        self.app.processEvents()

    def tearDown(self):
        self.board.hide()
        self.board.deleteLater()
        self.app.processEvents()

    def test_relayout_reuses_cards(self):
        self.board._rebuild()
        self.app.processEvents()
        before = {did: id(card) for did, card in self.board._cards.items()}
        self.assertEqual(len(before), 6)
        for width in (1200, 620, 980):
            self.board._manual_width = width
            self.board._relayout_grid()
            self.app.processEvents()
            after = {did: id(card) for did, card in self.board._cards.items()}
            self.assertEqual(before, after)
            self.assertEqual(self.board._grid.count(), 6)


if __name__ == "__main__":
    unittest.main()
