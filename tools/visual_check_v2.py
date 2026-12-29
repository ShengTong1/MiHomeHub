# -*- coding: utf-8 -*-
"""离屏渲染卡片与管理对话框，用于改版后的目视检查（不启动主程序）。"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("MIHOMEHUB_DATA_DIR", tempfile.mkdtemp(prefix="mihomehub-visual-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402
from mihomehub.core.models import DeviceInfo  # noqa: E402
from mihomehub.ui.board_manager import BoardManagerDialog  # noqa: E402


def devices():
    return [
        DeviceInfo('d1', '客厅主灯', 'yeelink.light.ceiling1', '我的家', '客厅', True,
                   light_features=['brightness', 'color-temperature']),
        DeviceInfo('d2', '卧室台灯', 'yeelink.light.lamp1', '我的家', '主卧', True,
                   light_features=['brightness']),
        DeviceInfo('d3', '空气净化器', 'zhimi.airpurifier.mb4', '我的家', '客厅', True),
        DeviceInfo('d4', '温湿度计', 'miaomiaoce.sensor_ht.t2', '我的家', '客厅', True),
        DeviceInfo('d5', '热水器', 'xiaomi.waterheater.u1', '父母家', '卫生间', False),
    ]


def main():
    app = QApplication.instance() or QApplication([])
    dlg = BoardManagerDialog(devices(), None, scenes=[{
        'scene_id': 's1', 'name': '回家模式', 'home_name': '我的家'}])
    dlg.resize(640, 980)
    dlg.show()
    app.processEvents()
    for idx, name in ((0, 'device'), (2, 'style')):
        dlg._set_page(idx)
        app.processEvents()
        dlg.grab().save(str(Path(__file__).parent / f'dlg_{name}.png'))
    dlg.close()
    print('ok')


if __name__ == '__main__':
    main()
