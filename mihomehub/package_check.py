# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline checks for a distributed executable; never create an account client."""
import json
import os
import sys
from pathlib import Path


def check_login(report_path):
    """Opt-in anonymous QR retrieval with a disposable, empty auth file.

    Never scan, poll, sign in, read user credentials or record QR/session URLs.
    """
    import ssl
    import traceback
    from tempfile import TemporaryDirectory
    import certifi
    from mijiaAPI import mijiaAPI
    report = {'ok': False, 'certificate_bundle_exists': Path(certifi.where()).is_file()}
    try:
        ssl.create_default_context(cafile=certifi.where())
        report['tls_context_ok'] = True
        with TemporaryDirectory() as folder:
            client = mijiaAPI(auth_data_path=str(Path(folder) / 'auth.json'))
            data = client._get_qr_login_data()
            report['ok'] = bool(data.get('loginUrl'))
            from PySide6.QtWidgets import QApplication
            from unittest.mock import Mock
            from mihomehub.ui.login_dialog import LoginDialog
            application = QApplication.instance() or QApplication([])
            dialog = LoginDialog(Mock(), Mock())
            dialog._show_qr_image(data['loginUrl'])
            report['qr_rendered'] = not dialog._qr_label.pixmap().isNull()
            report['ok'] = report['ok'] and report['qr_rendered']
            dialog.deleteLater()
            application.processEvents()
            session = getattr(client, 'session', None)
            if session is not None:
                session.close()
    except Exception as error:
        report['ok'] = False
        # Frame locations identify missing frozen dependencies without logging
        # request headers, credentials or temporary QR-login URLs.
        report['frames'] = [dict(file=f.filename, line=f.lineno, function=f.name)
                            for f in traceback.extract_tb(error.__traceback__)]
        report['causes'] = []
        while error is not None:
            report['causes'].append(dict(type=type(error).__name__,
                                        filename=str(getattr(error, 'filename', '') or '')))
            error = error.__cause__ or error.__context__
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if report['ok'] else 1


def check_startup(entrypoint, report_path, *, upgrade=False, board=False, features=False):
    """Run the real main-window/event-loop path with no account or cloud jobs."""
    from contextlib import ExitStack
    from tempfile import TemporaryDirectory
    from unittest.mock import Mock, patch
    from mihomehub.core import settings_store
    from mihomehub.ui import main_window
    from mihomehub import __version__, is_packaged

    class OfflineJobs:
        def __init__(self, parent=None):
            pass

        def submit(self, *args, **kwargs):
            pass  # Never execute a credential, device or cloud operation.

        def on_worker_stop(self, cleanup):
            pass  # No worker or transport is started in the offline package check.

        def shutdown(self):
            pass

    report = {'ok': False, 'checks': []}

    def ready(application, window):
        try:
            if not window.isVisible() or window.grab().isNull():
                raise RuntimeError('Main window was not displayed and rendered')
            if upgrade:
                if not settings_store.get_start_minimized():
                    raise RuntimeError('Upgrade changed the saved startup preference')
                if not settings_store.should_start_hidden():
                    raise RuntimeError('Subsequent startup no longer respects the saved preference')
            report.update(ok=True, version=__version__, packaged=is_packaged(),
                          checks=['windowed-entrypoint', 'main-window-startup', 'qt-event-loop'])
            if upgrade:
                report['checks'].append('upgrade-first-launch-visible-with-saved-tray-start')
            if board:
                _check_board_windows(application, window, Path(report_path), report, features=features)
            if features:
                _check_features(application, window, Path(report_path), report)
        except Exception as error:
            report.update(ok=False, error=f'{type(error).__name__}: {error}')
        finally:
            window._force_quit = True
            application.exit(0)

    try:
        with TemporaryDirectory() as folder, ExitStack() as stack:
            stack.enter_context(patch('mihomehub.core._json_store.data_file',
                                      side_effect=lambda name: Path(folder) / name))
            stack.enter_context(patch('mihomehub.core._json_store.data_dir', return_value=Path(folder)))
            stack.enter_context(patch.object(main_window, 'MijiaService', return_value=Mock()))
            stack.enter_context(patch.object(main_window, 'JobExecutor', OfflineJobs))
            stack.enter_context(patch('mihomehub.core.availability.NetworkMonitor.check_now'))
            if features:
                settings_store.set_theme_mode(os.getenv("MIHOMEHUB_CHECK_THEME", "system"))
                settings_store.set_ui_scale(float(os.getenv("MIHOMEHUB_CHECK_SCALE", "1")))
            settings_store.set_check_update_enabled(False)
            settings_store.set_start_minimized(upgrade)
            if board:
                settings_store.set_tray_intro_seen(True)
            if upgrade:
                settings_store.set_tray_intro_seen(True)
                settings_store.mark_version_started('1.0.2')
            entrypoint(ready)
    except Exception as error:
        report.update(ok=False, error=f'{type(error).__name__}: {error}')
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if report['ok'] else 1


