# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""托盘项目管理对话框：设备勾选加入 + 排序页拖拽排序。"""

from PySide6.QtCore import QEvent, QPoint, QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import qtawesome as qta

from mihomehub.core import tray_store
from mihomehub.core.models import DeviceInfo
from mihomehub.core.device_controls import device_title, tray_eligible
from mihomehub.ui.overlay_dialog import OverlayDialog
from mihomehub.ui.si_theme import SiColors
from mihomehub.ui.tray.draggable_row import _DraggableRow


class TrayManagerDialog(OverlayDialog):
    """托盘快捷项管理：设备选项卡，拖拽排序 + 勾选加入。"""

    # 这个窗口总是叠在主窗口上打开：必须比主窗口亮一档，否则两者底色
    # 完全相同（都是 WINDOW_BG），边界和层次都看不出来（用户反馈）。
    PANEL_TONE = 1
    PANEL_SHADOW = False

    def _panel_qss(self):
        return (f"QFrame#overlayPanel {{ background: {SiColors.DIALOG_BG_1};"
                " border: none; border-radius: 16px; }")

    def __init__(self, devices: list[DeviceInfo], parent=None):
        # 与设备详情/添加抽屉同款观感：无边框圆角面板；
        # 但面板铺满窗口并带可拖拽标题栏，保持可移动性，无遮罩
        super().__init__(parent, overlay=False, modal=Qt.WindowModality.NonModal)
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
                            | Qt.WindowStaysOnTopHint)
        devices = [device for device in devices if tray_eligible(device)]
        self.setWindowTitle("编辑卡片")
        self._drag_did: str | None = None
        self.setAcceptDrops(True)
        self._devices = list(devices)
        self._current_room: str | None = None
        self._room_names = sorted({d.room_name or "未分配房间" for d in devices})
        self._device_rooms = {d.did: d.room_name or "未分配房间" for d in devices}
        self._device_rows: dict[str, QFrame] = {}
        # 设备顺序：排序页拖拽即时改写
        self._view = "list"
        self._order: list[dict] = tray_store.load_order()
        self._sort_rows: dict[str, _DraggableRow] = {}

        lay = QVBoxLayout(self._panel)
        lay.setContentsMargins(16, 12, 16, 16)
        lay.setSpacing(12)

        # 顶部标题栏：标题 + 关闭按钮，整个标题栏区域可拖动窗口
        title_bar = QFrame(self._panel)
        title_bar.setObjectName("trayTitleBar")
        title_bar.setAttribute(Qt.WA_StyledBackground, True)
        title_bar.setStyleSheet("QFrame#trayTitleBar { background: transparent; }")
        title_bar.setCursor(Qt.OpenHandCursor)
        self._title_bar = title_bar
        self._header_drag_pos = None
        # 标题栏整个区域可拖拽窗口：事件过滤器捕获，避免子控件吃掉事件
        title_bar.installEventFilter(self)
        header = QHBoxLayout(title_bar)
        header.setContentsMargins(4, 2, 4, 2)
        header.setSpacing(8)
        header_title = QLabel("编辑卡片")
        header_title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        header_title.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        header.addWidget(header_title)
        header.addStretch(1)
        header.addWidget(self._make_close_button())
        lay.addWidget(title_bar)

        self._subtitle = QLabel("勾选后点击保存生效")
        self._subtitle.setStyleSheet(f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        self._subtitle.setWordWrap(True)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        filter_row.addWidget(self._subtitle, stretch=1)
        self._room_btn = QPushButton("全部房间")
        self._room_btn.setAutoDefault(False)
        self._room_btn.setLayoutDirection(Qt.RightToLeft)
        self._room_btn.setIcon(qta.icon('mdi.chevron-down', color=SiColors.TEXT_SECONDARY))
        self._room_btn.setIconSize(QSize(14, 14))
        self._room_btn.setCursor(Qt.PointingHandCursor)
        self._room_btn.setFixedHeight(28)
        self._room_btn.setMaximumWidth(140)
        self._room_btn.setStyleSheet(
            f"QPushButton {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_PRIMARY};"
            " border: none; border-radius: 7px; padding: 0 8px; font-size: 9pt; }"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        self._room_btn.setToolTip("按房间筛选设备")
        self._room_btn.setAccessibleName("按房间筛选设备")
        self._room_btn.clicked.connect(self._show_room_menu)
        filter_row.addWidget(self._room_btn)
        lay.addLayout(filter_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        self._host = host
        self._list_lay = QVBoxLayout(host)
        self._list_lay.setContentsMargins(0, 0, 0, 0)
        self._list_lay.setSpacing(8)
        scroll.setWidget(host)
        lay.addWidget(scroll, stretch=1)
        # 与工作台一致：容器与对话框均接受拖拽，确保事件不被 viewport 拦截
        host.setAcceptDrops(True)
        scroll.viewport().setAcceptDrops(True)
        self._scroll = scroll

        # 排序页：只列已加入托盘的设备，长按拖拽调整
        sort_scroll = QScrollArea()
        sort_scroll.setWidgetResizable(True)
        sort_scroll.setFrameShape(QFrame.NoFrame)
        sort_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        sort_host = QWidget()
        sort_host.setStyleSheet("background: transparent;")
        self._sort_lay = QVBoxLayout(sort_host)
        self._sort_lay.setContentsMargins(0, 0, 0, 0)
        self._sort_lay.setSpacing(8)
        sort_scroll.setWidget(sort_host)
        sort_scroll.hide()
        lay.addWidget(sort_scroll, stretch=1)
        sort_host.setAcceptDrops(True)
        sort_scroll.viewport().setAcceptDrops(True)
        self._sort_scroll = sort_scroll
        self._sort_host = sort_host

        self._checks: dict[str, QPushButton] = {}
        selected = list(tray_store.load())
        self._baseline = set(selected)
        dev_map = {d.did: d for d in devices}
        # 已选设备按 tray_store 顺序排列，未选设备在线优先+按名排序追加
        ordered = [dev_map[d] for d in selected if d in dev_map]
        sel_set = set(selected)
        unordered = sorted(
            [d for d in devices if d.did not in sel_set],
            key=lambda d: (0 if d.online else 1, d.name))
        all_devs = ordered + unordered

        for dev in all_devs:
            row = QFrame()
            row.setObjectName("trayRow")
            row.setAttribute(Qt.WA_StyledBackground, True)
            row.setFixedHeight(48)
            row.setMaximumWidth(290)
            from PySide6.QtWidgets import QSizePolicy as _SP2
            row.setSizePolicy(_SP2.Preferred, _SP2.Fixed)
            row.setStyleSheet(self._row_style())
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 8, 16, 8)
            full_name = "  ·  ".join(filter(None, (device_title(dev), dev.room_name)))
            name = QLabel()
            name.setTextFormat(Qt.PlainText)
            name.setText(name.fontMetrics().elidedText(full_name, Qt.ElideRight, 220))
            name.setToolTip(full_name)
            name.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY if dev.online else f'{SiColors.OFFLINE_TEXT}'}; background: transparent;")
            rl.addWidget(name, stretch=1)
            btn = QPushButton("✓" if dev.did in selected else "+")
            btn.setFixedSize(28, 28)
            btn.setAutoDefault(False)
            btn.setCheckable(True)
            btn.setChecked(dev.did in selected)
            # 文字必须随勾选态同步：QSS 只负责背景色，固定文字会导致
            # 绿底显示加号 / 暗底显示对勾的错位（与详情页 set_added 一致）
            btn.toggled.connect(lambda checked, b=btn: b.setText("✓" if checked else "+"))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: {SiColors.SURFACE}; border: none; border-radius: 14px; color: {SiColors.TEXT_PRIMARY}; }}"
                f"QPushButton:checked {{ background: {SiColors.THEME}; color: {SiColors.ON_THEME_TEXT}; }}"
                f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}"
                f"QPushButton:checked:hover {{ background: {SiColors.THEME_HOVER}; }}")
            self._checks[dev.did] = btn
            rl.addWidget(btn)
            row._did = dev.did  # type: ignore[attr-defined]
            self._device_rows[dev.did] = row
            self._list_lay.addWidget(row)
        self._list_lay.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        cancel.setStyleSheet(
            f"QPushButton {{ background: {SiColors.SURFACE}; border: none; border-radius: 8px; padding: 6px 16px; color: {SiColors.TEXT_PRIMARY}; }}"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        ok = QPushButton("保存")
        ok.setCursor(Qt.PointingHandCursor)
        ok.setStyleSheet(
            f"QPushButton {{ background: {SiColors.THEME}; border: none; border-radius: 8px; padding: 6px 16px; color: {SiColors.ON_THEME_TEXT}; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {SiColors.THEME_HOVER}; }}")
        ok.clicked.connect(self.accept)
        self._save_btn = ok
        self._cancel_btn = cancel
        self._title_label = header_title
        btn_row.addWidget(cancel)
        btn_row.addWidget(ok)
        lay.addLayout(btn_row)

    def sync_selection(self, devices=None):
        if devices is not None:
            eligible = {d.did for d in devices if tray_eligible(d)}
            for did, btn in self._checks.items():
                btn.setEnabled(did in eligible)
                btn.setToolTip("" if did in eligible else "设备列表已更新，此设备暂不可选")
        # 只合并其他入口发生的变化，保留当前尚未提交的勾选。
        selected = set(tray_store.load())
        for did in self._baseline ^ selected:
            if did in self._checks:
                self._checks[did].setChecked(did in selected)
        for did, btn in self._checks.items():
            if not btn.isEnabled():
                btn.setChecked(did in selected)
        if selected != self._baseline and self._view == "sort":
            self._rebuild_sort_view()
        self._baseline = selected

    def accept(self):
        self.sync_selection()
        selected = [item["id"] for item in self.selected_order()]
        # 设备列表可能尚未完全加载。编辑可见设备时不删除暂缺的成员。
        selected.extend(did for did in tray_store.load() if did not in self._checks)
        try:
            tray_store.save(selected)
        except OSError:
            self._subtitle.setText("保存失败，请检查目录权限后重试")
            return
        # 保存后立即通知快捷窗，避免淡出期间重复提交或重开旧窗口。
        from PySide6.QtWidgets import QDialog
        QDialog.done(self, QDialog.Accepted)

    def _build_room_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setWindowFlag(Qt.FramelessWindowHint, True)
        menu.setWindowFlag(Qt.NoDropShadowWindowHint, True)
        menu.setAttribute(Qt.WA_TranslucentBackground, True)
        menu.setFont(QFont("Microsoft YaHei UI", 9))
        menu.setMinimumWidth(160)
        menu.setStyleSheet(
            f"QMenu {{ background: {SiColors.CARD}; border: 1px solid {SiColors.LINE};"
            " border-radius: 10px; padding: 6px; font-size: 9pt; }"
            f"QMenu::item {{ color: {SiColors.TEXT_PRIMARY}; padding: 8px 16px 8px 10px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: {SiColors.BTN_HOVER}; }}")
        for room in [None, *self._room_names]:
            action = menu.addAction(room if room is not None else "全部房间")
            action.setFont(menu.font())
            if room == self._current_room:
                action.setIcon(qta.icon('mdi.check', color=SiColors.THEME_DIM))
            action.triggered.connect(lambda _, value=room: self._set_room_filter(value))
        return menu

    def _show_room_menu(self) -> None:
        menu = self._build_room_menu()
        menu.exec(self._room_btn.mapToGlobal(self._room_btn.rect().bottomLeft()) + QPoint(0, 6))
        menu.deleteLater()

    def _set_room_filter(self, room: str | None) -> None:
        if room is not None and room not in self._room_names:
            return
        self._current_room = room
        self._room_btn.setText(room if room is not None else "全部房间")
        self._room_btn.setToolTip(f"按房间筛选设备 · {room or '全部房间'}")
        for did, row in self._device_rows.items():
            row.setVisible(room is None or self._device_rooms[did] == room)
        self._scroll.verticalScrollBar().setValue(0)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 事件已被标题栏过滤器处理，这里只处理空白面板（可忽略）
        self._header_drag_pos = None
        super().mousePressEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        # 标题栏拖拽：在 eventFilter 中捕获鼠标事件，子控件（标题/按钮）
        # 的事件也会先经过此处，统一处理窗口移动
        if obj is getattr(self, "_title_bar", None) and event.type() in (
            QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease
        ):
            if event.type() == QEvent.MouseButtonPress:
                if event.button() == Qt.LeftButton:
                    self._header_drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if event.type() == QEvent.MouseMove:
                if self._header_drag_pos is not None and event.buttons() & Qt.LeftButton:
                    self.move(event.globalPosition().toPoint() - self._header_drag_pos)
                return True
            if event.type() == QEvent.MouseButtonRelease:
                self._header_drag_pos = None
                return False  # 放行，让按钮点击生效
        return super().eventFilter(obj, event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._header_drag_pos = None
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._header_drag_pos = None
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 面板铺满整个窗口，保留四角圆角观感
        self._panel.setGeometry(self.rect())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None and parent.window() is not None and parent.window().isVisible():
            self._center_on_screen(340, 475)
            self.raise_()
            self._fade_in()
            return
        # 主窗口隐藏（托盘独立弹出）时稍高一些
        self._center_on_screen(340, 520)
        self.raise_()
        self._fade_in()

    # ---------- 排序页 ----------

    @staticmethod
    def _row_style(highlight: bool = False) -> str:
        """行样式：普通态带 hover，拖拽命中态描边高亮。"""
        if highlight:
            return (f"QFrame#trayRow {{ background: {SiColors.CARD_HOVER};"
                    f" border: 2px solid {SiColors.THEME}; border-radius: 10px; }}")
        return (f"QFrame#trayRow {{ background: {SiColors.CARD}; border: 1px solid {SiColors.LINE}; border-radius: 10px; }}"
                f"QFrame#trayRow:hover {{ background: {SiColors.CARD_HOVER}; }}")

    def _toggle_sort_view(self) -> None:
        self._switch_view("list" if self._view == "sort" else "sort")

    def _switch_view(self, view: str) -> None:
        self._view = view
        is_list = view == "list"
        self._scroll.setVisible(is_list)
        self._room_btn.setVisible(is_list)
        self._sort_scroll.setVisible(not is_list)
        if not is_list:
            self._rebuild_sort_view()
        self._update_subtitle()

    def _update_subtitle(self) -> None:
        if self._view == "sort":
            self._subtitle.setText("长按拖拽调整托盘设备的显示顺序")
        else:
            self._subtitle.setText("勾选后点击保存生效")

    def _rebuild_sort_view(self) -> None:
        """按当前勾选集合重建排序页：已加入的设备按顺序排列。"""
        self._clear_sort_layout()
        checked = self._checked_items()
        keys = {(it["type"], it["id"]) for it in checked}
        order = [it for it in self._order if (it["type"], it["id"]) in keys]
        seen = {(it["type"], it["id"]) for it in order}
        # 新勾选但还没进过 order 的项目追加到末尾
        order += [it for it in checked if (it["type"], it["id"]) not in seen]
        self._order = order
        if not order:
            # 空态：托盘还没加入任何项目，给一句引导而非空白页
            hint = QLabel("暂无已加入托盘的设备\n先在设备页勾选添加")
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hint.setWordWrap(True)
            hint.setStyleSheet(
                f"color: {SiColors.TEXT_MUTED}; background: transparent; font-size: 9pt;")
            self._sort_lay.addStretch(1)
            self._sort_lay.addWidget(hint)
            self._sort_lay.addStretch(1)
            return
        dev_map = {d.did: d for d in self._devices}
        for item in order:
            row = self._make_sort_row(item, dev_map)
            if row is None:
                continue
            self._sort_rows[item["id"]] = row
            self._sort_lay.addWidget(row)
        self._sort_lay.addStretch(1)

    def _make_sort_row(self, item: dict, dev_map: dict) -> _DraggableRow | None:
        if item["type"] != "device":
            return None
        dev = dev_map.get(item["id"])
        if dev is None:
            return None
        text = f"{device_title(dev)}  ·  {dev.room_name}"
        color = SiColors.TEXT_PRIMARY if dev.online else SiColors.OFFLINE_TEXT
        row = _DraggableRow(item["id"])
        row.setObjectName("trayRow")
        row.setAttribute(Qt.WA_StyledBackground, True)
        row.setFixedHeight(48)
        row.setMaximumWidth(290)
        from PySide6.QtWidgets import QSizePolicy as _SP4
        row.setSizePolicy(_SP4.Preferred, _SP4.Fixed)
        row.setStyleSheet(self._row_style())
        rl = QHBoxLayout(row)
        rl.setContentsMargins(10, 8, 16, 8)
        handle = QLabel()
        handle.setPixmap(qta.icon('mdi.drag', color=SiColors.TEXT_MUTED).pixmap(14, 14))
        handle.setStyleSheet("background: transparent;")
        rl.addWidget(handle)
        name = QLabel(text)
        name.setStyleSheet(f"color: {color}; background: transparent;")
        rl.addWidget(name, stretch=1)
        row.dragStarted.connect(self._on_drag_start)
        row.dragFinished.connect(self._on_drag_finish)
        return row

    def _clear_sort_layout(self) -> None:
        while self._sort_lay.count():
            lay_item = self._sort_lay.takeAt(0)
            if w := lay_item.widget():
                w.deleteLater()
        self._sort_rows.clear()

    def _checked_items(self) -> list[dict]:
        """当前勾选的托盘设备（按列表顺序）。"""
        items = []
        for i in range(self._list_lay.count()):
            lay_item = self._list_lay.itemAt(i)
            w = lay_item.widget() if lay_item else None
            did = getattr(w, "_did", None)
            if did and self._checks.get(did) is not None and self._checks[did].isChecked():
                items.append({"type": "device", "id": did})
        return items

    def _sync_order_from_layout(self) -> None:
        """把排序页当前布局顺序回写为待保存顺序。

        拖拽只改动布局，不回写的话 selected_order 会按进页时的旧顺序
        输出，用户拖完点保存后托盘顺序纹丝不动。
        """
        pos = {rid: i for i, rid in enumerate(self._sort_layout_ids())}
        self._order.sort(key=lambda it: pos.get(it["id"], len(pos)))

    def selected_order(self) -> list[dict]:
        """最终统一顺序：排序页顺序过滤到最终勾选集合，新勾选追加末尾。"""
        if self._sort_rows:
            # 排序页构建过：以当前布局顺序为准（拖拽结果即时回写）
            self._sync_order_from_layout()
        checked = self._checked_items()
        keys = {(it["type"], it["id"]) for it in checked}
        order = [it for it in self._order if (it["type"], it["id"]) in keys]
        seen = {(it["type"], it["id"]) for it in order}
        order += [it for it in checked if (it["type"], it["id"]) not in seen]
        return order

    def _sort_layout_ids(self) -> list[str]:
        """排序页当前布局顺序（供保存与测试读取）。"""
        result = []
        for i in range(self._sort_lay.count()):
            lay_item = self._sort_lay.itemAt(i)
            w = lay_item.widget() if lay_item else None
            rid = getattr(w, "_did", None)
            if rid:
                result.append(rid)
        return result

    def _on_drag_start(self, did: str) -> None:
        self._drag_did = did

    def _on_drag_finish(self) -> None:
        self._drag_did = None
        self._reset_row_styles()

    def _reset_row_styles(self) -> None:
        for r in self._sort_rows.values():
            r.setStyleSheet(self._row_style())

    def retheme(self) -> None:
        """主题切换：全部内联样式都是构造期求值，须逐控件重设。

        此前无 retheme 时，托盘管理窗在主题切换后颜色停留旧主题
        （继承的 OverlayDialog.retheme 只刷面板底色与关闭按钮）。
        """
        super().retheme()
        self._title_label.setStyleSheet(f"color: {SiColors.TEXT_PRIMARY}; background: transparent;")
        from mihomehub.ui.si_theme import primary_button_qss, secondary_button_qss
        self._save_btn.setStyleSheet(primary_button_qss("6px 16px"))
        self._cancel_btn.setStyleSheet(secondary_button_qss("6px 16px"))
        self._subtitle.setStyleSheet(
            f"color: {SiColors.TEXT_SECONDARY}; background: transparent; font-size: 9pt;")
        self._room_btn.setStyleSheet(
            f"QPushButton {{ background: {SiColors.SURFACE}; color: {SiColors.TEXT_PRIMARY};"
            " border: none; border-radius: 7px; padding: 0 8px; font-size: 9pt; }"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}")
        self._room_btn.setIcon(
            qta.icon('mdi.chevron-down', color=SiColors.TEXT_SECONDARY))
        dev_map = {d.did: d for d in self._devices}
        for did, row in self._device_rows.items():
            row.setStyleSheet(self._row_style())
            dev = dev_map.get(did)
            online = dev.online if dev is not None else True
            for label in row.findChildren(QLabel):
                label.setStyleSheet(
                    f"color: {SiColors.TEXT_PRIMARY if online else SiColors.OFFLINE_TEXT};"
                    " background: transparent;")
            btn = self._checks.get(did)
            if btn is not None:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {SiColors.SURFACE}; border: none;"
                    f" border-radius: 14px; color: {SiColors.TEXT_PRIMARY}; }}"
                    f"QPushButton:checked {{ background: {SiColors.THEME};"
                    f" color: {SiColors.ON_THEME_TEXT}; }}"
                    f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}"
                    f"QPushButton:checked:hover {{ background: {SiColors.THEME_HOVER}; }}")
        self._reset_row_styles()
        # 排序行内部控件（拖拽柄/名称/房间）同样冻结旧色，重建视图最稳妥
        if self._view == "sort":
            self._rebuild_sort_view()

    def _sort_drop_pos(self, point):
        """对话框坐标 → 排序页内容坐标（viewport 外再按 viewport 映射补正）。"""
        pos = self._sort_host.mapFrom(self, point)
        if not self._sort_host.rect().contains(pos):
            vp = self._sort_scroll.viewport()
            pos = self._sort_host.mapFrom(vp, vp.mapFrom(self, point))
        return pos

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasText() and e.mimeData().text() in self._sort_rows:
            self._drag_did = e.mimeData().text()
            e.acceptProposedAction()
        elif self._drag_did:
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasText() and e.mimeData().text() in self._sort_rows:
            self._drag_did = e.mimeData().text()
        if not self._drag_did:
            e.ignore()
            return
        pos = self._sort_drop_pos(e.position().toPoint())
        target_id, _after = self._hit_insert(pos)
        for rid, row in self._sort_rows.items():
            if rid == self._drag_did:
                continue
            row.setStyleSheet(self._row_style(highlight=rid == target_id))
        e.acceptProposedAction()

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        self._reset_row_styles()
        super().dragLeaveEvent(e)

    def dropEvent(self, e) -> None:  # noqa: N802
        self._reset_row_styles()
        did_text = e.mimeData().text() if e.mimeData().hasText() else self._drag_did
        if not did_text or did_text not in self._sort_rows:
            e.ignore()
            return
        self._drag_did = did_text
        self._apply_drop(did_text, self._sort_drop_pos(e.position().toPoint()))
        self._drag_did = None
        e.acceptProposedAction()

    def _hit_insert(self, pos) -> tuple[str | None, bool]:
        """落点目标：返回 (目标行 id, 是否插到目标之后)；id 为 None 表示列表末尾。

        半区模型：落在行上半区插其前、下半区插其后；行间空隙归入其下最近的
        行（插其前）；只有所有行下方才算末尾。按 y 坐标排序遍历而不依赖
        dict 插入顺序——拖拽重排后布局顺序与 dict 顺序会脱节。
        """
        rows = sorted(self._sort_rows.items(), key=lambda kv: kv[1].y())
        for rid, row in rows:
            g = row.geometry()
            if pos.y() < g.top():
                return rid, False
            if g.top() <= pos.y() < g.bottom():
                return rid, pos.y() > g.center().y()
        return None, True

    def _apply_drop(self, did: str, pos) -> None:
        """按落点坐标应用排序。可独立调用以便离屏测试。"""
        src_row = self._sort_rows.get(did)
        if src_row is None:
            return
        target_id, after = self._hit_insert(pos)
        if target_id == did:
            # 原地放下：保持原位不动
            return
        # 先移除源行再取目标索引：removeWidget 会让后续条目前移，
        # 用移除前算的索引插入会偏一位
        self._sort_lay.removeWidget(src_row)
        src_row.show()
        if target_id is None:
            # 所有行下方：移到末尾（最后一个 widget 之后、stretch 之前）
            self._sort_lay.insertWidget(max(0, self._sort_lay.count() - 1), src_row)
            self._sync_order_from_layout()
            return
        dst_row = self._sort_rows[target_id]
        dst_idx = self._sort_lay.indexOf(dst_row)
        if dst_idx < 0:
            return
        if after:
            dst_idx += 1
        self._sort_lay.insertWidget(dst_idx, src_row)
        self._sync_order_from_layout()

    # ---------- 页签 ----------

    def _make_tab_button(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(30)
        btn.setStyleSheet(
            f"QPushButton {{ background: {SiColors.SURFACE}; border: none; border-radius: 8px;"
            f" padding: 0 18px; color: {SiColors.TEXT_PRIMARY}; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {SiColors.BTN_HOVER}; }}"
            f"QPushButton:checked {{ background: {SiColors.THEME}; color: {SiColors.ON_THEME_TEXT}; }}"
            f"QPushButton:checked:hover {{ background: {SiColors.THEME_HOVER}; }}")
        return btn

    def _switch_tab(self, index: int) -> None:
        is_list = self._view == "list"
        self._scroll.setVisible(is_list)
        self._room_btn.setVisible(is_list)
        self._update_subtitle()
