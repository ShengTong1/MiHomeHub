# -*- coding: utf-8 -*-
"""卡片卡片副标题：房间 / 外显值 / 在线状态 三项都要能拼进去。

回归用户反馈：勾选「在线状态」和「房间」后，桌面卡片仍不显示。
"""
import unittest
from types import SimpleNamespace

from mihomehub.ui.widgets_board import _BoardCard


def _sub(show_room, show_metric, show_status, online, metrics, room="大屋"):
    board = SimpleNamespace(_show_room=show_room, _show_metric=show_metric,
                            _show_status=show_status)
    card = SimpleNamespace(_board=board)
    dev = SimpleNamespace(room_name=room, online=online)
    return _BoardCard._sub_text(card, dev, metrics)


class BoardCardSubTextTest(unittest.TestCase):
    def test_room_metric_status_all_shown_when_online(self):
        # 在线状态改由卡片右上角状态点表达，正文只留 房间 | 读数
        text = _sub(True, True, True, True, "21.8°C 67%")
        self.assertEqual(text, "大屋 | 21.8°C 67%")

    def test_status_online_alone(self):
        self.assertEqual(_sub(False, False, True, True, None), "")

    def test_offline_status(self):
        self.assertEqual(_sub(True, True, True, False, "x"), "大屋")

    def test_room_only(self):
        self.assertEqual(_sub(True, False, False, True, "21°C"), "大屋")

    def test_metric_only(self):
        self.assertEqual(_sub(False, True, False, True, "26%"), "26%")

    def test_all_off_but_offline_status_off(self):
        self.assertEqual(_sub(False, False, False, False, None), "")


if __name__ == "__main__":
    unittest.main()