def _check_board_windows(application, window, report_path, report, *, features=False):
    """Render the actual desktop window and open its settings with synthetic devices."""
    from PySide6.QtWidgets import QLabel, QPushButton
    from mihomehub.core import board_store, boards_store
    from mihomehub.core.models import DeviceInfo

    names = ("桌面显示器挂灯", "米家智能温湿度计3／客厅北窗",
             "Living room Display Light — USB-C #02",
             "DeskLamp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "灯", "<RGB>& 台灯（备用） ①")
    devices = [DeviceInfo(f"sample-{i}", name, "yeelink.light.lamp1", "模拟家庭", "书房", True)
               for i, name in enumerate(names)]
    board_id = boards_store.default_board()["id"]
    boards_store.BoardStoreView(board_id).save_devices([device.did for device in devices])
    board_store.set_enabled(True)
    boards_store.set_enabled(board_id, True)
    window._all_devices = devices
    window._known_power.update({device.did: True for device in devices[::2]})
    window._metrics.update({devices[1].did: "23.5°C  45%"})
    window._update_board_devices()
    window.show_board(raise_to_front=True)
    application.processEvents()
    board = window._board_host.board(board_id)
    if not board.isVisible():
        raise RuntimeError("Desktop board was not displayed")
    for device in devices:
        name = board._cards[device.did]._name
        layout = name._layout
        if layout.text() != device.name or not layout.lineCount():
            raise RuntimeError(f"Incomplete desktop device name: {device.name}")
        last = layout.lineAt(layout.lineCount() - 1)
        if last.textStart() + last.textLength() != len(device.name.encode('utf-16-le')) // 2:
            raise RuntimeError(f"Incomplete desktop device name: {device.name}")
        if last.y() + last.height() > name.height():
            raise RuntimeError(f"Clipped desktop device name: {device.name}")
    if not board.grab().save(str(report_path.with_suffix('.board.png'))):
        raise RuntimeError("Could not save desktop board screenshot")
    board._settings_btn.click()
    application.processEvents()
    dialog = window._board_dialogs[(board_id, 1)]
    labels = [widget.text() for cls in (QLabel, QPushButton) for widget in dialog.findChildren(cls)]
    for label in ("单排最多设备卡片数", "设备图标大小", "毛玻璃"):
        if any(label in text for text in labels):
            raise RuntimeError(f"Retired desktop board setting: {label}")
    if not dialog.isVisible() or not dialog.grab().save(str(report_path.with_suffix('.settings.png'))):
        raise RuntimeError("Could not capture desktop board settings")
    report['checks'].extend(('full-desktop-device-names', 'desktop-board-settings'))
    report['device_pixel_ratio'] = board.devicePixelRatioF()
    if features:
        from PySide6.QtTest import QTest
        QTest.qWait(260)
        dialog.grab().save(str(report_path.with_suffix(".settings.png")))
        store = boards_store.BoardStoreView(board_id)
        for value, status in ((30, False), (100, True)):
            dialog._opacity_slider.setValue(value)
            dialog._field_chips["status"].click()
            application.processEvents()
            image = board.grab().toImage()
            x = round(5 * image.devicePixelRatio())
            alpha = image.pixelColor(x, image.height() // 2).alpha()
            if (abs(alpha - 255 * value / 100) > 2 or board._show_status != status
                    or store.get_show_status() != status or store.get_opacity() != value / 100):
                raise RuntimeError(f"Board preview mismatch: {value}, {status}, {alpha}")
            image.save(str(report_path.with_suffix(f".board-{value}.png")))
            report["checks"].append(f"board-alpha-{alpha}-status-{status}")
        dialog._density_chips["compact"].click()
        dialog._radius_slider.setValue(18)
        dialog._field_chips["room"].click()
        dialog._field_chips["metric"].click()
        if (board._radius != 18 or board._card_size != "compact" or board._show_room
                or board._show_metric or store.get_radius() != 18 or store.get_show_room()
                or store.get_show_metric() or store.get_card_size() != "compact"):
            raise RuntimeError("Other board settings did not persist")
        report["checks"].append("board-size-radius-room-metrics")
    dialog.close()
    board.close()


def _check_features(application, window, report_path, report):
    """Offline real-window check. Never use the production Run entry."""
    from unittest.mock import patch
    from uuid import uuid4
    from PySide6.QtTest import QTest
    from mihomehub.core import settings_store as store
    from mihomehub.core.models import DeviceInfo
    from mihomehub.ui.settings_dialog import SettingsDialog

    window._logged_out = window._reconnecting = window._load_active = False
    window._network_online = True
    window._all_devices.append(DeviceInfo("sample-s", "小爱音箱", "xiaomi.wifispeaker.demo",
                                          "模拟家庭", "书房", True))
    window._sync_access_ui()
    window._update_tray_devices()
    # 构造设置页时就隔离启动项读取，避免正式 Run 已开启时第一次点击变为关闭。
    key = r"Software\MiHomeHubTest-" + uuid4().hex
    with patch.object(store, "_RUN_KEY", key):
        dialog = SettingsDialog(window, devices=window._all_devices)
    dialog.show()
    QTest.qWait(300)
    if not dialog._panel.grab().save(str(report_path.with_suffix(".theme.png"))):
        raise RuntimeError("Theme screenshot failed")
    page = dialog._appearance_scroll
    if page.verticalScrollBar().maximum() or page.horizontalScrollBar().maximum():
        raise RuntimeError(f"Theme page overflow: {page.verticalScrollBar().maximum()}, "
                           f"{page.horizontalScrollBar().maximum()}")
    dialog.show_tab(1)
    QTest.qWait(300)
    dialog._speaker_combo.setCurrentIndex(1)
    if not dialog._panel.grab().save(str(report_path.with_suffix(".features.png"))):
        raise RuntimeError("Features screenshot failed")
    if not store.get_voice_fab_enabled() or store.get_default_speaker_did() != "sample-s":
        raise RuntimeError("Default speaker selection failed")
    report["checks"].append("theme-no-overflow-speaker-selected")
    if report["packaged"]:
        import winreg
        with patch.object(store, "_RUN_KEY", key):
            try:
                dialog._autostart_toggle.click()
                if not store.get_autostart():
                    raise RuntimeError("Autostart registration failed")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                    report["autostart"] = winreg.QueryValueEx(handle, store._RUN_VALUE_NAME)[0]
                dialog._panel.grab().save(str(report_path.with_suffix(".autostart.png")))
                dialog._autostart_toggle.click()
                if store.get_autostart():
                    raise RuntimeError("Autostart removal failed")
            finally:
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
                except FileNotFoundError:
                    pass
        report["checks"].append("isolated-run-register-remove")
    elif dialog._autostart_toggle.isEnabled():
        raise RuntimeError("Source must not register the Python interpreter")
    else:
        report["checks"].append("source-autostart-disabled")
    for enabled in (False, True):
        dialog._tray_toggle.click()
        application.processEvents()
        if window._tray.is_available() != enabled or store.get_minimize_to_tray() != enabled:
            raise RuntimeError(f"Tray registration mismatch: {enabled}")
        dialog._voice_fab_toggle.click()
        if window._voice_fab.isHidden() == enabled or store.get_voice_fab_enabled() != enabled:
            raise RuntimeError("Voice button mismatch")
        quick = window._tray._quick
        if quick._voice_frame.isHidden() == enabled or dialog._speaker_item.isHidden() == enabled:
            raise RuntimeError("Voice controls out of sync")
        QTest.qWait(250)
        dialog._panel.grab().save(str(report_path.with_suffix(f".switches-{enabled}.png")))
    _check_tray_editor(application, window, dialog, report_path, report)
    dialog.reject()
    QTest.qWait(200)
    window._voice_fab.expand()
    QTest.qWait(1500)
    window._voice_fab.grab().save(str(report_path.with_suffix(".voice.png")))
    window._voice_fab.collapse()
    window._all_devices[-1].online = False
    window.apply_app_features()
    quick = window._tray._quick
    window._tray.show_quick()
    QTest.qWait(210)
    if quick._voice_edit.isEnabled() or window._voice_fab.isEnabled():
        raise RuntimeError("Offline speaker controls enabled")
    quick.grab().save(str(report_path.with_suffix(".no-speaker.png")))
    window._tray.hide_quick()
    window._all_devices[-1].online = True
    window.apply_app_features()
    report["checks"].append("no-online-speaker-disabled")
    from mihomehub.ui.about_dialog import AboutDialog
    from PySide6.QtGui import QDesktopServices
    about = AboutDialog(window, api_version="5.x")
    about.show()
    QTest.qWait(300)
    with patch.object(QDesktopServices, "openUrl", return_value=True) as launch:
        about._github_btn.click()
        if launch.call_args.args[0].toString() != "https://github.com/ShengTong1/MiHomeHub":
            raise RuntimeError("Unexpected repository link")
    if not about._panel.grab().save(str(report_path.with_suffix(".about.png"))):
        raise RuntimeError("About screenshot failed")
    about.reject()
    QTest.qWait(200)
    report["checks"].append("about-repository-link")
    _check_schedules(application, window, report_path, report)
    window._tray.show_quick()
    QTest.qWait(260)
    if not window._tray.is_quick_visible():
        raise RuntimeError("Tray popup unavailable")
    window._tray._quick.grab().save(str(report_path.with_suffix(".quick.png")))
    window._tray.hide_quick()
    report["checks"].extend(("tray-disable-enable-popup", "voice-global-switch"))



def _check_tray_editor(app, window, settings, path, report):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from mihomehub.core import tray_store
    quick = window._tray._quick
    window._tray.show_quick()
    QTest.qWait(250)
    quick._edit_btn.click()
    QTest.qWait(240)
    editor = window._tray_manager
    if not editor.isVisible() or not settings.isVisible() or editor.parentWidget() is not None:
        raise RuntimeError("Tray editor not independent")
    if not editor.windowFlags() & Qt.WindowStaysOnTopHint or editor._panel.graphicsEffect():
        raise RuntimeError("Incorrect tray editor flags or shadow")
    editor._checks["sample-0"].click()
    editor._checks["sample-1"].click()
    QTest.qWait(100)
    pix = editor.grab()
    img = pix.toImage()
    if any(img.pixelColor(x, y).alpha() for x in (0, img.width()-1) for y in (0, img.height()-1)):
        raise RuntimeError("Opaque editor corners")
    pix.save(str(path.with_suffix(".editor.png")))
    if app.platformName() == "windows":
        import ctypes
        point = editor.mapToGlobal(editor.rect().center())
        top = app.topLevelAt(point)
        report["editor_above_settings"] = top is editor
        if top is not editor or not ctypes.windll.user32.IsWindowEnabled(int(editor.winId())):
            raise RuntimeError("Editor covered or blocked")
    editor._save_btn.click()
    QTest.qWait(220)
    if tray_store.load() != ["sample-0", "sample-1"] or set(quick._sub_labels) != set(tray_store.load()):
        raise RuntimeError("Tray save did not reach visible rows")
    quick.grab().save(str(path.with_suffix(".tray-saved.png")))
    quick._edit_btn.click()
    QTest.qWait(220)
    editor = window._tray_manager
    if not editor._checks["sample-0"].isChecked():
        raise RuntimeError("Selection lost on reopen")
    quick.remove_tray_item_requested.emit("device", "sample-0")
    if editor._checks["sample-0"].isChecked() or tray_store.contains("sample-0"):
        raise RuntimeError("Removal not reflected in editor")
    editor.grab().save(str(path.with_suffix(".editor-removed.png")))
    editor.reject()
    window._tray.hide_quick()
    report["checks"].append("editor-layer-corners-save-reopen-remove")


def _check_schedules(app, window, path, report):
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMenu
    from mihomehub.core.scheduler import Scheduler, Rule
    from mihomehub.ui.schedule_dialog import ScheduleDialog
    scheduler = Scheduler()
    for i, time in enumerate(("07:30", "22:00")):
        scheduler.put(Rule.create(f"sample-{i}", time, "off" if i else "on"))
    dlg = ScheduleDialog(scheduler, window._all_devices, window)
    dlg.show()
    QTest.qWait(260)
    from PySide6.QtCore import Qt
    tasks = dlg.tasks
    tasks.setFocus()
    tasks.setCurrentRow(0)
    QTest.qWait(100)
    before = tasks.viewport().grab().toImage()
    QTest.keyClick(tasks, Qt.Key_Down)
    QTest.qWait(100)
    after = tasks.viewport().grab().toImage()
    if tasks.currentRow() != 1 or tasks.selectedItems() or before != after:
        raise RuntimeError("Keyboard navigation changed schedule row appearance")
    if not after.save(str(path.with_suffix(".focus.png"))):
        raise RuntimeError("Schedule screenshot failed")
    report["checks"].append("schedule-keyboard-no-highlight")
    tasks.itemWidget(tasks.item(1)).switch.click()
    QTest.qWait(240)
    if Scheduler().rules[dlg.selected().id].enabled or "sample-" in tasks.item(1).toolTip():
        raise RuntimeError("Schedule switch or identifier mismatch")
    dlg._panel.grab().save(str(path.with_suffix(".tasks.png")))
    pos = tasks.visualItemRect(tasks.item(1)).center()
    viewport = tasks.viewport()
    app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Mouse, pos, viewport.mapToGlobal(pos)))
    QTest.qWait(160)
    menu = app.activePopupWidget()
    if not isinstance(menu, QMenu) or [a.text() for a in menu.actions()] != ["启用", "编辑", "删除"]:
        raise RuntimeError("Schedule menu missing")
    menu.grab().save(str(path.with_suffix(".menu.png")))
    menu.actions()[1].trigger()
    menu.close()
    QTest.qWait(150)
    if not dlg.editing or "sample-" in dlg.device.currentText():
        raise RuntimeError("Schedule edit failed")
    dlg._panel.grab().save(str(path.with_suffix(".edit-task.png")))
    dlg.cancel()
    dlg.add()
    dlg.device.setCurrentIndex(0)
    QTest.qWait(140)
    dlg._panel.grab().save(str(path.with_suffix(".new-task.png")))
    dlg.reject()
    QTest.qWait(160)
    report["checks"].append("schedule-switch-persist-context-edit")


