# SPDX-License-Identifier: GPL-3.0-or-later
"""v2 自由度改造的回归测试：持久化字段、旧配置迁移、卡片运行时开关。"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mihomehub.core import board_store


class BoardStoreV2Test(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch('mihomehub.core._json_store.data_dir',
                            return_value=Path(self._tmp.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_new_defaults(self):
        self.assertEqual(board_store.get_card_size(), 'standard')
        self.assertEqual(board_store.get_radius(), 14)
        self.assertIsNone(board_store.get_accent())
        self.assertIsNone(board_store.get_bg_image())
        self.assertTrue(board_store.get_snap())
        self.assertTrue(board_store.get_show_room())
        self.assertTrue(board_store.get_show_metric())
        self.assertTrue(board_store.get_show_status())
        self.assertIsNone(board_store.get_height())

    def test_card_size_rejects_unknown(self):
        board_store.set_card_size('huge')
        self.assertEqual(board_store.get_card_size(), 'standard')
        board_store.set_card_size('large')
        self.assertEqual(board_store.get_card_size(), 'large')

    def test_radius_and_height_clamped(self):
        board_store.set_radius(999)
        self.assertEqual(board_store.get_radius(), 24)
        board_store.set_radius(1)
        self.assertEqual(board_store.get_radius(), 8)
        board_store.set_height(10)
        self.assertEqual(board_store.get_height(), 44)
        board_store.set_height(99999)
        self.assertEqual(board_store.get_height(), 2000)

    def test_accent_validation(self):
        board_store.set_accent('#12AB34')
        self.assertEqual(board_store.get_accent(), '#12ab34')
        board_store.set_accent('red')
        self.assertEqual(board_store.get_accent(), '#12ab34')
        board_store.set_accent(None)
        self.assertIsNone(board_store.get_accent())

    def test_filter_roundtrip(self):
        board_store.set_filter('我的家', '客厅')
        self.assertEqual(board_store.get_filter(), ('我的家', '客厅'))
        board_store.set_filter(None, None)
        self.assertEqual(board_store.get_filter(), (None, None))

    def test_v1_config_is_migrated(self):
        """旧版只写了 v1 字段：读入后补齐 v2 默认值且不丢原设置。"""
        path = Path(self._tmp.name) / 'board.json'
        path.write_text(json.dumps({
            'version': 1, 'enabled': True, 'columns': 4, 'opacity': 0.8,
            'icon_sizes': {'a': 44}, 'blur': True, 'width': 420,
            'topmost': True, 'bg': '#101010',
            'devices': ['a'], 'scenes': [], 'order': [],
        }), encoding='utf-8')
        self.assertTrue(board_store.get_enabled())
        self.assertEqual(board_store.get_width(), 420)
        self.assertEqual(board_store.get_bg(), '#101010')
        self.assertEqual(board_store.load_devices(), ['a'])
        # v2 默认值补齐
        self.assertEqual(board_store.get_card_size(), 'standard')
        self.assertEqual(board_store.get_radius(), 14)
        raw = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(raw['version'], 2)
        self.assertTrue({'columns', 'icon_sizes', 'blur'}.isdisjoint(raw))

    def test_future_version_is_ignored_safely(self):
        path = Path(self._tmp.name) / 'board.json'
        path.write_text(json.dumps({'version': 99, 'columns': 7}), encoding='utf-8')
        # 不认识的新版本按默认值启动，且不会被写坏
        self.assertIsNone(board_store.get_width())
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['version'], 99)

    def test_brand_prefix_is_localized(self):
        from mihomehub.core.models import DeviceInfo, humanize_device_name
        self.assertEqual(humanize_device_name('Xiaomi路由器AX3000T'), '小米路由器AX3000T')
        self.assertEqual(humanize_device_name('Mijia 空气净化器'), '米家 空气净化器')
        # 用户自己起的英文名不动
        self.assertEqual(humanize_device_name('Living Room Lamp'), 'Living Room Lamp')
        # 出厂代号类名称按型号兜底成中文，避免主界面出现整排英文代号
        self.assertEqual(
            humanize_device_name('Xiaomi_FA8A', 'xiaomi.router.rd03v2'),
            '小米路由器 AX3000T')
        self.assertEqual(
            humanize_device_name('rn07_minet_9330', 'xiaomi.router.rn07'),
            '小米路由器 AX3000E')
        self.assertEqual(DeviceInfo('d', 'Xiaomi路由器AX3000T', 'm', '家', '客厅', True).name,
                         '小米路由器AX3000T')


class WidgetsBoardV2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch('mihomehub.core._json_store.data_dir',
                            return_value=Path(self._tmp.name))
        self._patch.start()
        from mihomehub.core.jobs import JobExecutor
        from mihomehub.ui.widgets_board import WidgetsBoard

        class _FakeSvc:
            pass

        self.jobs = JobExecutor()
        self.board = WidgetsBoard(_FakeSvc(), self.jobs, None)

    def tearDown(self):
        self.board.deleteLater()
        self.jobs.shutdown()
        self._patch.stop()
        self._tmp.cleanup()

    def test_card_size_changes_geometry(self):
        heights = {}
        for size in ('compact', 'standard', 'large'):
            self.board.set_card_size(size)
            heights[size] = self.board.card_height()
        self.assertLess(heights['compact'], heights['standard'])
        self.assertLess(heights['standard'], heights['large'])

    def test_radius_and_accent_applied(self):
        self.board.set_radius(20)
        self.assertEqual(self.board.card_radius(), 18)
        self.board.set_accent('#ff8800')
        self.assertEqual(self.board.accent(), '#ff8800')
        self.board.set_accent(None)

    def test_field_visibility_persists(self):
        self.board.set_field_visibility(room=False, metric=False, status=False)
        self.assertFalse(board_store.get_show_room())
        self.assertFalse(board_store.get_show_metric())
        self.assertFalse(board_store.get_show_status())

    def test_status_dot_and_background_pixels_follow_settings(self):
        from mihomehub.core.models import DeviceInfo
        board_store.save_devices(["light"])
        board = self.board
        board.set_devices([DeviceInfo("light", "灯", "test.light.a", "家", "房间", True)], {})
        board.set_previewing(True)
        board.show()
        self.app.processEvents()
        card = board._cards["light"]

        def dot():
            image = card.grab().toImage()
            ratio = image.devicePixelRatio()
            return image.pixelColor(round((card.width() - 14) * ratio), round(14 * ratio))

        on = dot()
        board.set_field_visibility(status=False)
        self.assertNotEqual(on, dot())
        board.set_field_visibility(status=True)
        self.assertEqual(on, dot())
        for value in (0.30, 0.65, 1.00):
            board.set_opacity(value)
            image = board.grab().toImage()
            self.assertAlmostEqual(image.pixelColor(round(5 * image.devicePixelRatio()),
                                                    image.height() // 2).alphaF(), value, delta=.01)
            self.assertEqual(board_store.get_opacity(), value)
        board.hide()

    def test_snap_toggle(self):
        self.board.set_snap(False)
        self.assertFalse(board_store.get_snap())

    def test_filter_hides_devices(self):
        from mihomehub.core.models import DeviceInfo
        devs = [
            DeviceInfo('d1', '灯', 'yeelink.light.ceiling1', '我的家', '客厅', True),
            DeviceInfo('d2', '灯2', 'yeelink.light.lamp1', '父母家', '客厅', True),
        ]
        board_store.save_devices(['d1', 'd2'])
        self.board.set_devices(devs, {})
        self.board.set_filter('我的家', None)
        self.assertEqual(self.board.filter_state(), ('我的家', None))
        # 视图被筛掉一台，但轮询仍按钉住的全量走
        self.assertEqual(self.board.visible_dids(), ['d1'])
        self.assertEqual(self.board.tracked_dids(), ['d1', 'd2'])
        self.board.set_filter(None, None)
        self.assertEqual(self.board.visible_dids(), ['d1', 'd2'])
        self.assertEqual(self.board.tracked_dids(), ['d1', 'd2'])

    def test_fixed_card_width_matches_columns_and_window(self):
        """卡片固定宽后，列数与自动窗口宽必须按同一 card_width 计算，否则右侧会被裁掉。"""
        from mihomehub.core.models import DeviceInfo
        devs = [
            DeviceInfo('d1', '灯', 'yeelink.light.ceiling1', '我的家', '客厅', True),
            DeviceInfo('d2', '灯2', 'yeelink.light.lamp1', '父母家', '客厅', True),
        ]
        board_store.save_devices(['d1', 'd2'])
        self.board.set_devices(devs, {})
        for size in ('compact', 'standard', 'large'):
            self.board.set_card_size(size)
            card = self.board._cards['d1']
            self.assertEqual(card.width(), self.board.card_width())
            # 自动宽窗口：两列必须真的放得下两张固定宽卡片
            unit = self.board.card_width()
            self.board._manual_width = None
            two_col = self.board._board_width()
            self.assertGreaterEqual(two_col - 16, unit * 2 + 8)
            # 手动宽度反推列数时，也不允许出现卡片总宽超出可用宽度
            for width in (260, 416, 620):
                self.board._manual_width = width
                cols = self.board._grid_columns()
                self.assertLessEqual(cols * unit + (cols - 1) * 8,
                                     max(220, width) - 16 if width >= 236 else 220)
        self.board._manual_width = None

    def test_names_fit_each_density_with_and_without_power(self):
        from mihomehub.core.models import DeviceInfo

        names = [
            "桌面显示器挂灯",
            "米家智能温湿度计3／客厅北窗",
            "Living room Display Lamp — USB-C #02",
            "DeskLamp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
            "灯",
            "<RGB>& 台灯（备用） ①",
            "卧室 💡 e\u0301",
        ]
        devices = [DeviceInfo(str(i), name, 'yeelink.light.lamp1', '我的家', '客厅', True)
                   for i, name in enumerate(names)]
        board_store.save_devices([dev.did for dev in devices])
        self.board.set_devices(devices, {})
        self.board.set_metrics({'1': '23.5°C  45%'})
        self.board.show()
        for size in ('compact', 'standard', 'large'):
            self.board.set_card_size(size, persist=False)
            for width, columns in ((220, 1), (450, 2)):
                self.board._set_manual_width(width)
                self.board._relayout_grid()
                self.assertEqual(self.board._grid_columns(), columns)
                for power in (True, None):
                    self.board.apply_power_states(dict.fromkeys((dev.did for dev in devices), power))
                    self.app.processEvents()
                    self.assertFalse(self.board.grab().isNull())
                    for dev in devices:
                        with self.subTest(size=size, columns=columns, power=power, name=dev.name):
                            card = self.board._cards[dev.did]
                            name_widget = card._name
                            layout = name_widget._layout
                            self.assertEqual(layout.text(), dev.name)
                            self.assertEqual(name_widget.accessibleName(), dev.name)
                            self.assertEqual(card._glyph.width(), 30)
                            self.assertGreaterEqual(layout.lineCount(), 1)
                            if dev.did == '3':
                                self.assertGreater(layout.lineCount(), 2)
                            last = layout.lineAt(layout.lineCount() - 1)
                            self.assertEqual(last.textStart() + last.textLength(),
                                             len(dev.name.encode('utf-16-le')) // 2)
                            for i in range(layout.lineCount()):
                                line = layout.lineAt(i)
                                self.assertLessEqual(line.naturalTextWidth(), name_widget.width())
                            self.assertLessEqual(last.y() + last.height(), name_widget.height())
                            self.assertLess(name_widget.geometry().bottom(), card._sub.geometry().top())
                            self.assertTrue(card.rect().contains(card._sub.geometry()))
                    viewport = self.board._scroll.viewport()
                    rightmost = max(card.geometry().right() for card in self.board._cards.values())
                    self.assertLess(rightmost, viewport.width())

class BoardManagerDialogV2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = patch('mihomehub.core._json_store.data_dir',
                            return_value=Path(self._tmp.name))
        self._patch.start()
        from mihomehub.core.models import DeviceInfo
        from mihomehub.ui.board_manager import BoardManagerDialog
        self.device = DeviceInfo('d1', '灯', 'yeelink.light.ceiling1', '我的家', '客厅', True)
        self.dlg = BoardManagerDialog([self.device])

    def tearDown(self):
        self.dlg.deleteLater()
        self._patch.stop()
        self._tmp.cleanup()

    def test_all_style_sections_exist(self):
        for attr in ('_density_chips', '_field_chips', '_radius_slider'):
            self.assertTrue(hasattr(self.dlg, attr), attr)

    def test_removed_style_sections_absent(self):
        # 需求：外观页移除 锁窗口/置顶/自由度/图标大小/背景色/强调色 分区
        for attr in ('_snap_chip', '_bgimg_hint', '_bg_chips',
                     '_lock_check', '_topmost_check',
                     '_accent_auto', '_accent_custom'):
            self.assertFalse(hasattr(self.dlg, attr), attr)

    def test_removed_appearance_controls_are_absent(self):
        from PySide6.QtWidgets import QLabel, QPushButton

        texts = {widget.text() for cls in (QLabel, QPushButton)
                 for widget in self.dlg.findChildren(cls)}
        self.assertTrue({'单排最多设备卡片数', '设备图标大小', '毛玻璃'}.isdisjoint(texts))
        for signal in ('columns_preview', 'icon_size_preview', 'blur_preview'):
            self.assertFalse(hasattr(self.dlg, signal))

    def test_density_signal_and_persist(self):
        seen = []
        self.dlg.card_size_preview.connect(seen.append)
        self.dlg._set_card_size('large')
        self.assertEqual(seen, ['large'])
        self.assertEqual(board_store.get_card_size(), 'large')

    def test_fields_signal(self):
        seen = []
        self.dlg.fields_preview.connect(seen.append)
        self.dlg._field_chips['room'].setChecked(False)
        self.dlg._on_fields_changed()
        self.assertEqual(seen[-1]['room'], False)
        self.assertFalse(board_store.get_show_room())


if __name__ == '__main__':
    unittest.main()
