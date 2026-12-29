# -*- coding: utf-8 -*-
"""遮罩几何回归：抽屉遮罩必须贴合父设备面板，而不是铺满整个对话框矩形。"""
import sys
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QVBoxLayout

from mihomehub.ui.add_drawer import AddDrawer

app = QApplication.instance() or QApplication(sys.argv)


class _HostDialog(QDialog):
    """模拟设备详情对话框：面板内缩，四周留透明边。"""

    def __init__(self):
        super().__init__(None)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setGeometry(0, 0, 1000, 700)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._panel = QFrame(self)
        lay.addWidget(self._panel)
        self._panel.setGeometry(20, 20, 900, 640)


class OverlayGeometryTest(unittest.TestCase):
    def test_drawer_overlay_matches_parent_panel(self):
        host = _HostDialog()
        host.show()
        app.processEvents()
        drawer = AddDrawer(host)
        drawer.show()
        app.processEvents()
        app.processEvents()
        self.assertEqual(drawer._overlay.geometry(), host._panel.geometry())
        self.assertIn("border-radius: 16px", drawer._overlay.styleSheet())
        drawer.close()
        host.close()

    def test_panel_overlay_rounded(self):
        host = _HostDialog()
        host.show()
        app.processEvents()
        drawer = AddDrawer(host)
        self.assertIn("border-radius", drawer._overlay.styleSheet())
        # 必须清理：AddDrawer 是窗口模态对话框，遗留实例会在后续测试
        # （如相机窗口的关闭点击）里吞掉输入，造成跨文件假失败。
        drawer.close()
        drawer.deleteLater()
        host.close()
        host.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
