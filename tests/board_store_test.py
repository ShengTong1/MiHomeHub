# SPDX-License-Identifier: GPL-3.0-or-later
"""桌面卡片持久化与 WidgetsBoard 构造冒烟。

board_store 落到临时目录，验证默认值、取值范围钳制、设备/场景/混排顺序
往返，以及 WidgetsBoard 能在离屏下构造并接收开关状态不崩。
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mihomehub.core import board_store


class BoardStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch('mihomehub.core._json_store.data_dir',
                            return_value=Path(self._tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_defaults(self):
        self.assertFalse(board_store.get_enabled())
        self.assertAlmostEqual(board_store.get_opacity(), 0.92, places=2)
        self.assertFalse(board_store.get_topmost())
        self.assertFalse(board_store.get_collapsed())
        self.assertFalse(board_store.get_locked())
        self.assertIsNone(board_store.get_bg())
        self.assertEqual(board_store.load_devices(), [])
        self.assertEqual(board_store.load_order(), [])

    def test_legacy_layout_ignores_retired_settings(self):
        from mihomehub.core import boards_store
        path = Path(self._tmp.name) / 'board-layout.json'
        path.write_text(json.dumps({
            'version': 1,
            'appearance': {'blur': True, 'bg': '#101010'},
            'boards': [{'id': 'old', 'settings': {
                'columns': 9, 'blur': True, 'icon_sizes': {'a': 44},
                'devices': ['a'], 'width': 420,
            }}],
        }), encoding='utf8')
        boards_store.invalidate()
        try:
            settings = boards_store.get('old')['settings']
            self.assertTrue({'columns', 'icon_sizes', 'blur'}.isdisjoint(settings))
            self.assertEqual(boards_store.get_appearance(), {'bg': '#101010'})
            view = boards_store.BoardStoreView('old')
            self.assertEqual(view.get_width(), 420)
            self.assertEqual(view.load_devices(), ['a'])
            view.set_radius(20)
            saved = json.loads(path.read_text(encoding='utf8'))
            self.assertNotIn('blur', saved['appearance'])
            self.assertTrue({'columns', 'icon_sizes', 'blur'}.isdisjoint(saved['boards'][0]['settings']))
        finally:
            boards_store.invalidate()

    def test_opacity_clamped(self):
        board_store.set_opacity(5.0)
        self.assertAlmostEqual(board_store.get_opacity(), 1.00, places=2)
        board_store.set_opacity(0.0)
        self.assertAlmostEqual(board_store.get_opacity(), 0.30, places=2)

    def test_devices_roundtrip(self):
        board_store.save_devices(["a", "b", "c"])
        self.assertEqual(board_store.load_devices(), ["a", "b", "c"])

    def test_order_roundtrip(self):
        order = [{"type": "device", "id": "a"}, {"type": "device", "id": "b"}]
        board_store.save_order(order)
        self.assertEqual(board_store.load_order(), order)

    def test_bg_invalid_is_rejected_keeps_previous(self):
        board_store.set_bg("#112233")
        self.assertEqual(board_store.get_bg(), "#112233")
        # 非法输入不写盘：保留上一次的有效值，不把配色改坏
        board_store.set_bg("not-a-color")
        self.assertEqual(board_store.get_bg(), "#112233")
        # 显式 None 才回到跟随主题
        board_store.set_bg(None)
        self.assertIsNone(board_store.get_bg())

    def test_enabled_toggle_persists(self):
        board_store.set_enabled(True)
        self.assertTrue(board_store.get_enabled())
        board_store.set_enabled(False)
        self.assertFalse(board_store.get_enabled())

    def test_geometry_roundtrip(self):
        board_store.set_geometry(10, 20, 300, 120)
        self.assertEqual(board_store.get_geometry(), (10, 20, 300, 120))


class WidgetsBoardSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_construct_and_apply_power(self):
        from mihomehub.core.jobs import JobExecutor, PRIORITY_CONTROL
        from mihomehub.ui.widgets_board import WidgetsBoard

        class _FakeSvc:
            pass

        jobs = JobExecutor()
        try:
            board = WidgetsBoard(_FakeSvc(), jobs, None)
            # 三个对外信号必须齐备
            self.assertTrue(hasattr(board, 'manage_requested'))
            self.assertTrue(hasattr(board, 'open_device_requested'))
            self.assertTrue(hasattr(board, 'power_changed'))
            # apply_power_states 对未跟踪设备应安全忽略
            board.apply_power_states({"unknown-did": True})
            board.retheme()
            board.deleteLater()
        finally:
            jobs.shutdown()

    def test_priority_constants(self):
        from mihomehub.core import jobs
        self.assertEqual(jobs.PRIORITY_CONTROL, 0)
        self.assertEqual(jobs.PRIORITY_DATA, 1)
        self.assertEqual(jobs.PRIORITY_IDLE, 2)


if __name__ == '__main__':
    unittest.main()
