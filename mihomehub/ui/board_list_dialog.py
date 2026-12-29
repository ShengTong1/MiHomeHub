# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""桌面管理：独立浮层窗口（普通层级，可被其它窗口覆盖）。

* 不置顶、不遮罩、不阻塞主窗口；标题栏拖动整个窗口，可拖出主界面。
* 自绘圆角投影，避免系统矩形阴影。
* 顶部「显示桌面卡片」总开关（原主窗口右上角开关迁移至此）。
* 每行：名称 / 设备数 / 显示开关；右下角「+」立即创建并显示空白卡片。
* 一键导入房间设备、外观、编辑设备、关闭、删除都在卡片自身右键菜单里。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QMenu, QMessageBox, QScrollArea, QVBoxLayout, QWidget,
)

from mihomehub.core import boards_store
from mihomehub.ui.si_theme import SiColors, themed_switch

_SHADOW = 26
_RADIUS = 16


class _CenterDialog(QDialog):
    """中文小窗基类：圆角面板 + 中文按钮。"""

    def __init__(self, parent, title: str, width: int = 320):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW, _SHADOW, _SHADOW, _SHADOW)
        panel = QFrame()
        panel.setObjectName("cdPanel")
        panel.setStyleSheet(
            "QFrame#cdPanel{background:" + SiColors.DIALOG_BG_2 + ";"
            f"border:1px solid {SiColors.DIALOG_BORDER_2};border-radius:14px;}}")
        outer.addWidget(panel)
        self.body = QVBoxLayout(panel)
        self.body.setContentsMargins(18, 14, 18, 14)
        self.body.setSpacing(10)
        cap = QLabel(title)
        cap.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        cap.setStyleSheet(f"color:{SiColors.TEXT_PRIMARY};")
        self.body.addWidget(cap)
        self.setFixedWidth(width)
        self._buttons = QHBoxLayout()
        self._buttons.addStretch(1)

    def _finish_buttons(self, ok_text: str = "确定") -> None:
        cancel = QPushButton("取消")
        cancel.setFixedHeight(32)
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(
            f"QPushButton{{background:{SiColors.SURFACE};border:1px solid {SiColors.LINE};"
            f"border-radius:8px;padding:0 16px;color:{SiColors.TEXT_PRIMARY};}}")
        cancel.clicked.connect(self.reject)
        self._buttons.addWidget(cancel)
        ok = QPushButton(ok_text)
        ok.setFixedHeight(32)
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setStyleSheet(
            f"QPushButton{{background:{SiColors.THEME};border:none;border-radius:8px;"
            "padding:0 18px;color:#ffffff;font-weight:600;}}")
        ok.clicked.connect(self.accept)
        self._buttons.addWidget(ok)
        self.body.addLayout(self._buttons)

    def _field_style(self) -> str:
        return (f"QLineEdit,QComboBox{{background:{SiColors.SURFACE};"
                f"border:1px solid {SiColors.LINE};border-radius:8px;"
                f"padding:0 10px;color:{SiColors.TEXT_PRIMARY};font-size:12px;}}")


class _RenameDialog(_CenterDialog):
    def __init__(self, parent, current: str):
        super().__init__(parent, "重命名卡片")
        self.value = current
        self.edit = QLineEdit(current)
        self.edit.setFixedHeight(34)
        self.edit.setStyleSheet(self._field_style())
        self.edit.selectAll()
        self.body.addWidget(self.edit)
        self._finish_buttons()
        self.edit.returnPressed.connect(self.accept)

    def accept(self) -> None:  # noqa: D401
        text = self.edit.text().strip()
        if text:
            self.value = text
        super().accept()


class _RoomPickDialog(_CenterDialog):
    """右键「一键导入房间设备」：选房间。"""

    def __init__(self, parent, rooms: list[str]):
        super().__init__(parent, "一键导入房间设备", 320)
        self.room: str | None = None
        self.combo = QComboBox()
        self.combo.setFixedHeight(34)
        self.combo.setStyleSheet(self._field_style())
        for r in rooms:
            self.combo.addItem(r, r)
        self.body.addWidget(self.combo)
        self._finish_buttons("导入")

    def accept(self) -> None:  # noqa: D401
        self.room = self.combo.currentData()
        super().accept()


