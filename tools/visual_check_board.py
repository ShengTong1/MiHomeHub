# -*- coding: utf-8 -*-
"""渲染桌面卡片本体，检查卡片尺寸/筛选按钮/背景图效果。"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
# 截图脚本只该看效果，绝不能把假设备写进用户真实的 board.json
os.environ.setdefault("MIHOMEHUB_DATA_DIR", tempfile.mkdtemp(prefix="mihomehub-visual-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402
from mihomehub.core import board_store  # noqa: E402
from mihomehub.core.models import DeviceInfo  # noqa: E402
from mihomehub.ui.widgets_board import WidgetsBoard  # noqa: E402


def devices():
    return [
        DeviceInfo('d1', '客厅主灯', 'yeelink.light.ceiling1', '我的家', '客厅', True,
                   light_features=['brightness']),
        DeviceInfo('d2', '卧室台灯', 'yeelink.light.lamp1', '我的家', '主卧', True,
                   light_features=['brightness']),
        DeviceInfo('d3', '空气净化器', 'zhimi.airpurifier.mb4', '我的家', '客厅', True),
        DeviceInfo('d4', '温湿度计', 'miaomiaoce.sensor_ht.t2', '父母家', '客厅', True),
    ]


def main():
    app = QApplication.instance() or QApplication([])
    svc = Mock()
    jobs = Mock()
    board = WidgetsBoard(svc, jobs, None)
    board_store.save_devices(['d1', 'd2', 'd3', 'd4'])
    board.set_devices(devices(), {'d1': True, 'd2': False, 'd3': True})
    board.set_metrics({'d4': '23.5°C  45%'})
    board.resize(420, 260)
    board.show()
    app.processEvents()
    for size in ('standard', 'compact', 'large'):
        board.set_card_size(size, persist=False)
        app.processEvents()
        board.grab().save(str(Path(__file__).parent / f'board_{size}.png'))
    board.hide()
    board.deleteLater()
    print('ok')


if __name__ == '__main__':
    main()
