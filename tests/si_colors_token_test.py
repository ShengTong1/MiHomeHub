# -*- coding: utf-8 -*-
"""语义色与界面装配静态自检。

历史 bug：board_list_dialog 里写了不存在的 SiColors.TEXT，
点击“桌面卡片设置”时窗口构建抛 AttributeError 被吞，表现为“点了没反应”。
这里静态扫描所有 UI 文件引用的 SiColors 键，必须都在 PALETTES 里。
"""
import re
import unittest
from pathlib import Path


class SiColorsTokenTest(unittest.TestCase):
    def test_all_referenced_tokens_exist(self):
        from mihomehub.ui import si_theme
        palettes = si_theme.PALETTES
        known = set()
        for p in palettes.values():
            known |= set(p)
        # 主题派生色是 SiColors 的 property，不在 PALETTES 字典里。
        known |= {
            "THEME", "THEME_HOVER", "THEME_PRESSED", "THEME_DIM",
            "THEME_CHECKED_HOVER", "ON_THEME_TEXT", "SWITCH_THUMB",
            "ACCENT_BORDER", "ONLINE", "DANGER", "DANGER_TEXT", "WHITE",
        }
        root = Path(__file__).resolve().parents[1] / "mihomehub" / "ui"
        bad = {}
        for f in root.rglob("*.py"):
            if f.name == "si_theme.py":
                continue  # 定义文件里可能含示例说明文本
            text = f.read_text(encoding="utf-8")
            for tok in re.findall(r"SiColors\.([A-Z][A-Z0-9_]*)", text):
                if tok not in known:
                    bad.setdefault(str(f.relative_to(root)), set()).add(tok)
        self.assertEqual(bad, {}, f"未定义的语义色: {bad}")


if __name__ == "__main__":
    unittest.main()