def check_package(report_path: str) -> int:
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    report = {'ok': False, 'checks': []}
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QIcon
        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        import qtawesome
        import qrcode
        import ssl
        import certifi
        from mihomehub import __version__, is_packaged, resource_path
        from mihomehub.core.service import MijiaService
        from mihomehub.ui.main_window import MainWindow
        from mihomehub.ui.theme_service import apply_theme
        from mihomehub.ui.voice_fab import VoiceFab

        application = QApplication.instance() or QApplication([])
        from PySide6.QtNetwork import QNetworkInformation
        if sys.platform == 'win32' and not QNetworkInformation.loadDefaultBackend():
            raise RuntimeError('Windows network information backend is missing')
        report['checks'].append('system-network-information')
        # Construct a real verified context, so missing auxiliary certificate
        # files fail offline before a release can reach the login screen.
        ssl.create_default_context(cafile=certifi.where())
        report['checks'].append('https-tls-context')
        for name in ['icon.png', 'icon.ico', 'tray_icon.png', 'tray_icon_light.png']:
            path = resource_path('mihomehub/ui/' + name)
            if not path.is_file() or QIcon(str(path)).pixmap(32, 32).isNull():
                raise RuntimeError('Missing or unreadable resource: ' + name)
        for path in ['mihomehub/ui/icons/tray-move.svg', 'mihomehub/ui/icons/mihomehub.svg']:
            if not resource_path(path).is_file():
                raise RuntimeError('Missing resource: ' + path)
        report['checks'].append('bundled-icons')
        if qtawesome.icon('mdi6.keyboard', color='#ffffff').pixmap(24, 24).isNull():
            raise RuntimeError('QtAwesome font rendering failed')
        report['checks'].append('qtawesome-font')
        for theme in ['light', 'dark']:
            apply_theme(theme, '#2563eb')
            from PySide6.QtWidgets import QWidget
            host = QWidget()
            host.resize(520, 240)
            assistant = VoiceFab(host)
            assistant.show()
            host.show()
            application.processEvents()
            if assistant.grab().isNull():
                raise RuntimeError('Widget rendering failed: ' + theme)
            host.close()
            host.deleteLater()
        report['checks'].append('light-dark-widget-rendering')
        from types import SimpleNamespace
        from mihomehub.core.models import DeviceInfo
        from mihomehub.core.diagnostics import build_report
        from mihomehub.ui.diagnostic_dialog import DiagnosticDialog
        sample = DeviceInfo('private-test-id', 'private-test-name', 'example.camera.test', '', '', True)
        sample_report = build_report(sample, observation={'attempted': True, 'stage': 'relay', 'error_code': 'RELAY'})
        if 'private-test-' in sample_report or '"error_code": "RELAY"' not in sample_report:
            raise RuntimeError('Diagnostic report privacy or error serialization failed')
        class DiagnosticJobs:
            def submit(self, function, on_success=None, on_error=None):
                on_success(function())
        diagnostic = DiagnosticDialog(SimpleNamespace(device_diagnostic_report=lambda *_: sample_report),
                                      DiagnosticJobs(), [sample])
        diagnostic.show()
        application.processEvents()
        if diagnostic.grab().isNull() or not diagnostic.copy.isEnabled() or diagnostic.preview.toPlainText() != sample_report:
            raise RuntimeError('Diagnostic report window failed')
        diagnostic.close()
        diagnostic.deleteLater()
        report['checks'].append('device-diagnostic-report-offline-check')
        from mihomehub.ui.tray_intro import TrayIntroDialog
        introduction = TrayIntroDialog()
        introduction.show()
        application.processEvents()
        if introduction.grab().isNull():
            raise RuntimeError('Tray introduction rendering failed')
        introduction.hide()
        introduction.deleteLater()
        report['checks'].append('first-run-tray-introduction')
        player = QMediaPlayer()
        video = QVideoWidget()
        player.setVideoOutput(video)
        report['checks'].append('qt-multimedia-initialization')
        qr = qrcode.QRCode()
        qr.add_data('MiHomeHub offline package check')
        qr.make(fit=True)
        import io
        qr.make_image().save(io.BytesIO(), format='PNG')
        report['checks'].append('qr-login-dependency')
        from mihomehub.core.camera_access import build_camera_source
        source = build_camera_source('offline-camera', 'chuangmi.camera.029a02',
            lambda *_: {'vendor': {'vendor': 4, 'vendor_params': {
                'p2p_id': 'offline-test', 'init_string': 'offline-test'}},
                'public_key': 'ab' * 32, 'sign': 'offline-test'})
        if len(source.client_public) != 64:
            raise RuntimeError('Camera key generation failed')
        report['checks'].append('camera-python-authorization')
        java = resource_path('tools/camera_relay/runtime/bin/java.exe')
        relay = resource_path('tools/camera_relay/camera-relay.jar')
        if java.exists() or relay.exists():
            import subprocess
            from mihomehub.core.camera_preview import launch_camera_helper
            with launch_camera_helper([str(java), '-cp', str(relay), 'CameraRelay', '--check'],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, encoding='utf-8',
                                      creationflags=subprocess.CREATE_NO_WINDOW) as result:
                try:
                    output, errors = result.communicate(timeout=20)
                except subprocess.TimeoutExpired:
                    result.kill()
                    result.communicate()
                    raise
                if result.returncode != 0 or 'CAMERA_RELAY_2' not in output:
                    # --check uses no device, credential or video-session input.
                    raise RuntimeError(f'Camera relay check exit={result.returncode}: {(errors or output)[:1000]}')
            report['checks'].append('camera-relay-offline-check')
        report.update(ok=True, version=__version__, packaged=is_packaged(),
                      python=sys.version.split()[0])
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if report['ok'] else 1
