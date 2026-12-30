"""主题预览的调色板隔离、单次广播与卡片复用。"""
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from mihomehub.core.models import DeviceInfo
from mihomehub.ui import si_theme as theme
from mihomehub.ui import theme_service
from mihomehub.ui.device_card import DeviceCard
from mihomehub.ui.main_window import MainWindow
from mihomehub.ui.settings_dialog import SettingsDialog


@pytest.fixture(autouse=True)
def restore_theme():
    app = QApplication.instance() or QApplication([])
    before = theme.current_theme(), theme.current_accent(), theme.window_bg_override()
    yield app
    theme.set_theme(before[0])
    theme.set_accent(before[1])
    theme.set_window_bg_override(before[2])
    theme.sync_siui_colors()


@pytest.mark.parametrize("mode", ["light", "dark", "system"])
@pytest.mark.parametrize("accent", ["blue", "#AABBCC"])
def test_palette_cache_tracks_all_inputs(mode, accent):
    theme.set_theme(theme_service.effective_theme(mode))
    theme.set_accent(accent)
    for bg in ("#20242A", "#F5F2EC", None, "#20242A"):
        theme.set_window_bg_override(bg)
        values = theme.palette()
        expected = bg.lower() if bg else theme.PALETTES[theme.current_theme()]["WINDOW_BG"]
        assert values["WINDOW_BG"] == expected
        assert values["THEME"] == theme.accent_colors()["THEME"]
        values.clear()
        assert theme.SiColors.WINDOW_BG == expected
        assert expected in theme.build_qss()


def test_color_group_does_not_retain_preview_history():
    from mihomehub.siui.core import SiGlobal
    theme.sync_siui_colors()
    base = SiGlobal.siui.colors.reference.reference
    for mode in ("dark", "light", "dark"):
        theme.set_theme(mode)
        theme.sync_siui_colors()
        assert SiGlobal.siui.colors.reference.reference is base


def test_background_preview_and_cancel_are_atomic(monkeypatch):
    from mihomehub.core import board_store, settings_store
    monkeypatch.setattr(board_store, "get_bg", lambda: None)
    monkeypatch.setattr(settings_store, "get_theme_mode", lambda: "system")
    monkeypatch.setattr(settings_store, "get_theme_color", lambda: "green")
    host = QWidget()
    host.apply_app_bg = Mock()
    host.apply_theme_color = Mock()
    dialog = SettingsDialog(host)
    dialog._on_bg_selected("#20242A")
    dialog._on_bg_selected("#20242a")
    assert dialog._commit_bg_edit()
    host.apply_app_bg.assert_called_once_with("#20242A", mode="dark")
    dialog._on_color_selected("blue")
    dialog.reject()
    assert host.apply_app_bg.call_count == 2
    host.apply_app_bg.assert_called_with(None, mode="system", accent="green")
    host.deleteLater()


def test_theme_change_keeps_grid_without_device_io(monkeypatch):
    monkeypatch.setattr(QApplication, "topLevelWidgets", lambda: [])
    host = Mock(_tray=None, _board=None, _tab_buttons={})
    card = DeviceCard(DeviceInfo("fake", "测试", "test.light", "家", "客厅", True))
    host._cards = {"fake": card}
    card.set_metrics("23°C")
    card.set_busy(True)
    theme.set_window_bg_override("#20242a")
    MainWindow._on_theme_changed(host, "dark")
    host._rebuild_grid.assert_not_called()
    host._refresh_power_states.assert_not_called()
    assert card._busy and card._metrics_text == "23°C"
    assert card.style_data.background_color.name() == theme.SiColors.CARD
    assert theme.SiColors.INFO_TEXT in card._name_label.styleSheet()
    card.deleteLater()

@pytest.mark.parametrize("saved,system,background,expected", [
    ("system", "light", "#20242a", "light"),
    ("system", "dark", "#f5f2ec", "dark"),
    ("light", "dark", None, "light"),
    ("dark", "light", None, "dark"),
    ("dark", "light", "#20242a", "dark"),
    ("light", "dark", "#f5f2ec", "light"),
    ("light", "dark", "#20242a", "light"),
])
def test_saved_startup_theme_and_settings(monkeypatch, saved, system, background, expected):
    from mihomehub.core import settings_store, board_store
    monkeypatch.setattr(settings_store, "get_theme_mode", lambda: saved)
    monkeypatch.setattr(board_store, "get_bg", lambda: background)
    monkeypatch.setattr(theme_service, "_windows_app_theme", lambda: system)
    theme_service.apply_theme(settings_store.get_theme_mode(), settings_store.get_theme_color())
    controller = theme_service.ThemeController()
    assert controller.mode() == saved
    assert theme.current_theme() == expected
    host = QWidget()
    dialog = SettingsDialog(host)
    assert dialog._pending_mode == saved
    assert dialog._original_bg == (
        background if (saved, background) in {("dark", "#20242a"), ("light", "#f5f2ec")} else None
    )
    system = "dark" if system == "light" else "light"
    controller._sync_system_theme()
    assert theme.current_theme() == (system if saved == "system" else saved)
    host.deleteLater()
    controller.deleteLater()


def test_selecting_follow_theme_switches_legacy_fixed_mode_and_saves(monkeypatch, tmp_path):
    from mihomehub.core import board_store, settings_store
    monkeypatch.setenv("MIHOMEHUB_DATA_DIR", str(tmp_path))
    settings_store.set_theme_mode("dark")
    host = QWidget()
    host.apply_app_bg = Mock()
    dialog = SettingsDialog(host)
    follow = dialog._bg_buttons[None]
    assert not follow.isChecked()
    follow.click()
    assert follow.isChecked()
    host.apply_app_bg.assert_called_once_with(None, mode="system")
    assert settings_store.get_theme_mode() == "dark"
    dialog._save_and_accept()
    assert settings_store.get_theme_mode() == "system"
    assert board_store.get_bg() is None
    host.deleteLater()


def test_unknown_qt_scheme_fallback(monkeypatch):
    from PySide6.QtCore import Qt
    monkeypatch.setattr(theme_service, "_windows_app_theme", lambda: None)
    hints = Mock()
    monkeypatch.setattr(theme_service.QGuiApplication, "styleHints", lambda: hints)
    hints.colorScheme.return_value = Qt.ColorScheme.Unknown
    assert theme_service.effective_theme("system") == "light"
    hints.colorScheme.return_value = Qt.ColorScheme.Dark
    assert theme_service.effective_theme("system") == "dark"
