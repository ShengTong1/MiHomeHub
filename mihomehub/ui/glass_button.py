# SPDX-License-Identifier: GPL-3.0-or-later
"""表镜无色玻璃圆钮：1px 斜切亮棱 + 悬停指针柔光。

对应 App Craft Clear 规范 Z3：
- 静止态近无色半透明，1px 135° 渐变亮棱勾出薄脆厚度；
- 悬停时以指针为中心亮起一圈柔蓝光，移出即散。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QPushButton


def _is_dark() -> bool:
    try:
        from mihomehub.ui.si_theme import SiColors
        c = QColor(SiColors.WINDOW_BG)
        return c.lightness() < 110
    except Exception:
        return False


class GlassButton(QPushButton):
    """38×38 级别的玻璃圆钮；图标由 QIcon 正常绘制。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_Hover, True)
        self.setMouseTracking(True)
        self.setFlat(True)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False
        self._pressed = False
        self._mouse = QPointF(-1, -1)
        self.setStyleSheet("background: transparent; border: none;")

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        self._mouse = event.position()
        if self._hover:
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.rect().adjusted(0, 0, -1, -1)
        radius = 12.0
        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)

        dark = _is_dark()
        alpha = 14 if dark else 118
        if self._hover:
            alpha = (28 if dark else 168)
            if self._pressed:
                alpha -= 20
        base = QColor(255, 255, 255, alpha)
        if dark:
            base = QColor(255, 255, 255, alpha)
        p.fillPath(path, base)

        if self._hover and self._mouse.x() >= 0:
            glow = QRadialGradient(self._mouse, 56.0)
            glow.setColorAt(0.0, QColor(120, 192, 255, 90))
            glow.setColorAt(1.0, QColor(120, 192, 255, 0))
            p.fillPath(path, glow)

        # 竖向渐变：顶边提亮、底边压暗，左右完全对称。
        # 旧版用 topLeft→bottomRight 对角渐变，45%~62% 的暗色正好落在
        # 「右上角 / 左下角」的圆弧上，看起来像两个角有多余的黑色阴影。
        rim = QLinearGradient(QPointF(r.center().x(), r.top()),
                              QPointF(r.center().x(), r.bottom()))
        hi = QColor(255, 255, 255, 225)
        lo = QColor(15, 24, 36, 22) if not dark else QColor(255, 255, 255, 20)
        rim.setColorAt(0.0, hi)
        rim.setColorAt(0.55, QColor(255, 255, 255, 90) if not dark else QColor(255, 255, 255, 45))
        rim.setColorAt(1.0, lo)
        p.setPen(QPen(rim, 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()

        super().paintEvent(event)
