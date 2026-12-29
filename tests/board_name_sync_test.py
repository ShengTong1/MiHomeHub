# -*- coding: utf-8 -*-
"""回归：桌面卡片左上角标题必须跟随卡片名（含桌面管理改名后）。

此前 _update_title 固定用 _BOARD_TITLE 常量，每次设备刷新都会把
改名后的标题打回「桌面卡片」；折叠横条标题同理。
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from mihomehub.core import boards_store


class BoardNameSyncTest(unittest.TestCase):
    def _host(self, temp):
        store_patch = patch('mihomehub.core._json_store.data_file',
                            side_effect=lambda name: Path(temp) / name)
        self.addCleanup(store_patch.stop)
        store_patch.start()
        self.addCleanup(lambda: boards_store.invalidate())

        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])

        from mihomehub.ui.board_host import BoardHost
        host = BoardHost(SimpleNamespace(), SimpleNamespace(submit=Mock()), None)
        return app, host

    def test_title_follows_board_name_after_device_refresh(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app, host = self._host(temp.name)

        meta = host.create_board("我的卡片一", [], None)
        w = host.board(meta["id"])
        self.assertIsNotNone(w)
        app.processEvents()

        # 桌面管理改名
        host.rename_board(meta["id"], "1")
        app.processEvents()
        self.assertIn("1", w._title.text(), "改名后面板标题未更新")

        # 设备刷新（无设备也走 _update_title）
        w.set_devices([], {})
        app.processEvents()
        self.assertIn("1", w._title.text(),
                      "设备刷新把标题打回了 _BOARD_TITLE 常量")

        # 折叠横条标题同源
        self.assertEqual(w._bar_title.text(), "1")

    def test_startup_uses_layout_name(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store_patch = patch('mihomehub.core._json_store.data_file',
                            side_effect=lambda name: Path(temp.name) / name)
        self.addCleanup(store_patch.stop)
        store_patch.start()
        self.addCleanup(lambda: boards_store.invalidate())
        boards_store.load()
        boards_store.rename("default", "1")
        boards_store.invalidate()

        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])

        from mihomehub.ui.board_host import BoardHost
        host = BoardHost(SimpleNamespace(), SimpleNamespace(submit=Mock()), None)
        w = host.board("default")
        self.assertIsNotNone(w)
        self.assertIn("1", w._title.text(), "启动时未按布局文件名初始化标题")
        w.set_devices([], {})
        app.processEvents()
        self.assertIn("1", w._title.text())


if __name__ == "__main__":
    unittest.main()
