# -*- coding: utf-8 -*-
"""统一的悬浮提示（FloatingTip）。

为什么不用原生 QToolTip：
- 原生 tooltip 的底色没法跟随主题可靠控制。浅色主题下 tooltip 底色
  就是纯白，压在白色标题栏/白卡片上几乎看不出边界，用户会当成
  「透明的一层」；
- 无边框窗口 + 半透明合成时，Qt 在 Windows 上还可能退回系统深色
  tooltip 样式。
这里改成自绘：实心圆角底板 + 1px 描边 + 外侧淡投影，任何底色上都
有清晰边界；所有控件共用同一个实例与同一套配色，风格完全一致。
"""

from __future__ import annotations

import shiboken6

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication, QWidget

from mihomehub.ui.si_theme import SiColors

_PAD_X = 10
_PAD_Y = 6
_RADIUS = 8
_SHADOW = 6


def _c(name: str, fallback: str) -> QColor:
    return QColor(getattr(SiColors, name, fallback) or fallback)


class FloatingTip(QWidget):
    """单例悬浮提示窗口。"""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFont(QFont("Microsoft YaHei UI", 9))
        self._text = ""
        # 单个气泡的最大文字宽度；超出按字符折行，不再一刀切省略，
        # 设备属性、按钮说明这类长句能完整看到。
        self._max_width = 560
        self._lines: list[str] = [""]

    def sizeHint(self):  # noqa: N802
        from PySide6.QtCore import QSize
        return QSize(self.width(), self.height())

    # ---------- 主题 ----------
    def _colors(self):
        dark = bool(getattr(SiColors, "IS_DARK", False))
        if dark:
            return (QColor("#262A31"), QColor("#E9ECF1"), QColor("#4A525E"))
        return (QColor("#FFFFFF"), QColor("#1D2733"), QColor("#B7C7D8"))

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = text or ""
        self._relayout()

    def _relayout(self) -> None:
        fm = QFontMetrics(self.font())
        self._lines = self._wrap_lines(fm)
        width = max([fm.horizontalAdvance(line) for line in self._lines] or [0])
        width = max(16, min(self._max_width, width))
        height = fm.height() * len(self._lines) + 2
        self.resize(width + _PAD_X * 2 + _SHADOW * 2,
                    height + _PAD_Y * 2 + _SHADOW * 2)

    def _wrap_lines(self, fm: QFontMetrics) -> list[str]:
        """按最大宽度逐字符折行（中文没有空格，按字符断最稳）。"""
        out: list[str] = []
        for raw in (self._text.split("\n") or [""]):
            if fm.horizontalAdvance(raw) <= self._max_width:
                out.append(raw)
                continue
            cur = ""
            for ch in raw:
                if cur and fm.horizontalAdvance(cur + ch) > self._max_width:
                    out.append(cur)
                    cur = ch
                else:
                    cur += ch
            out.append(cur)
        return out or [""]

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bg, fg, bd = self._colors()
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        body = outer.adjusted(_SHADOW, _SHADOW, -_SHADOW, -_SHADOW)
        # 外侧淡投影：三层递减，任何底色上都能把底板「托」起来
        for i in range(_SHADOW, 0, -1):
            shade = QColor(0, 0, 0, max(6, 30 - i * 4))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawRoundedRect(
                body.adjusted(-i, -i + 1, i, i + 2), _RADIUS + i, _RADIUS + i)
        painter.setBrush(bg)
        painter.setPen(bd)
        path = QPainterPath()
        path.addRoundedRect(body, _RADIUS, _RADIUS)
        painter.fillPath(path, bg)
        painter.setPen(bd)
        painter.drawPath(path)
        painter.setPen(fg)
        fm = QFontMetrics(self.font())
        y = body.top() + _PAD_Y
        for line in self._lines:
            painter.drawText(
                int(body.left() + _PAD_X),
                int(y + fm.ascent()),
                line)
            y += fm.height()


