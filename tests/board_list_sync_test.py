# SPDX-License-Identifier: GPL-3.0-or-later
"""桌面卡片列表必须与卡片状态保持一致。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel

from mihomehub.core import boards_store


class _Host:
    """BoardHost 的最小可观测替身。"""

    class _SignalOwner(QObject):
        boards_changed = Signal()

    def __init__(self):
        self._signals = self._SignalOwner()
        self.boards_changed = self._signals.boards_changed
        self.created = []
        self.renamed = []
        self.deleted = []

    def create_board(self, name, dids=None, binding=None):
        board = boards_store.create(name, dids, binding)
        self.created.append(board)
        self.boards_changed.emit()
        return board

    def resize_to_content(self, bid):
        self.resized = bid

    def rename_board(self, bid, name):
        boards_store.rename(bid, name)
        self.renamed.append((bid, name))
        self.boards_changed.emit()

    def delete_board(self, bid):
        boards_store.delete(bid)
        self.deleted.append(bid)
        self.boards_changed.emit()

    def set_board_visible(self, bid, visible):
        boards_store.set_enabled(bid, visible)
        self.boards_changed.emit()

    def show_all(self, visible):
        pass


class BoardListSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = patch("mihomehub.core._json_store.data_dir",
                           return_value=Path(self.tmp.name))
        self.patch.start()
        boards_store.invalidate()
        self.host = _Host()

    def tearDown(self):
        self.patch.stop()
        boards_store.invalidate()
        self.tmp.cleanup()

    def _dialog(self):
        from mihomehub.ui.board_list_dialog import BoardListDialog
        return BoardListDialog(self.host, [], None)

    def _row_names(self, dialog):
        names = []
        for index in range(dialog._rows_host.count()):
            row = dialog._rows_host.itemAt(index).widget()
            if row is not None:
                if row.objectName() != "boardRow":
                    continue
                label = row.findChild(QLabel, "boardName")
                if label is not None:
                    names.append(label.text())
        return names

    def _remove_default(self):
        boards_store.delete("default")
        boards_store.invalidate()

    def test_row_uses_live_card_name_and_refreshes_after_rename(self):
        boards_store.load()
        board = boards_store.create("旧名字")
        self._remove_default()
        dialog = self._dialog()
        try:
            self.assertIn("旧名字", self._row_names(dialog))
            # 模拟桌面卡片侧直接修改存储（而非管理列表的重命名按钮）。
            boards_store.rename(board["id"], "桌面新名字")
            # 外部入口完成重命名后发送宿主统一变更信号。
            self.host.boards_changed.emit()
            self.app.processEvents()
            self.assertIn("桌面新名字", self._row_names(dialog))
            self.assertNotIn("旧名字", self._row_names(dialog))
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_external_delete_rebuilds_management_rows_immediately(self):
        boards_store.load()
        first = boards_store.create("保留卡片")
        removed = boards_store.create("将被删除")
        self._remove_default()
        dialog = self._dialog()
        try:
            self.assertIn("将被删除", self._row_names(dialog))
            self.host.delete_board(removed["id"])
            self.app.processEvents()
            self.assertIn("保留卡片", self._row_names(dialog))
            self.assertNotIn("将被删除", self._row_names(dialog))
            self.assertEqual(dialog._count_lbl.text(), "共 1 张")
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_real_host_card_delete_syncs_rows(self):
        """真实 BoardHost 链路：卡片右键 delete_requested -> 桌面管理同步。

        回归：BoardHost._delete_board 调用不存在的 self.refresh()，
        AttributeError 中断信号发射，桌面管理收不到 boards_changed。
        """
        from unittest.mock import MagicMock

        from mihomehub.ui.board_host import BoardHost

        boards_store.load()
        keep = boards_store.create("保留卡片")
        removed = boards_store.create("将被删除")
        self._remove_default()
        host = BoardHost(MagicMock(), MagicMock())
        self.host = host  # 让 _dialog() 连接到真实宿主的 boards_changed
        dialog = self._dialog()
        try:
            self.assertIn("将被删除", self._row_names(dialog))
            # 模拟卡片右键“删除”走的信号链（emit 携带板 id）
            w = host._boards.get(removed["id"])
            self.assertIsNotNone(w)
            w.delete_requested.emit(removed["id"])
            self.app.processEvents()
            self.assertIn("保留卡片", self._row_names(dialog))
            self.assertNotIn("将被删除", self._row_names(dialog))
            self.assertEqual(dialog._count_lbl.text(), "共 1 张")
            self.assertNotIn(keep["id"], ["将被删除"])
        finally:
            for w in list(host._boards.values()):
                w.close()
                w.deleteLater()
            dialog.close()
            dialog.deleteLater()

    def test_plus_creates_window_without_intermediate_new_board_dialog(self):
        dialog = self._dialog()
        try:
            dialog._add_btn.click()
            self.app.processEvents()
            self.assertEqual(dialog._count_lbl.text(), "共 2 张")
            self.app.processEvents()
            self.assertIn("桌面卡片2", self._row_names(dialog))
        finally:
            dialog.close()
            dialog.deleteLater()
        self.assertEqual(len(self.host.created), 1)
        self.assertEqual(self.host.created[0]["name"], "桌面卡片2")
        self.assertEqual(self.host.resized, self.host.created[0]["id"])


if __name__ == "__main__":
    unittest.main()
