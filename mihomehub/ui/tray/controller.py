# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""系统托盘控制器：常驻图标 + 菜单 + 快捷窗口编排。"""

from PySide6.QtCore import QElapsedTimer, QSize, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from mihomehub.core.jobs import JobExecutor
from mihomehub.core.models import DeviceInfo
from mihomehub.core.service import MijiaService
from mihomehub.ui.tray.quick_window import TrayQuickWindow
from mihomehub.ui.popup_menu import style_popup_menu


class TrayController:
    """托盘图标控制器：常驻图标 + 快捷窗口 + 右键菜单。"""

    def __init__(self, service: MijiaService, jobs: JobExecutor, main_window, power_transport=None):
        self._service = service
        self._jobs = jobs
        self._main = main_window
        # 与主窗共享同一传输实例：主窗注入则沿用，否则快捷窗口自建默认云轮询
        self._power_transport = power_transport
        self._pending_show = False
        self._last_tray_click = QElapsedTimer()
        # 快捷窗口设为独立顶层窗口，不随主窗口模态对话框被阻塞
        self._create_quick_window()
        import os as _os
        if _os.environ.get("MIHOMEHUB_DEMO_TRAY") == "1":
            from PySide6.QtCore import QTimer as _QTimer
            _QTimer.singleShot(2600, self._quick.show_near_tray)

        # 使用自定义 tray_icon.png 作为托盘图标，提供多尺寸确保清晰
        from mihomehub import resource_path
        _icon_path = str(resource_path("mihomehub/ui/tray_icon.png"))
        _tray_icon = QIcon(_icon_path)
        _tray_icon.addFile(_icon_path, QSize(16, 16))
        _tray_icon.addFile(_icon_path, QSize(32, 32))
        _tray_icon.addFile(_icon_path, QSize(48, 48))
        self._tray = QSystemTrayIcon(_tray_icon, main_window)
        self._tray.setToolTip("单击图标打开浮窗控制设备")
        self._tray.activated.connect(self._on_activated)

        menu = QMenu()
        menu.setObjectName("appMenu")
        act_show = QAction("显示主窗口", menu)
        act_show.triggered.connect(self._show_main)
        menu.addAction(act_show)
        act_settings = QAction("设置", menu)
        act_settings.triggered.connect(self._on_settings)
        menu.addAction(act_settings)
        self._board_menu = menu.addMenu("桌面卡片")
        self._board_menu.aboutToShow.connect(self._rebuild_board_menu)
        act_reset_position = QAction("托盘悬浮窗位置还原", menu)
        act_reset_position.triggered.connect(self._reset_quick_position)
        menu.addAction(act_reset_position)
        menu.addSeparator()
        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self._quit)
        menu.addAction(act_quit)
        style_popup_menu(menu)
        menu.aboutToShow.connect(
            lambda: (style_popup_menu(menu), style_popup_menu(self._board_menu)))
        self._tray.setContextMenu(menu)
        # 快捷窗口的信号接线统一在 _create_quick_window 内做一次，
        # 此处重复连接曾导致每次触发弹两次对话框

        # 托盘图标常驻，无需可用性检查也尝试显示
        self._tray.show()

    def _rebuild_board_menu(self) -> None:
        """每次弹出菜单重建「桌面卡片」子菜单：每块板勾选 + 管理入口。"""
        m = self._board_menu
        m.clear()
        host = getattr(self._main, "_board_host", None)
        if host is None:
            act = m.addAction("（暂无卡片）")
            act.setEnabled(False)
            return
        from mihomehub.core import board_store, boards_store  # noqa: F401
        for meta in boards_store.boards():
            act = QAction(str(meta.get("name", "桌面卡片")), m)
            act.setCheckable(True)
            act.setChecked(bool(meta.get("enabled", True)))
            act.toggled.connect(
                lambda checked, bid=meta["id"]: self._on_toggle_one_board(bid, checked))
            m.addAction(act)
        m.addSeparator()
        a_all = QAction("全部显示", m)
        a_all.triggered.connect(self._show_all_boards)
        m.addAction(a_all)
        a_none = QAction("全部隐藏", m)
        a_none.triggered.connect(self._hide_all_boards)
        m.addAction(a_none)
        m.addSeparator()
        a_manage = QAction("桌面管理…", m)
        a_manage.triggered.connect(lambda: self._main.show_board_list())
        m.addAction(a_manage)

    def _on_toggle_one_board(self, bid: str, checked: bool) -> None:
        host = getattr(self._main, "_board_host", None)
        if host is not None:
            host.set_board_visible(bid, bool(checked))

    def _show_all_boards(self) -> None:
        from mihomehub.core import board_store, boards_store
        board_store.set_enabled(True)
        for meta in boards_store.boards():
            boards_store.set_enabled(meta["id"], True)
        host = getattr(self._main, "_board_host", None)
        if host is not None:
            host.apply_visibility()

    def _hide_all_boards(self) -> None:
        from mihomehub.core import board_store
        board_store.set_enabled(False)
        host = getattr(self._main, "_board_host", None)
        if host is not None:
            host.apply_visibility()

    def apply_system_icon_theme(self, scheme) -> None:
        """刷新系统托盘图标；两种配色使用同一品牌设计。

        scheme 接受 Qt.ColorScheme 或 \"dark\"/\"light\" 字符串。
        """
        from PySide6.QtCore import Qt

        if isinstance(scheme, str):
            is_light = scheme == "light"
        else:
            is_light = scheme == Qt.ColorScheme.Light
        if is_light:
            icon_file = "mihomehub/ui/tray_icon_light.png"
        else:
            icon_file = "mihomehub/ui/tray_icon.png"
        from mihomehub import resource_path
        path = str(resource_path(icon_file))
        icon = QIcon(path)
        icon.addFile(path, QSize(16, 16))
        icon.addFile(path, QSize(32, 32))
        icon.addFile(path, QSize(48, 48))
        self._tray.setIcon(icon)

    def _create_quick_window(self) -> None:
        """创建快捷窗口并接线；主题切换时整窗重建复用。"""
        self._quick = TrayQuickWindow(
            self._service, self._jobs, None, power_transport=self._power_transport)
        state = ('offline' if not getattr(self._main, '_network_online', True) else
                 'signed_out' if getattr(self._main, '_logged_out', False) else 'ready')
        if callable(getattr(self._main, '_access_state', None)):
            state = self._main._access_state()
        self._quick.set_access_state(state)
        self._quick.manage_requested.connect(self._on_manage)
        self._quick.power_changed.connect(self._main._on_board_power_changed)
        self._quick.open_device_requested.connect(self._on_open_device)
        self._quick.remove_tray_item_requested.connect(self._main._remove_tray_item)
        self._quick.speaker_changed.connect(self._main._update_voice_fab)

    def refresh_speaker(self) -> None:
        self._quick._update_audio_bar()

    def refresh_audio_after_command(self, did: str) -> None:
        self._quick._audio_bar.refresh_after_command(did)

    def set_access_state(self, state: str) -> None:
        """把登录/网络状态转发给快捷窗口，供主窗口通过公开接口调用。"""
        self._quick.set_access_state(state)

    def _on_activated(self, reason) -> None:
        if reason not in (QSystemTrayIcon.ActivationReason.Trigger,
                          QSystemTrayIcon.ActivationReason.DoubleClick):
            return
        # 第一下立即响应，双击和它随后的松开通知不再切换第二次。
        if (self._last_tray_click.isValid()
                and self._last_tray_click.elapsed() < QApplication.doubleClickInterval()):
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
                self._last_tray_click.start()
            return
        self._last_tray_click.start()
        main = getattr(self, '_main', None)
        monitor = getattr(main, '_network_monitor', None)
        if callable(getattr(monitor, 'check_now', None)):
            monitor.check_now()
        if getattr(main, '_logged_out', False) and getattr(main, '_network_online', True):
            self._show_main()
            QTimer.singleShot(0, self._main, self._main._login_account)
            return
        quick = self._quick
        visible = quick.isVisible() or quick.is_explicitly_visible()
        if visible:
            quick.hide()
        else:
            quick.show_near_tray()

    def _show_main(self) -> None:
        self._quick.hide()
        self._main.show()
        self._main.raise_()
        self._main.activateWindow()
        if self._main.isMinimized():
            self._main.showNormal()

    def _quit(self) -> None:
        self._tray.hide()
        # 标记为强制退出，避免 closeEvent 拦截为隐藏到托盘
        self._main.request_force_quit()
        self._main.close()
        # quitOnLastWindowClosed 为 False 时需显式退出事件循环
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _on_manage(self) -> None:
        self._main.show_tray_manager()

    def _on_settings(self) -> None:
        # Settings belongs to the main window, not the auto-hiding quick popup.
        self._quick.hide()
        if self._main.isMinimized():
            self._main.showNormal()
        else:
            self._main.show()
        self._main.raise_()
        self._main.activateWindow()
        # Finish dismissing the tray context menu before entering the modal layer.
        QTimer.singleShot(0, self._main, self._main.show_settings)

    def _reset_quick_position(self) -> None:
        self._quick.reset_position()

    def _on_open_device(self, did: str) -> None:
        # 托盘、主界面、桌面卡片统一打开同一个控制页。灯不再走快捷浮窗内嵌页，
        # 否则托盘与主界面是两套观感；统一交给主窗口的 generic 窗口。
        dev = next((d for d in self._main.devices() if d.did == did), None)
        if dev is None:
            return
        self._quick.hide()
        # 主窗口可能在托盘里（隐藏/最小化）：先把主界面还原出来，
        # 否则详情窗出现在“看不见的父界面”上，用户会以为点击没反应。
        try:
            if not self._main.isVisible() or self._main.isMinimized():
                self._main.showNormal()
            self._main.raise_()
            self._main.activateWindow()
        except Exception:
            pass
        opener = getattr(self._main, "_on_open_device", None)
        if opener is None:
            return
        opener(did)

    def set_devices(self, devices: list[DeviceInfo], known_power: dict[str, bool | None]) -> None:
        self._quick.set_devices(devices, known_power)

    def update_power_states(self, states: dict[str, bool | None]) -> None:
        """轮询状态回传：只更新行内按钮，避免每次轮询整列表重建。"""
        updater = getattr(self._quick, "update_power_states", None)
        if updater is not None:
            updater(states)

    def set_metrics(self, metrics: dict[str, str | None]) -> None:
        self._quick.set_metrics(metrics)
        if self._pending_show:
            # 重建前窗口正显示着：设备填充完毕后再呼出，避免空窗口闪现
            self._pending_show = False
            self._quick.show_near_tray()

    def retheme(self) -> None:
        """主题切换：整个快捷窗口重建。

        快捷窗口的内联样式散布在窗框/音频栏/语音条/设备行/工具条
        多处，逐控件补样式总有遗漏（曾反复出现新旧色混杂残留）；
        整窗重建让全部样式天然取新调色板。设备与开关状态由主窗口
        在本调用之后立刻 set_devices 推送，显示状态在此登记。
        """
        was_visible = self._quick.isVisible() or self._quick.is_explicitly_visible()
        self._quick.hide()
        self._quick.deleteLater()
        self._create_quick_window()
        self._pending_show = was_visible

    def hide_quick(self) -> None:
        self._quick.hide()

    def is_quick_visible(self) -> bool:
        """快捷面板是否处于用户显式唤起状态（用于管理窗关闭后复原）。"""
        return bool(self._quick.isVisible() or self._quick.is_explicitly_visible())

    def show_quick(self) -> None:
        """按原位置重新呼出快捷面板（管理窗关闭后调用，避免面板被关掉）。"""
        try:
            self._quick.show_near_tray()
        except Exception:
            pass

    def set_tray_visible(self, visible: bool) -> None:
        """按设置开关托盘图标显隐：开启时常驻图标可见，关闭时隐藏。"""
        try:
            self._tray.setVisible(visible)
        except Exception:
            pass

    def is_available(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()
