# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""轻量通知浮层：右下角滑现、停留后淡出。

用于"刷新完成，新增 X 台"这类无需用户确认的结果反馈，不打断
当前操作；同一时刻只保留最新一条，新消息直接替换旧消息。
"""

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QWidget

from mihomehub.ui.si_theme import SiColors


class Toast(QFrame):
    _current: "Toast | None" = None

    @classmethod
    def info(cls, parent: QWidget, text: str, duration_ms: int = 4000) -> None:
        if cls._current is not None and shiboken6.isValid(cls._current):
            cls._current.deleteLater()
        # 统一挂到顶层窗口：调用方传子控件时，Toast 若仍是该子控件的孩子，
        # 既会被父控件裁剪，_position 里按顶层窗口算出的坐标也会错位
        host = parent.window() if parent is not None else None
        toast = cls(host if host is not None else parent, text)
        cls._current = toast
        toast._popup(duration_ms)

    def __init__(self, parent: QWidget, text: str):
        super().__init__(parent)
        self.setObjectName("toastCard")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 12, 18, 12)
        label = QLabel()
        label.setTextFormat(Qt.PlainText)
        label.setText(text)
        self._label = label
        label.setWordWrap(True)
        label.setFont(QFont("Microsoft YaHei UI", 10))
        label.setStyleSheet(
            f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        lay.addWidget(label)
        parent.installEventFilter(self)

    def _popup(self, duration_ms: int) -> None:
        self._position()
        self.show()
        self.raise_()
        QTimer.singleShot(duration_ms, self._fade_out)

    def _position(self):
        # 统一以顶层窗口为定位基准：调用方可能把子控件（如托盘输入条）
        # 当 parent 传入，若以子控件宽高定位会覆盖设备列表或溢出弹窗
        host = self.window()
        if host is None or not shiboken6.isValid(host):
            host = self.parentWidget()
        if host is None:
            return
        fab = getattr(host, "_voice_fab", None)
        beside_fab = fab is not None and shiboken6.isValid(fab) and fab.isVisible()
        if beside_fab:
            button = fab._ball
            point = button.mapTo(host, QPoint(0, 0))
            maximum = max(80, min(420, point.x() - 14 - 20))
        else:
            maximum = max(80, min(420, host.width() - 40))
        natural = QFontMetrics(self._label.font()).horizontalAdvance(self._label.text()) + 46
        width = min(maximum, max(80, natural))
        self.setFixedWidth(width)
        self._label.setMaximumWidth(width - 38)
        self.adjustSize()
        if getattr(host, "_voice_feedback", None) is self:
            self.resize(width, self._label.heightForWidth(width - 38) + 28)
        x = max(16, host.width() - self.width() - 20)
        from mihomehub.ui.voice_fab import BOTTOM_RESERVED_HEIGHT
        bottom = BOTTOM_RESERVED_HEIGHT if hasattr(host, '_voice_fab') else 0
        if hasattr(host, "_voice_frame") and host._voice_frame.isVisible():
            bottom = host.height() - host._voice_frame.mapTo(host, QPoint()).y()
        y = max(16, host.height() - bottom - self.height() - 16)
        if beside_fab:
            x = max(16, point.x() - 14 - self.width())
            y = max(16, point.y() + (button.height() - self.height()) // 2)
        feedback = getattr(host, "_voice_feedback", None)
        if feedback is self and beside_fab:
            y = max(12, point.y() - self.height() - 12)
        elif feedback is not None and shiboken6.isValid(feedback) and feedback.isVisible():
            y = max(12, feedback.y() - self.height() - 8)
        self.move(x, y)

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            QTimer.singleShot(0, self, self._position)
        return super().eventFilter(obj, event)

    def _fade_out(self) -> None:
        if not shiboken6.isValid(self):
            return
        effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(400)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.finished.connect(self.deleteLater)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)



class VoiceFeedback(Toast):
    """独立于普通通知，执行期间常驻，结果只在窗口可见时计时。"""

    @classmethod
    def show_message(cls, host, text, *, busy=False):
        previous = getattr(host, "_voice_feedback", None)
        if previous is not None and shiboken6.isValid(previous):
            previous.hide()
            previous.deleteLater()
        card = host._voice_feedback = cls(host, text)
        card._expiry = QTimer(card)
        card._expiry.setSingleShot(True)
        card._expiry.timeout.connect(card.deleteLater)
        card._busy = busy
        card._position()
        card.show()
        card.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._busy:
            self._expiry.start(10000)
        QTimer.singleShot(0, self, self._position)

    def hideEvent(self, event):
        self._expiry.stop()
        super().hideEvent(event)
