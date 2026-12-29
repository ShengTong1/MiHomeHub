# -*- coding: utf-8 -*-
"""回归：桌面卡片右键删除后，已打开的桌面管理列表必须实时刷新。

2026-12 之前 BoardHost._delete_board 先删存储再关窗口，窗口 close 经
BoardStoreView 保存几何抛 KeyError 中断，boards_changed 不发，列表残留。
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from mihomehub.core import boards_store


class BoardDeleteSyncTest(unittest.TestCase):
    def test_card_delete_refreshes_open_board_list(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store_patch = patch('mihomehub.core._json_store.data_file',
                            side_effect=lambda name: Path(temp.name) / name)
        self.addCleanup(store_patch.stop)
        store_patch.start()
        # 全量回归时前面测试可能已用真实数据目录填充 boards_store 的模块级
        # 缓存；patch 后必须先失效，否则 load() 命中旧缓存（单跑无此问题）。
        boards_store.invalidate()
        self.addCleanup(lambda: boards_store.invalidate())

        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])

        from mihomehub.ui.board_host import BoardHost
        from mihomehub.ui.board_list_dialog import BoardListDialog

        host = BoardHost(SimpleNamespace(), SimpleNamespace(submit=Mock()), None)
        dlg = BoardListDialog(host, [], None)
        self.addCleanup(dlg.deleteLater)

        meta = host.create_board("桌面卡片2", [], None)
        app.processEvents()
        self.assertEqual(dlg._rows_host.count() - 1, 2)

        # 模拟桌面卡片右键删除（delete_requested -> BoardHost._delete_board）
        w = host.board(meta["id"])
        self.assertIsNotNone(w)
        w.delete_requested.emit(w.board_id)
        app.processEvents()

        self.assertEqual(boards_store.board_ids(), ["default"])
        self.assertEqual(dlg._rows_host.count() - 1, 1)
        self.assertEqual(dlg._count_lbl.text(), "共 1 张")


if __name__ == "__main__":
    unittest.main()