class BoardListDialog(QDialog):
    """桌面管理：卡片清单 + 总开关 + 「+」直接创建卡片。"""

    def __init__(self, host, devices: list, parent=None,
                 edit_devices_cb=None, edit_appearance_cb=None,
                 get_all=None, set_all=None):
        super().__init__(parent)
        self._host = host
        self._devices = list(devices)
        self._drag_pos = None
        self._get_all = get_all
        self._set_all = set_all
        self._rows_host: QVBoxLayout | None = None
        self._closed = False
        self._last_snapshot = None

        # 普通层级：不置顶，可被其它窗口覆盖
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("桌面管理")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(_SHADOW, _SHADOW, _SHADOW, _SHADOW)
        self._panel = QFrame()
        self._panel.setObjectName("boardPanel")
        self._panel.setStyleSheet(
            "QFrame#boardPanel{background:" + SiColors.DIALOG_BG_2 + ";"
            f"border:1px solid {SiColors.DIALOG_BORDER_2};border-radius:{_RADIUS}px;}}")
        outer.addWidget(self._panel)
        lay = QVBoxLayout(self._panel)
        lay.setContentsMargins(18, 12, 18, 14)
        lay.setSpacing(10)

        # ---- 标题栏（拖动整个窗口） ----
        bar = QFrame()
        bar.setObjectName("boardTitleBar")
        bar.setStyleSheet("QFrame#boardTitleBar{background:transparent;}")
        bar.setCursor(Qt.CursorShape.OpenHandCursor)
        self._title_bar = bar
        bar.installEventFilter(self)
        h = QHBoxLayout(bar)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(8)
        title = QLabel("桌面管理")
        title.setFont(QFont("Microsoft YaHei UI", 14, QFont.Weight.DemiBold))
        title.setStyleSheet(f"color:{SiColors.TEXT_PRIMARY};")
        self._title_lbl = title
        h.addWidget(title)
        self._count_lbl = QLabel("")
        self._count_lbl.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};font-size:11px;")
        h.addWidget(self._count_lbl)
        h.addStretch(1)
        close = QPushButton("✕")
        close.setFixedSize(26, 26)
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(
            f"QPushButton{{background:{SiColors.SURFACE};border:none;border-radius:13px;"
            f"color:{SiColors.TEXT_SECONDARY};font-size:12px;}}"
            f"QPushButton:hover{{background:{SiColors.LINE};color:{SiColors.TEXT_PRIMARY};}}")
        close.clicked.connect(self.reject)
        self._close_btn = close
        h.addWidget(close)
        lay.addWidget(bar)

        # ---- 总开关（从主窗口迁来） ----
        master = QFrame()
        master.setObjectName("masterRow")
        master.setStyleSheet(
            "QFrame#masterRow{background:" + SiColors.CARD + ";"
            f"border:1px solid {SiColors.LINE};border-radius:12px;}}")
        self._master_row = master
        mh = QHBoxLayout(master)
        mh.setContentsMargins(14, 8, 12, 8)
        mtitle = QLabel("显示桌面卡片")
        mtitle.setStyleSheet(f"color:{SiColors.TEXT_PRIMARY};font-size:13px;font-weight:600;")
        self._master_title = mtitle
        mh.addWidget(mtitle)
        msub = QLabel("总开关：关闭后所有桌面卡片隐藏")
        msub.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};font-size:11px;")
        self._master_sub = msub
        mh.addWidget(msub)
        mh.addStretch(1)
        self._master_sw = themed_switch()
        try:
            on = bool(self._get_all() if self._get_all else True)
        except Exception:
            on = True
        self._master_sw.blockSignals(True)
        self._master_sw.setChecked(on)
        self._master_sw.setProgressImmediate(1.0 if on else 0.0)
        self._master_sw.blockSignals(False)
        self._master_sw.toggled.connect(self._toggle_all)
        mh.addWidget(self._master_sw)
        lay.addWidget(master)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(
            "QScrollArea{background:transparent;}"
            "QScrollArea>QWidget>QWidget{background:transparent;}")
        body = QWidget()
        body.setStyleSheet("background:transparent;")
        self._rows_host = QVBoxLayout(body)
        self._rows_host.setContentsMargins(0, 0, 0, 0)
        self._rows_host.setSpacing(8)
        self._rows_host.addStretch(1)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        # ---- 底部：一个主题色「+」 ----
        foot = QHBoxLayout()
        foot.addStretch(1)
        self._add_btn = QPushButton("+")
        self._add_btn.setFixedSize(34, 34)
        self._add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_btn.setToolTip("新建桌面卡片")
        self._add_btn.setStyleSheet(
            f"QPushButton{{background:{SiColors.THEME};border:none;border-radius:17px;"
            "color:#ffffff;font-size:20px;font-weight:600;padding-bottom:2px;}"
            f"QPushButton:hover{{background:{SiColors.THEME_HOVER};}}")
        self._add_btn.clicked.connect(self._new_board)
        foot.addWidget(self._add_btn)
        lay.addLayout(foot)

        self._rebuild_rows()
        try:
            self._host.boards_changed.connect(self._rebuild_rows)
        except Exception:
            pass
        self._fit_height()

    # ---------------------------------------------------------------- 投影
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self._panel.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
        for i in range(_SHADOW, 0, -1):
            alpha = int(38 * (1 - i / _SHADOW) ** 1.6)
            pen = QPen(QColor(10, 22, 38, max(0, alpha)))
            pen.setWidth(2)
            p.setPen(pen)
            rr = r.adjusted(-i * 0.45, -i * 0.35, i * 0.45, i * 0.55)
            p.drawRoundedRect(rr, _RADIUS + i * 0.3, _RADIUS + i * 0.3)
        p.end()

    def _fit_height(self) -> None:
        rows = max(1, len(boards_store.boards()))
        h = 200 + rows * 64 + 60
        h = max(430, min(720, h))
        self.setFixedSize(560 + _SHADOW * 2, h + _SHADOW * 2)
        self._panel.setGeometry(_SHADOW, _SHADOW,
                                self.width() - _SHADOW * 2, self.height() - _SHADOW * 2)

    # ---------------------------------------------------------------- 行
    def retheme(self) -> None:
        """主题切换：全部内联样式都是构造期求值，须逐控件重设。

        桌面列表窗此前无 retheme，主题切换后整窗颜色停留旧主题。
        行样式随行重建重求值（强制绕过 _last_snapshot 去重）。
        """
        self._panel.setStyleSheet(
            "QFrame#boardPanel{background:" + SiColors.DIALOG_BG_2 + ";"
            f"border:1px solid {SiColors.DIALOG_BORDER_2};border-radius:{_RADIUS}px;}}")
        self._title_lbl.setStyleSheet(f"color:{SiColors.TEXT_PRIMARY};")
        self._count_lbl.setStyleSheet(
            f"color:{SiColors.TEXT_SECONDARY};font-size:11px;")
        self._close_btn.setStyleSheet(
            f"QPushButton{{background:{SiColors.SURFACE};border:none;border-radius:13px;"
            f"color:{SiColors.TEXT_SECONDARY};font-size:12px;}}"
            f"QPushButton:hover{{background:{SiColors.LINE};color:{SiColors.TEXT_PRIMARY};}}")
        self._master_row.setStyleSheet(
            "QFrame#masterRow{background:" + SiColors.CARD + ";"
            f"border:1px solid {SiColors.LINE};border-radius:12px;}}")
        self._master_title.setStyleSheet(
            f"color:{SiColors.TEXT_PRIMARY};font-size:13px;font-weight:600;")
        self._master_sub.setStyleSheet(
            f"color:{SiColors.TEXT_SECONDARY};font-size:11px;")
        self._add_btn.setStyleSheet(
            f"QPushButton{{background:{SiColors.THEME};border:none;border-radius:17px;"
            "color:#ffffff;font-size:20px;font-weight:600;padding-bottom:2px;}"
            f"QPushButton:hover{{background:{SiColors.THEME_HOVER};}}")
        # 行样式/名称/开关都是构造期内联样式，整行重建重求值
        self._last_snapshot = None
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        if self._rows_host is None or self._closed:
            return
        # 读取持久化真值，兼容卡片自身或其它入口直接写入布局文件。
        snapshot = self._layout_snapshot()
        if self._last_snapshot is not None and snapshot == self._last_snapshot:
            return
        self._last_snapshot = snapshot
        while self._rows_host.count() > 1:
            item = self._rows_host.takeAt(0)
            if (w := item.widget()) is not None:
                w.deleteLater()
        metas = boards_store.boards()
        for meta in metas:
            self._rows_host.insertWidget(self._rows_host.count() - 1, self._make_row(meta))
        self._count_lbl.setText(f"共 {len(metas)} 张")
        try:
            if self._get_all is not None:
                on = bool(self._get_all())
                if self._master_sw.isChecked() != on:
                    self._master_sw.blockSignals(True)
                    self._master_sw.setChecked(on)
                    self._master_sw.setProgressImmediate(1.0 if on else 0.0)
                    self._master_sw.blockSignals(False)
        except Exception:
            pass
        self._fit_height()

    @staticmethod
    def _layout_snapshot():
        """仅管理页依赖字段的签名，用于过滤无关高频刷新。"""
        boards_store.invalidate()
        return tuple(
            (str(meta.get("id")), str(meta.get("name") or "桌面卡片"),
             bool(meta.get("enabled", True)),
             len((meta.get("settings") or {}).get("devices") or []))
            for meta in boards_store.boards()
        )

    def _count_devices(self, meta: dict) -> int:
        return len((meta.get("settings") or {}).get("devices") or [])

    def _make_row(self, meta: dict) -> QWidget:
        bid = meta["id"]
        row = QFrame()
        row.setObjectName("boardRow")
        row.setStyleSheet(
            "QFrame#boardRow{background:" + SiColors.CARD + ";"
            f"border:1px solid {SiColors.LINE};border-radius:12px;}}")
        row.setFixedHeight(60)
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 8, 12, 8)
        h.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(1)
        name = QLabel(str(meta.get("name", "桌面卡片")))
        name.setObjectName("boardName")
        name.setStyleSheet(f"color:{SiColors.TEXT_PRIMARY};font-size:14px;font-weight:600;")
        name.setToolTip("双击重命名")
        name.mouseDoubleClickEvent = lambda e, b=bid: self._rename(b)
        col.addWidget(name)
        sub = QLabel(f"{self._count_devices(meta)} 台设备"
                     + (" · 已显示" if meta.get("enabled", True) else " · 已隐藏"))
        sub.setStyleSheet(f"color:{SiColors.TEXT_SECONDARY};font-size:11px;")
        col.addWidget(sub)
        h.addLayout(col)
        h.addStretch(1)
        sw = themed_switch()
        checked = bool(meta.get("enabled", True))
        sw.blockSignals(True)
        sw.setChecked(checked)
        sw.setProgressImmediate(1.0 if checked else 0.0)
        sw.blockSignals(False)
        sw.setCursor(Qt.CursorShape.PointingHandCursor)
        sw.toggled.connect(lambda on, b=bid: self._toggle(b, on))
        h.addWidget(sw)
        # 右键行任意位置：重命名 / 删除
        row.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        row.customContextMenuRequested.connect(lambda _p, b=bid, w=row: self._show_row_menu(w, b))
        return row

    def _show_row_menu(self, row: QWidget, bid: str) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:" + SiColors.DIALOG_BG_2 + ";"
            f"border:1px solid {SiColors.DIALOG_BORDER_2};border-radius:8px;padding:4px;}}"
            "QMenu::item{padding:6px 24px;border-radius:6px;"
            f"color:{SiColors.TEXT_PRIMARY};font-size:13px;}}"
            "QMenu::item:selected{background:" + SiColors.LINE + ";}")
        act_rename = menu.addAction("重命名")
        act_delete = menu.addAction("删除")
        if len(boards_store.boards()) <= 1:
            act_delete.setEnabled(False)
        # 右键菜单跟随光标弹出；此前固定在行中心，看起来“不随光标移动”
        chosen = menu.exec(QCursor.pos())
        if chosen is act_rename:
            self._rename(bid)
        elif chosen is act_delete:
            self._delete(bid)

    def _delete(self, bid: str) -> None:
        if len(boards_store.boards()) <= 1:
            QMessageBox.warning(self, "无法删除", "至少保留一张桌面卡片")
            return
        try:
            self._host.delete_board(bid)
        except Exception:
            pass
        self._rebuild_rows()

    def _toggle(self, bid: str, checked: bool) -> None:
        try:
            self._host.set_board_visible(bid, bool(checked))
        except Exception:
            pass
        self._rebuild_rows()

    def _toggle_all(self, on: bool) -> None:
        try:
            if self._set_all is not None:
                self._set_all(bool(on))
            else:
                self._host.show_all(bool(on))
        except Exception:
            pass
        self._rebuild_rows()

    def _rename(self, bid: str) -> None:
        meta = boards_store.get(bid) or {}
        dlg = _RenameDialog(self, str(meta.get("name", "")))
        if dlg.exec() and dlg.value.strip():
            try:
                self._host.rename_board(bid, dlg.value.strip())
            except Exception:
                pass
            self._rebuild_rows()

    # ------------------------------------------------------------ 新建
    def _new_board(self) -> None:
        boards_store.invalidate()
        name = f"桌面卡片{len(boards_store.boards()) + 1}"
        try:
            meta = self._host.create_board(name, [], None)
        except Exception as err:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "无法新建", str(err))
            return
        try:
            self._host.resize_to_content(meta["id"])
        except Exception:
            pass
        self._rebuild_rows()

    # -------------------------------------------------------------- 拖动
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "_title_bar", None) and event.type() in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
                QEvent.Type.MouseButtonRelease):
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._drag_pos = event.globalPosition().toPoint() - self.pos()
                return True
            if event.type() == QEvent.Type.MouseMove:
                if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
                    self.move(event.globalPosition().toPoint() - self._drag_pos)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease:
                self._drag_pos = None
                return True
        return super().eventFilter(obj, event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not getattr(self, "_placed", False):
            self._placed = True
            if self.parent() is not None:
                pg = self.parent().frameGeometry()
                self.move(pg.center().x() - self.width() // 2,
                          max(40, pg.center().y() - self.height() // 2))

    def _cleanup_after_close(self) -> None:
        self._closed = True
        try:
            self._host.boards_changed.disconnect(self._rebuild_rows)
        except Exception:
            pass

    def done(self, result: int) -> None:  # noqa: D102
        # ✕ 按钮与 ESC 走 reject→done→hide，不经过 closeEvent；
        # 不在这里清理会让隐藏的对话框一直挂在 boards_changed 上
        self._cleanup_after_close()
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._cleanup_after_close()
        super().closeEvent(event)