class _HoverFilter(QObject):
    def __init__(self, tip: FloatingTip, widget: QWidget, provider,
                 delay: int) -> None:
        super().__init__(widget)
        self._tip = tip
        self._widget = widget
        self._provider = provider
        self._delay = delay
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._present)
        # 离开控件后延迟隐藏：鼠标从卡片本体移到内部子控件（图标/文字/
        # 开关）时 Qt 会先给本体发 Leave，若不宽限一帧，提示就会在移到
        # 卡片内部时被误关，看起来像「提示显示不全」。
        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(60)
        self._leave_timer.timeout.connect(self._maybe_hide)
        # 宿主销毁时同步清理全局注册表，避免 id() 复用后
        # 悬空条目对已删除 C++ 对象调用 deleteLater
        # destroyed 发出时自身的绑定槽已失效；旧过滤器也不能删掉新安装的实例。
        key, token = id(widget), id(self)

        def release():
            if id(_FILTERS.get(key)) == token:
                _FILTERS.pop(key, None)

        self.destroyed.connect(release)

    def _text(self) -> str:
        try:
            value = self._provider() if callable(self._provider) else self._provider
        except Exception:
            return ""
        return str(value or "")

    def _present(self) -> None:
        if not shiboken6.isValid(self._tip) or not self._widget.isVisible():
            return
        text = self._text()
        if not text.strip():
            return
        self._tip.setText(text)
        self._tip._relayout()
        anchor = self._widget.mapToGlobal(QPoint(0, self._widget.height() + 6))
        screen = self._widget.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry()
        x = anchor.x()
        y = anchor.y()
        if x + self._tip.width() > avail.right():
            x = avail.right() - self._tip.width() - 4
        if y + self._tip.height() > avail.bottom():
            y = self._widget.mapToGlobal(QPoint(0, 0)).y() - self._tip.height() - 4
        self._tip.move(max(avail.left() + 4, x), max(avail.top() + 4, y))
        self._tip.show()
        self._tip.raise_()

    def _pointer_inside(self) -> bool:
        from PySide6.QtGui import QCursor
        w = QApplication.widgetAt(QCursor.pos())
        while w is not None:
            if w is self._widget:
                return True
            w = w.parentWidget()
        return False

    def _maybe_hide(self) -> None:
        # 鼠标仍在卡片（含子控件）内就保持提示，真正离开才收起
        if self._widget.isVisible() and self._pointer_inside():
            return
        if shiboken6.isValid(self._tip):
            self._tip.hide()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        etype = event.type()
        if etype == QEvent.Type.Enter:
            self._leave_timer.stop()
            self._timer.start(self._delay)
        elif etype in (QEvent.Type.Leave, QEvent.Type.Hide,
                       QEvent.Type.MouseButtonPress,
                       QEvent.Type.WindowDeactivate):
            self._timer.stop()
            if etype == QEvent.Type.Leave:
                self._leave_timer.start()
            elif shiboken6.isValid(self._tip):
                self._tip.hide()
        return False


_TIP: FloatingTip | None = None
_FILTERS: dict[int, _HoverFilter] = {}


def _ensure_tip() -> FloatingTip:
    global _TIP
    if _TIP is None or not shiboken6.isValid(_TIP):
        _TIP = FloatingTip()
    return _TIP


def install(widget: QWidget, provider, delay: int = 380) -> None:
    """给控件挂上统一悬浮提示；provider 返回提示文本（str 或可调用）。"""
    tip = _ensure_tip()
    key = id(widget)
    old = _FILTERS.get(key)
    if old is not None:
        if shiboken6.isValid(old):
            widget.removeEventFilter(old)
            old.deleteLater()
        _FILTERS.pop(key, None)
    flt = _HoverFilter(tip, widget, provider, delay)
    widget.installEventFilter(flt)
    widget.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
    _FILTERS[key] = flt


def install_deep(widget: QWidget, provider, delay: int = 380) -> None:
    """卡片这类「本体 + 多个子控件」一起挂提示：任意子控件进入都算悬停，
    避免鼠标停在图标/文字上时提示不出现或提前消失。"""
    install(widget, provider, delay)
    for child in widget.findChildren(QWidget):
        if child is widget:
            continue
        # 子控件自己已有原生 tooltip 的（如开关小按钮）不覆盖
        install(child, provider, delay)


def retheme() -> None:
    """主题切换后重绘当前提示（颜色在 paintEvent 里实时取）。"""
    if _TIP is not None and shiboken6.isValid(_TIP):
        _TIP.update()
