# SPDX-License-Identifier: GPL-3.0-or-later
"""桌面管理总开关「第一次点击没反应」回归测试。

背景（用户报告，2026-12-13）：点击桌面管理对话框顶部总开关时，视觉状态
要等几百毫秒（外部处理器同步 show/hide 多个磨砂窗口把主线程卡住）才更新，
用户以为第一次点击无效、会再点一次导致状态翻转两次。

修复要点（两条都回归覆盖）：
1. SiSwitchRefactor 的进度动画由 toggled 驱动（先于外部处理器执行），
   toggle 之后立刻开跑，不等 clicked。
2. MainWindow._on_board_switch_toggled 把 apply_visibility 推迟到下一轮
   事件循环，持久化（set_enabled）仍然同步完成。
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from mihomehub.siui.components.button import SiSwitchRefactor


class SwitchAnimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _spin(self, ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_progress_anim_starts_on_toggled_before_clicked(self):
        sw = SiSwitchRefactor()
        sw.setChecked(False)
        sw._progress = 0.0
        sw.progress_ani.stop()

        sw.setChecked(True)          # 模拟用户点击后的状态翻转
        p_after_toggle = sw._progress
        # toggled 已触发动画：稍后 progress 必然离开 0 朝 1 前进
        self._spin(120)
        self.assertGreater(sw._progress, p_after_toggle,
                           "toggled 之后动画没有启动（视觉会卡在旧状态）")

    def test_programmatic_set_checked_with_block_signals_does_not_anim_start(self):
        """对话框同步块用 blockSignals+setChecked 回写状态，不应反向触发动画。"""
        sw = SiSwitchRefactor()
        sw.setChecked(False)
        sw.progress_ani.stop()
        sw.blockSignals(True)
        sw.setChecked(True)
        sw.blockSignals(False)
        self.assertEqual(sw.progress_ani.state().name, "Stopped"
                         if hasattr(sw.progress_ani.state(), "name")
                         else sw.progress_ani.state())


class BoardSwitchDeferralTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_master_toggle_writes_store_now_and_defers_apply_visibility(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch("mihomehub.core._json_store.data_dir",
                   return_value=Path(tmp.name)):
            from mihomehub.core import board_store
            from mihomehub.ui.main_window import MainWindow
            board_store.set_enabled(True)
            self.addCleanup(board_store.set_enabled, True)

            mw = MainWindow.__new__(MainWindow)
            calls = []

            class Host:
                def apply_visibility(self):
                    calls.append("apply")

            mw._board_host = Host()
            mw._board_toggle_action = None
            mw._board_manage_action = None

            mw._on_board_switch_toggled(False)
            # 持久化同步完成（关掉进程也不会丢）
            self.assertFalse(board_store.get_enabled())
            # 窗口显隐还没跑：留给开关先把动画画出来
            self.assertEqual(calls, [])

            loop = QEventLoop()
            # 延迟已改为 200ms（等开关动画先画出来），单发 0ms 定时器
            # 排在动画定时器之前，等不到 _apply。
            QTimer.singleShot(300, loop.quit)
            loop.exec()
            self.assertEqual(calls, ["apply"])
            self.assertEqual(board_store.get_enabled(), False)


if __name__ == "__main__":
    unittest.main()
