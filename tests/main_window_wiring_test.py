# -*- coding: utf-8 -*-
"""装配自检：MainWindow 必须实现被信号/初始化引用的方法。

历史上出现过初始化里 connect 一个尚未定义（或被误删）的方法，
异常被 try 吞掉导致桌面卡片整块功能静默失效。
"""
import unittest


class MainWindowWiringTest(unittest.TestCase):
    def test_required_board_methods_exist(self):
        from mihomehub.ui.main_window import MainWindow
        required = [
            "_on_board_power_changed", "_on_open_device", "show_board_manager",
            "show_board_list", "show_board", "hide_board", "toggle_board_visible",
            "_on_board_switch_toggled", "_update_board_devices",
            "_apply_board_enabled", "_refresh_board_menu_items",
            "_on_power_clicked", "_on_power_done", "_apply_power_state",
        ]
        missing = [n for n in required if not callable(getattr(MainWindow, n, None))]
        self.assertEqual(missing, [])

    def test_board_host_api(self):
        from mihomehub.ui.board_host import BoardHost
        for name in ("meta", "board", "primary", "instances", "set_devices",
                     "apply_visibility", "set_board_visible", "create_board",
                     "delete_board", "rename_board"):
            self.assertTrue(callable(getattr(BoardHost, name, None)), name)

    def test_boards_store_api(self):
        from mihomehub.core import boards_store
        for name in ("load", "save", "boards", "get", "owner_of", "create",
                     "delete", "rename", "set_devices", "reconcile", "validate"):
            self.assertTrue(callable(getattr(boards_store, name, None)), name)


if __name__ == "__main__":
    unittest.main()
