# SPDX-License-Identifier: GPL-3.0-or-later
"""桌面卡片设置页回归测试：三档背景色、强调色、设备图标行不撑宽。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from mihomehub.core import board_store
from mihomehub.core.models import DeviceInfo
from mihomehub.ui.board_settings_page import BoardSettingsPage


_app = QApplication.instance() or QApplication([])


class BoardSettingsPageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch('mihomehub.core._json_store.data_dir',
                            return_value=Path(self._tmp.name))
        self._patch.start()
        self._devices = [
            DeviceInfo(did='d1', name='客厅的小米电视 S Pro 85 RGB-Mini LED 2027',
                       model='m', home_name='客厅', room_name='客厅', online=True),
            DeviceInfo(did='d2', name='米家显示器挂灯2', model='m',
                       home_name='卧室', room_name='卧室', online=True),
        ]
        self.page = BoardSettingsPage(self._devices)

    def tearDown(self):
        self.page.deleteLater()
        self._patch.stop()
        self._tmp.cleanup()

    def test_background_has_only_three_presets(self):
        self.assertEqual(set(self.page._bg_buttons), {'#000000', '#ffffff', '#f5f1e8'})

    def test_background_changes_emit_and_persist(self):
        seen = []
        self.page.background_changed.connect(seen.append)
        self.page._on_bg('#000000')
        self.assertEqual(board_store.get_bg(), '#000000')
        self.assertEqual(seen, ['#000000'])

    def test_accent_presets_emit_and_persist(self):
        seen = []
        self.page.accent_changed.connect(seen.append)
        self.page._on_accent('#3b82f6')
        self.assertEqual(board_store.get_accent(), '#3b82f6')
        self.assertEqual(seen, ['#3b82f6'])
        self.page._on_accent(None)
        self.assertIsNone(board_store.get_accent())

    def test_long_device_name_does_not_force_page_wider_than_view(self):
        # 设置页自身的最小宽度必须能放进 1160 逻辑像素的主窗口
        self.assertLessEqual(self.page.minimumSizeHint().width(), 1100)


if __name__ == '__main__':
    unittest.main()
