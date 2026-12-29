# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""无边框遮罩对话框基类。

统一四类弹出界面（添加抽屉 / 设备详情 / 设置 / 托盘管理）的公共
骨架：半透明遮罩、圆角面板、28x28 关闭按钮、淡入淡出开关动画。
子类只需通过 self._panel 摆放内容并在 resizeEvent/showEvent 中
定位面板。
"""

from PySide6.QtCore import QEvent, QPropertyAnimation, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QFrame, QPushButton
from mihomehub.ui.si_theme import SiColors

class OverlayDialog(QDialog):
    """遮罩 + 面板 + 淡入淡出的无边框对话框。"""

    # 层级：0 = 主窗口同色；1 = 设备详情/抽屉；2 = 设置/卡片管理等二级弹窗。
    # 之前所有弹窗都用 WINDOW_BG，打开后和主窗口糊成一片，看不出层次。
    PANEL_TONE = 0
    # 是否给面板加投影。轻量小面板（如卡片外显选择）不需要阴影，子类置 False。
    PANEL_SHADOW = True

    def __init__(self, parent=None, *, overlay: bool = True,
                 modal: Qt.WindowModality = Qt.WindowModality.WindowModal):
        super().__init__(parent)
        flags = (Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.NoDropShadowWindowHint)
        # 主窗口和桌面卡片都是置顶窗口；详情/设置对话框若只是普通 Dialog，
        # 会开在置顶卡片下面，用户看到的就是“点了没反应”。跟随父窗口置顶。
        if parent is not None and parent.window() is not None:
            parent_flags = parent.window().windowFlags()
            if parent_flags & Qt.WindowType.WindowStaysOnTopHint:
                flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowModality(modal)
        self._closing = False

        if overlay:
            self._overlay = QFrame(self)
            self._overlay.setObjectName("overlay")
            self._overlay.setStyleSheet(
                "QFrame#overlay { background: rgba(0,0,0,140); border: none;"
                " border-radius: 16px; }")
            self._overlay.mousePressEvent = lambda e: self.reject()
        else:
            self._overlay = None

        self._panel = QFrame(self)
        self._panel.setObjectName("overlayPanel")
        # 面板尺寸变化时同步圆角遮罩（子类多在 resize 后才定面板几何）
        self._panel.installEventFilter(self)
        self._panel.setStyleSheet(self._panel_qss())
        if self.PANEL_TONE > 0 and self.PANEL_SHADOW:
            from PySide6.QtGui import QColor as _QColor
            from PySide6.QtWidgets import QGraphicsDropShadowEffect as _Shadow
            # 注意：这里不能给面板设 WA_TranslucentBackground。
            # 该属性会让 QFrame 不再绘制样式表里的 background，结果整个
            # 面板变成全透明，只剩遮罩的灰色底（用户截图看到的“设置窗口
            # 背景是灰蒙蒙的阴影、内容浮在上面”）。圆角由 _apply_panel_mask
            # 的 Region 遮罩保证，投影源即圆角，无需靠透明底。
            _shadow = _Shadow(self._panel)
            _shadow.setBlurRadius(44)
            _shadow.setOffset(0, 10)
            _shadow.setColor(_QColor(0, 0, 0, 95 if self.PANEL_TONE == 1 else 125))
            self._panel.setGraphicsEffect(_shadow)

    def _panel_qss(self) -> str:
        tone = self.PANEL_TONE
        if tone <= 0:
            bg, border = SiColors.WINDOW_BG, SiColors.LINE
        elif tone == 1:
            bg, border = SiColors.DIALOG_BG_1, SiColors.DIALOG_BORDER_1
        else:
            bg, border = SiColors.DIALOG_BG_2, SiColors.DIALOG_BORDER_2
        if tone > 0:
            # 二级/三级弹窗统一黑色外边框，与主窗口明确区分层次
            return (f"QFrame#overlayPanel {{ background: {bg};"
                    " border: 1px solid rgba(0, 0, 0, 165); border-radius: 16px; }")
        return (f"QFrame#overlayPanel {{ background: {bg};"
                f" border: 1px solid {border}; border-radius: 16px; }}")

    def _place_overlay(self) -> None:
        """遮罩贴合圆角面板（面板未定位时退回整个窗口）。

        子类多在 resizeEvent 里先调本方法、后给 _panel 设几何，所以这里
        同步设一次、再排一次 0ms 延后校正，保证最终和面板严格重合。
        """
        if self._overlay is None:
            return
        self._sync_overlay_geometry()
        QTimer.singleShot(0, self._sync_overlay_geometry)

    def _sync_overlay_geometry(self) -> None:
        overlay = getattr(self, "_overlay", None)
        if overlay is not None:
            overlay.setGeometry(self._overlay_rect())
        # 圆角遮罩：面板里的内容控件（滚动区/白底容器）默认按矩形铺满，
        # 会让 QGraphicsDropShadowEffect 的投影源变成直角矩形，底部阴影
        # 就是方的。用圆角 Region 裁掉四角后，投影源与面板一致为圆角。
        self._apply_panel_mask()

    def _overlay_rect(self):
        panel = getattr(self, "_panel", None)
        if panel is not None and panel.width() > 10 and panel.height() > 10:
            return panel.geometry()
        return self.rect()

    def _apply_panel_mask(self) -> None:
        """把面板裁成 16px 圆角，保证投影源（含子控件）也是圆角。"""
        panel = getattr(self, "_panel", None)
        if panel is None or panel.width() <= 0 or panel.height() <= 0:
            return
        from PySide6.QtGui import QPainterPath, QRegion
        path = QPainterPath()
        # 遮罩多放出 1px（半径同步 +1）：QSS 的 1px 边框贴着面板外缘，
        # 而硬边（无抗锯齿）的 Region 遮罩会把落在曲线上的抗锯齿像素
        # 整颗裁掉，四角的深色描边看起来就缺了一段。外扩后整条描边
        # 都落在遮罩内部，直边多出的 1px 遮罩在面板外，无副作用。
        path.addRoundedRect(-1.0, -1.0, float(panel.width()) + 2.0,
                            float(panel.height()) + 2.0, 17.0, 17.0)
        panel.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def eventFilter(self, obj, event):  # noqa: N802
        if obj is getattr(self, "_panel", None) and event.type() == QEvent.Type.Resize:
            self._apply_panel_mask()
        return super().eventFilter(obj, event)

    def _close_button_qss(self) -> str:
        return (
            f"QPushButton {{ background: {SiColors.SURFACE}; border: none;"
            f" border-radius: 14px; color: {SiColors.TEXT_PRIMARY}; }}"
            f"QPushButton:hover {{ background: {SiColors.DANGER}; color: {SiColors.WHITE}; }}")

    def _make_close_button(self) -> QPushButton:
        button = QPushButton("✕")
        button.setFixedSize(28, 28)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet(self._close_button_qss())
        button.clicked.connect(self.reject)
        self._close_btn = button
        return button

    def _fill_parent_window(self) -> bool:
        """把对话框几何设为父窗口客户区（父窗口可见时）。"""
        parent = self.parentWidget()
        if parent is None:
            return False
        win = parent.window()
        if not win.isVisible():
            return False
        pos = win.mapToGlobal(win.rect().topLeft())
        self.setGeometry(pos.x(), pos.y(), win.width(), win.height())
        return True

    def _center_on_screen(self, w: int, h: int, margin: int = 40) -> None:
        # 主窗口在副屏时不能用 primaryScreen，否则对话框会跳回主屏、
        # 尺寸也按主屏工作区算错。优先跟随父窗口所在屏，其次鼠标所在屏。
        screen = None
        parent = self.parentWidget()
        if parent is not None:
            screen = parent.window().screen()
        if screen is None:
            from PySide6.QtGui import QCursor
            screen = (QGuiApplication.screenAt(QCursor.pos())
                      or QGuiApplication.primaryScreen())
        if screen is None:
            return
        geo = screen.availableGeometry()
        w = min(w, geo.width() - margin)
        h = min(h, geo.height() - margin)
        self.setGeometry(
            geo.center().x() - w // 2, geo.center().y() - h // 2, w, h)

    def _fade_in(self) -> None:
        self.setWindowOpacity(0.0)
        anim = QPropertyAnimation(self, b"windowOpacity")
        anim.setDuration(150)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        self._fade_anim = anim

    def retheme(self) -> None:
        """主题切换：重设面板底色（子类覆写以扩展各自内联样式刷新）。

        面板样式是构造时求值的内联样式，子控件自身样式表优先于
        窗口级，主题切换必须对控件自身重设。
        """
        style = self._panel_qss()
        if self._panel.styleSheet() != style:
            self._panel.setStyleSheet(style)
        # 关闭按钮配色随主题（曾为导入期冻结的深色字面量）
        if getattr(self, "_close_btn", None) is not None:
            self._close_btn.setStyleSheet(self._close_button_qss())

    def done(self, result) -> None:  # noqa: N802
        # 退场淡出动画：动画结束后再真正关闭。
        # 注意不能写 lambda: super().done(...)——lambda 经 Qt 回调时
        # 拿不到 __class__ 闭包会抛 "super(): no arguments"，导致
        # 对话框停在禁用+模态状态永不关闭（整个界面被卡死）
        if self.windowOpacity() > 0.5 and not self._closing:
            self._closing = True
            self.setEnabled(False)
            anim = QPropertyAnimation(self, b"windowOpacity")
            anim.setDuration(100)
            anim.setStartValue(self.windowOpacity())
            anim.setEndValue(0.0)
            anim.finished.connect(lambda: QDialog.done(self, result))
            anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
            self._fade_out_anim = anim
            return
        super().done(result)
