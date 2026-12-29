# SPDX-License-Identifier: GPL-3.0-or-later
"""主界面卡片固定尺寸契约：列数随视口变化，卡片宽度永远等于密度档位尺寸。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from mihomehub.ui.device_card import _CARD_DENSITY_SIZES
from mihomehub.ui.main_window import MainWindow


class GridWidthTest(unittest.TestCase):
    def test_fixed_card_width_per_density_and_no_clipping(self):
        # 卡片尺寸固定死（参考桌面卡片）：列数随视口变化，卡片宽度
        # 永远等于密度档位宽度，绝不拉伸/压缩，杜绝内容被裁。
        for density in ("compact", "standard", "spacious"):
            card_w, card_h = _CARD_DENSITY_SIZES[density]
            for available in (702, 980, 1100, 1101, 1102, 1103, 1400, 1901):
                with self.subTest(density=density, viewport=available):
                    window = SimpleNamespace(
                        _grid=SimpleNamespace(spacing=lambda: 8))
                    with patch(
                        # main_window 在模块顶层直接导入了该函数，
                        # 必须打补丁到它的命名空间才生效
                        "mihomehub.ui.main_window.get_device_card_density",
                        return_value=density,
                    ):
                        columns = MainWindow._columns_for_width(window, available)
                        widths = [
                            MainWindow._grid_card_width(window, columns, col)
                            for col in range(columns)
                        ]
                    expected = max(1, (available + 8) // (card_w + 8))
                    self.assertEqual(columns, expected)
                    # 每张卡片宽度固定为档位宽度，不随视口/列数变化
                    self.assertEqual(set(widths), {card_w})
                    # 固定宽度下网格需求宽度不可能超过可用宽度（不被裁）
                    self.assertLessEqual(
                        columns * card_w + (columns - 1) * 8, available)
                    self.assertGreaterEqual(card_h, 60)


if __name__ == "__main__":
    unittest.main()
