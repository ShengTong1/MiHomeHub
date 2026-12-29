# -*- coding: utf-8 -*-
"""桌面卡片显隐逻辑回归测试。

覆盖用户反馈「卡片一直无法显示 / 托盘点击也显示不出来」的根因：
主窗口 showEvent 曾无条件把卡片 hide 掉，且 isVisible() 被覆盖时
toggle 反向操作。测试用 FakeBoard 只验证 MainWindow 的决策逻辑。
"""
from __future__ import annotations

import types

import pytest

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from mihomehub.core import board_store  # noqa: E402
from mihomehub.ui import main_window as mw  # noqa: E402


class FakeBoard(QWidget):
    def __init__(self):
        super().__init__()
        self._hidden_by_user = False
        self.devices_arg = None
        self.metrics_arg = None
        self.raise_calls = 0
        self.settle_calls = 0
        self.setProperty("previewing", False)

    def show(self):  # noqa: D102
        self.setVisible(True)

    def hide(self):  # noqa: D102
        self.setVisible(False)

    def hide_by_user(self):
        self._hidden_by_user = True
        self.setVisible(False)

    def raise_board(self):
        self.raise_calls += 1

    def settle_desktop_level(self):
        self.settle_calls += 1

    def apply_z_order(self):
        pass

    def set_devices(self, devices, power=None):
        self.devices_arg = devices

    def set_metrics(self, metrics):
        self.metrics_arg = metrics


@pytest.fixture()
def app():
    return QApplication.instance() or QApplication([])


def _host(board):
    host = types.SimpleNamespace(
        _board=board,
        _all_devices=[],
        _known_power={},
        _metrics={},
        _board_hidden_by_main=False,
        _refresh_board_menu_items=lambda: None,
        _force_quit=False,
        _tray=object(),
    )
    for name in ("show_board", "hide_board", "toggle_board_visible",
                 "_on_board_switch_toggled", "_hide_board_for_main",
                 "_restore_board_after_main", "_ensure_board_shown_with_main"):
        setattr(host, name, types.MethodType(getattr(mw.MainWindow, name), host))
    return host


def test_ensure_board_shown_with_main_respects_enabled(app):
    board = FakeBoard()
    host = _host(board)
    board_store.set_enabled(True)
    host._ensure_board_shown_with_main()
    assert board.isVisible() is True
    # 主窗口带着卡片出现时只回到桌面层，不再抢到最前
    assert board.settle_calls >= 1
    assert board.raise_calls == 0


def test_ensure_board_respects_user_hidden(app):
    board = FakeBoard()
    host = _host(board)
    board_store.set_enabled(True)
    board.hide_by_user()
    host._ensure_board_shown_with_main()
    assert board.isVisible() is False


def test_ensure_board_noop_when_disabled(app):
    board = FakeBoard()
    host = _host(board)
    board_store.set_enabled(False)
    board.setVisible(False)
    host._ensure_board_shown_with_main()
    assert board.isVisible() is False


def _flush_deferred(app):
    """总开关的 apply_visibility 推迟到 200ms 后（给开关先画完动画，
    见 _on_board_switch_toggled 的 QTimer.singleShot(200)）。"""
    loop = QEventLoop()
    QTimer.singleShot(260, loop.quit)
    loop.exec()


def test_switch_toggles_board(app):
    board = FakeBoard()
    host = _host(board)
    host._on_board_switch_toggled(True)
    # 持久化同步完成，窗口显隐延迟到事件循环（见 board_master_switch_test）
    assert board_store.get_enabled() is True
    _flush_deferred(app)
    assert board.isVisible() is True
    host._on_board_switch_toggled(False)
    assert board_store.get_enabled() is False
    _flush_deferred(app)
    assert board.isVisible() is False


def test_toggle_when_covered_does_not_misjudge(app):
    """卡片被窗口盖住（isVisible True 但实际不可见）时，toggle 仍按状态开/关。"""
    board = FakeBoard()
    host = _host(board)
    board_store.set_enabled(True)
    board.setVisible(True)
    host.toggle_board_visible()  # 已显示 -> 应收起
    assert board.isVisible() is False
    host.toggle_board_visible()  # 再点 -> 应显示
    assert board.isVisible() is True
