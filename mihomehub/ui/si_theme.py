# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""主题中枢：深/浅双调色板、动态 SiColors 代理、全局 QSS 生成。

视觉语言：中性背景与卡片，搭配绿/粉/黄/蓝四套主题色。
每套主题色分别提供深浅模式的主色、浅底、边框与交互色。

用法约定：
- 界面代码一律 `from mihomehub.ui.si_theme import SiColors` 后取
  `SiColors.CARD` 等语义色——SiColors 经元类动态代理当前调色板，
  主题切换后新构建的控件自动取到新值；
- 内联样式是构造时求值的 f-string，已显示的界面在切换主题后由
  调用方刷新（设备卡片原位换色，托盘快捷窗口重建）；
- 全局 QSS 由 build_qss() 生成，切换时整块替换。
"""

from string import Template
import re
from functools import lru_cache
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLineEdit, QSizePolicy

from mihomehub.siui.components.button import SiSwitchRefactor, SiToggleButtonRefactor

if TYPE_CHECKING:
    from PySide6.QtWidgets import QComboBox

    from mihomehub.siui.components.label import SiLabelRefactor

# ----------------------------------------------------------------------------
# 与主题色无关的固定语义色
# ----------------------------------------------------------------------------
DANGER = "#c0392b"             # 危险红（关闭按钮 hover 等）
DANGER_TEXT = "#e57373"
WHITE = "#ffffff"

# ----------------------------------------------------------------------------
# Z2 毛玻璃微噪点：48px 平铺纹理（2%~3% 灰度），仅用于菜单/临时浮窗
# ----------------------------------------------------------------------------
_NOISE_CACHE: str | None = None


def _noise_url() -> str:
    """生成一次噪点 PNG 并返回正斜杠路径；无 GUI 环境时返回空串。"""
    global _NOISE_CACHE
    if _NOISE_CACHE is not None:
        return _NOISE_CACHE
    try:
        import os
        import tempfile
        from PySide6.QtGui import QGuiApplication, QImage
        if QGuiApplication.instance() is None:
            _NOISE_CACHE = ''
            return ''
        import random
        img = QImage(48, 48, QImage.Format_ARGB32)
        img.fill(0)
        rnd = random.Random(20261211)
        for y in range(48):
            for x in range(48):
                if rnd.random() < 0.55:
                    a = rnd.randint(5, 12)
                    img.setPixelColor(x, y, __import__('PySide6.QtGui', fromlist=['QColor']).QColor(9, 14, 22, a))
        path = os.path.join(tempfile.gettempdir(), 'mihomehub_glass_noise.png')
        img.save(path, 'PNG')
        _NOISE_CACHE = path.replace(os.sep, '/')
    except Exception:
        _NOISE_CACHE = ''
    return _NOISE_CACHE

# ----------------------------------------------------------------------------
# 深/浅调色板：语义键 -> 色值。新增颜色一律进这里，不要在界面代码写死
# ----------------------------------------------------------------------------
PALETTES: dict[str, dict[str, str]] = {
    "dark": dict(
        WINDOW_BG="#0B0F15",
        WINDOW_BG_SOFT="#121A24",
        GLASS_BG="rgba(26, 27, 32, 0.72)",
        WINDOW_GLOW="#101B27",
        TITLE_BAR_BG="#1a1b20",
        TITLE_BAR_BORDER="#252630",
        CARD="#2a2c32",
        ACCENT_SURFACE="#203c36",
        CARD_HOVER="#333540",
        CARD_BORDER_HOVER="#404252",
        SURFACE="#2e2f36",          # 输入框/小按钮/Toast 底
        # 次级控件（刷新/编辑/关闭/桌面卡片管理里的勾选行）底色与描边。
        # 桌面卡片移植自 MiHome-Windows，其 QSS 依赖 CTRL_* 三键，这里补齐。
        CTRL_BG="#2e2f36",
        CTRL_BG_HOVER="#3a3b44",
        CTRL_BORDER="#2e2f36",      # 深色下与底色同值=视觉无描边，保持原质感
        FLOAT_SURFACE="#424650",    # 悬浮输入框和通知与设备卡片拉开层次
        FLOAT_BORDER="#606775",
        TRAY_CARD="#393d46",
        TRAY_CARD_HOVER="#454b56",
        CAMERA_TAG_BG="#df2525",
        SURFACE_PRESSED="#1f1f23",  # 电源钮忙碌底
        PRESSED="#17171a",          # 按下态
        BTN_PRESSED="#25262e",      # 次级按钮按下
        BTN_HOVER="#3a3b44",
        LINE="#35363f",
        DIALOG_BG_1="#17212E",     # 一级弹窗（设备详情/抽屉）：比主窗口亮一档
        DIALOG_BG_2="#26364A",     # 二级弹窗（设置/卡片管理）：再亮一档
        DIALOG_BORDER_1="#32425A",
        DIALOG_BORDER_2="#465B78",
        SCROLLBAR="#35363f",
        ON_LIGHT_TEXT="#111111",
        ON_DARK_TEXT="#ffffff",
        SCROLLBAR_HOVER="#4a4b55",
        TEXT_PRIMARY="#e8e8ea",
        INFO_TEXT="#e8e8ea",
        TEXT_SECONDARY="#8a8b93",
        TEXT_MUTED="#7c7d83",
        TEXT_SUBTLE="#9a9aa0",
        TEXT_DISABLED="#555558",
        TEXT_FAINT="#444448",
        OFFLINE_CARD="#1a1b20",
        OFFLINE_TEXT="#6e6e78",
        OFFLINE_SUB="#5a5b64",
        ICON_DIM="#7a7b83",
        ICON_MUTED="#a0a0aa",
        HOME_HOVER="#b9babf",
        HOME_PRESSED="#85868b",
        THUMB="#ffffff",               # 滑块拇指：深色模式白
        STATE_OFF="#40434f",
        POWER_OFF_BG="#454b57",
        POWER_OFF_INK="#d5dae3",
        POWER_OFF_HOVER="#535d6c",
        STATE_UNKNOWN_BG="#222227",
        STATE_UNKNOWN_BORDER="#3a3a40",
        STATE_UNKNOWN_HOVER="#2a2a30",
        ERROR_TEXT="#e06060",
        DEL_TEXT="#9a6a6a",
        DEL_BORDER="#3a2f2f",
        DEL_BORDER_HOVER="#6b2f2f",
        WARN_BG="#3a2d12",
        WARN_BORDER="#5a4220",
        WARN_TEXT="#e8c87a",
    ),
    "light": dict(
        WINDOW_BG="#E9EFF6",
        WINDOW_BG_SOFT="#F5F8FB",
        GLASS_BG="rgba(255, 255, 255, 0.74)",
        WINDOW_GLOW="#DCEAF8",
        TITLE_BAR_BG="#f6f8fb",
        TITLE_BAR_BORDER="#e7edf4",
        CARD="#ffffff",
        ACCENT_SURFACE="#e6f5ef",
        CARD_HOVER="#f0f7f6",
        CARD_BORDER_HOVER="#b9dfd6",
        SURFACE="#edf2f7",
        # 次级控件底色与描边（浅色下用白底 + 淡描边，避免白字白底看不清）
        CTRL_BG="#ffffff",
        CTRL_BG_HOVER="#f1f3f7",
        CTRL_BORDER="#d5d8df",
        FLOAT_SURFACE="#edf2f7",
        FLOAT_BORDER="#dfe7f0",
        TRAY_CARD="#edf2f7",
        TRAY_CARD_HOVER="#e8eff5",
        CAMERA_TAG_BG="#df2525",
        SURFACE_PRESSED="#e4e6ea",
        PRESSED="#d9dade",
        BTN_PRESSED="#dfe1e6",
        BTN_HOVER="#e8eff5",
        LINE="#dfe7f0",
        DIALOG_BG_1="#FFFFFF",     # 一级弹窗：纯白，压在浅蓝主窗口上
        DIALOG_BG_2="#E8F0F9",     # 二级弹窗：浅灰蓝，和一级白、主窗底色都能分开
        DIALOG_BORDER_1="#D3DFEC",
        DIALOG_BORDER_2="#BCCEE0",
        SCROLLBAR="#c9cbd2",
        ON_LIGHT_TEXT="#111111",
        ON_DARK_TEXT="#ffffff",
        SCROLLBAR_HOVER="#b0b3bc",
        TEXT_PRIMARY="#182431",
        INFO_TEXT="#333333",
        TEXT_SECONDARY="#687d93",
        TEXT_MUTED="#8394a7",
        TEXT_SUBTLE="#8394a7",
        TEXT_DISABLED="#b4b6bc",
        TEXT_FAINT="#c6c8ce",
        OFFLINE_CARD="#f3f5f8",
        OFFLINE_TEXT="#7e8c9b",
        OFFLINE_SUB="#93a0ae",
        ICON_DIM="#85878e",
        ICON_MUTED="#9a9aa0",
        HOME_HOVER="#55565c",
        HOME_PRESSED="#75767c",
        THUMB="#9a9ea6",               # 滑块拇指：浅色模式中深灰（白底上清晰可见）
        STATE_OFF="#c4c8d0",
        POWER_OFF_BG="#edf2f7",
        POWER_OFF_INK="#687d93",
        POWER_OFF_HOVER="#e8eff5",
        STATE_UNKNOWN_BG="#ececef",
        STATE_UNKNOWN_BORDER="#c9cbd2",
        STATE_UNKNOWN_HOVER="#e2e3e8",
        ERROR_TEXT="#c62828",
        DEL_TEXT="#b05a5a",
        DEL_BORDER="#e8c5c5",
        DEL_BORDER_HOVER="#e09b9b",
        WARN_BG="#fdf3d8",
        WARN_BORDER="#e8d49a",
        WARN_TEXT="#8a6d1f",
    ),
}

# 当前主题；启动时由 theme_service.set_theme 写定
_current: str = "dark"
_accent: str = "green"
# 用户自定义背景色（同时作用于主窗口与桌面卡片）；None = 跟随主题
_bg_override: str | None = None

# 主色、悬停色、按下色、强调文字、浅底、选中边框、主色上的文字。
ACCENT_SCHEMES = {
    "green": {
        "light": ("#00cc92", "#00b883", "#00a375", "#00825d", "#e5faf3", "#80e5c8", "#ffffff"),
        "dark": ("#00cc92", "#26d4a2", "#00b883", "#5ce0bb", "#12382e", "#26856a", "#ffffff"),
    },
    "pink": {
        "light": ("#db2777", "#be185d", "#9d174d", "#be185d", "#fce7f3", "#f0a6c4", "#ffffff"),
        "dark": ("#db2777", "#be185d", "#9d174d", "#f9a8d4", "#3a1426", "#a34e75", "#ffffff"),
    },
    "yellow": {
        "light": ("#eab308", "#d5a207", "#bd9006", "#856404", "#fef3c7", "#e7c85a", "#ffffff"),
        "dark": ("#eab308", "#d5a207", "#bd9006", "#fde047", "#332b0a", "#96771a", "#ffffff"),
    },
    "blue": {
        "light": ("#2563eb", "#1d4ed8", "#1e3a8a", "#1d4ed8", "#dbeafe", "#93b4f5", "#ffffff"),
        "dark": ("#2563eb", "#1d4ed8", "#1e3a8a", "#93c5fd", "#132a4a", "#3b74b8", "#ffffff"),
    },
}


def set_accent(accent: str) -> None:
    global _accent
    from mihomehub.core.settings_store import normalize_theme_color
    normalized = normalize_theme_color(accent)
    if normalized is None:
        raise ValueError(f"未知主题色: {accent}")
    _accent = normalized


def current_accent() -> str:
    return _accent


def accent_colors() -> dict[str, str]:
    return _accent_values(_accent, _current)


def _accent_values(_accent: str, _current: str) -> dict[str, str]:
    if _accent.startswith("#"):
        main, hover, pressed, ink, surface, border, on_color = _custom_accent_colors(_accent, _current)
    else:
        main, hover, pressed, ink, surface, border, on_color = ACCENT_SCHEMES[_accent][_current]
    return dict(THEME=main, THEME_HOVER=hover, THEME_PRESSED=pressed,
                THEME_CHECKED_HOVER=hover, THEME_DIM=ink, ON_THEME_TEXT=on_color,
                SWITCH_THUMB=on_color, ACCENT_SURFACE=surface, ACCENT_BORDER=border,
                CARD_HOVER=surface, CARD_BORDER_HOVER=border)


def _mix_color(first: str, second: str, amount: float) -> str:
    a, b = QColor(first), QColor(second)
    return QColor(*(round(a.getRgb()[i] * (1 - amount) + b.getRgb()[i] * amount)
                    for i in range(3))).name()


def _luminance(color: str) -> float:
    channels = [component / 255 for component in QColor(color).getRgb()[:3]]
    linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
    return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))


def _contrast(first: str, second: str) -> float:
    a, b = sorted((_luminance(first), _luminance(second)))
    return (b + .05) / (a + .05)


# 主操作按钮（保存/添加/完成）的文字固定白色：这类按钮文字是"内容"，
# 不跟主题明暗翻转，彩色底上都一样。极亮强调色（黄）白字会糊，此时把
# 底色压暗一档（见 primary_bg），文字仍取白。
PRIMARY_TEXT = "#ffffff"


def primary_bg() -> str:
    """主操作按钮底色：强调色太亮（黄/浅绿）时压暗一档，保证白字可读。"""
    acc = accent_colors()
    if _luminance(acc["THEME"]) >= 0.5:
        return acc["THEME_DIM"]
    return acc["THEME"]


def primary_hover() -> str:
    """主按钮 hover 底色：与 primary_bg 保持同一明暗档，避免悬停时白字看不清。"""
    if primary_bg() == accent_colors()["THEME"]:
        return accent_colors()["THEME_HOVER"]
    return _mix_color(primary_bg(), "#ffffff", 0.12)


def primary_button_qss(padding: str = "6px 16px", radius: int = 8,
                       font_size: str | None = None) -> str:
    """实心主按钮（保存/添加/完成）：强调色底 + 固定白字。"""
    size = f" font-size: {font_size};" if font_size else ""
    return (
        f"QPushButton {{ background: {primary_bg()}; border: none;"
        f" border-radius: {radius}px; padding: {padding};"
        f" color: {PRIMARY_TEXT}; font-weight: 600;{size} }}"
        f"QPushButton:hover {{ background: {primary_hover()}; }}"
        f"QPushButton:disabled {{ background: {SiColors.SURFACE};"
        f" color: {SiColors.TEXT_DISABLED}; }}")


def secondary_button_qss(padding: str = "6px 16px", radius: int = 8,
                         font_size: str | None = None) -> str:
    """次级按钮（取消/刷新/编辑）：控件底色 + 描边，浅色模式下也有边界。"""
    size = f" font-size: {font_size};" if font_size else ""
    return (
        f"QPushButton {{ background: {SiColors.CTRL_BG};"
        f" border: 1px solid {SiColors.CTRL_BORDER};"
        f" border-radius: {radius}px; padding: {padding};"
        f" color: {SiColors.TEXT_PRIMARY};{size} }}"
        f"QPushButton:hover {{ background: {SiColors.CTRL_BG_HOVER}; }}"
        f"QPushButton:disabled {{ color: {SiColors.TEXT_DISABLED}; }}")


def check_toggle_qss(diameter: int = 28, font_size: str | None = None) -> str:
    """圆形勾选按钮（设备/场景行的 ✓ / +）：选中态跟随主题色。"""
    size = f" font-size: {font_size};" if font_size else ""
    return (
        f"QPushButton {{ background: {SiColors.CTRL_BG};"
        f" border: 1px solid {SiColors.CTRL_BORDER};"
        f" border-radius: {diameter // 2}px;"
        f" color: {SiColors.TEXT_PRIMARY};{size} }}"
        f"QPushButton:checked {{ background: {SiColors.THEME};"
        f" border-color: {SiColors.THEME}; color: {SiColors.ON_THEME_TEXT}; }}"
        f"QPushButton:hover {{ background: {SiColors.CTRL_BG_HOVER}; }}"
        f"QPushButton:checked:hover {{ background: {SiColors.THEME_CHECKED_HOVER};"
        f" border-color: {SiColors.THEME_CHECKED_HOVER}; }}")


def _readable_ink(color: str, background: str) -> str:
    """保留色相并调整强调文字亮度，避免极亮/极暗输入造成文字消失。"""
    target = "#ffffff" if _luminance(background) < .2 else "#111111"
    for step in range(21):
        candidate = _mix_color(color, target, step / 20)
        if _contrast(candidate, background) >= 4.5:
            return candidate
    return target


@lru_cache(maxsize=128)
def _custom_accent_colors(color: str, mode: str) -> tuple[str, ...]:
    dark = mode == "dark"
    backdrop = PALETTES[mode]["CARD"]
    # Preserve the exact selected color on solid controls in both modes.
    # Only supporting surfaces and foreground contrast are derived from it.
    surface = _mix_color(backdrop, color, .24 if dark else .10)
    border = _mix_color(backdrop, color, .58 if dark else .35)
    ink = _readable_ink(color, surface)
    main = color
    on_color = "#ffffff" if _contrast("#ffffff", main) >= 4.5 else "#000000"
    hover = _mix_color(main, "#111111", .12)
    pressed = _mix_color(main, "#111111", .22)
    return main, hover, pressed, ink, surface, border, on_color


def current_theme() -> str:
    """当前主题名："dark" | "light"。"""
    return _current


def is_dark() -> bool:
    return _current == "dark"


def set_theme(theme: str) -> None:
    """切换当前调色板（仅改取色；全局刷新由 theme_service 编排）。"""
    global _current
    if theme not in PALETTES:
        raise ValueError(f"未知主题: {theme}")
    _current = theme


def palette() -> dict[str, str]:
    # QSS 构造器会追加键，公开接口始终返回独立副本。
    return _palette(_current, _accent, _bg_override).copy()


@lru_cache(maxsize=32)
def _palette(_current: str, _accent: str, _bg_override: str | None) -> dict[str, str]:
    values = {**PALETTES[_current], **_accent_values(_accent, _current)}
    if _bg_override:
        base = QColor(_bg_override)
        if base.isValid():
            bg = base.name()
            is_dark = background_mode(bg) == "dark"
            # 底色覆盖时，整套中性色都从所选底色推导：窗口、卡片、弹窗、
            # 描边与文字深浅一起联动，避免「主窗口变了、设置页还是旧底色」。
            ref = PALETTES["dark" if is_dark else "light"]
            for key in ("TEXT_PRIMARY", "TEXT_SECONDARY", "TEXT_MUTED",
                        "TEXT_DISABLED", "TEXT_FAINT", "INFO_TEXT",
                        "OFFLINE_TEXT", "OFFLINE_SUB", "PLACEHOLDER"):
                if key in ref:
                    values[key] = ref[key]
            toward = "#ffffff" if is_dark else "#000000"
            lift = 0.10 if is_dark else 0.05
            line_lift = 0.22 if is_dark else 0.14
            values["WINDOW_BG"] = bg
            values["WINDOW_BG_SOFT"] = _mix_color(bg, toward, 0.18)
            values["CARD"] = _mix_color(bg, toward, lift)
            values["SURFACE"] = _mix_color(bg, toward, lift * 0.6) if is_dark \
                else _mix_color(bg, toward, 0.03)
            values["LINE"] = _mix_color(bg, toward, line_lift)
            values["SCROLLBAR"] = _mix_color(bg, toward, line_lift)
            values["SCROLLBAR_HOVER"] = _mix_color(bg, toward, line_lift + 0.10)
            values["OFFLINE_CARD"] = _mix_color(bg, toward, 0.04)
            for key in ("DIALOG_BG_1", "DIALOG_BG_2"):
                values[key] = bg
            for key in ("DIALOG_BORDER_1", "DIALOG_BORDER_2"):
                values[key] = values["LINE"]
    return values


def background_mode(color: str) -> str:
    base = QColor(color)
    lum = (0.2126 * base.red() + 0.7152 * base.green() + 0.0722 * base.blue()) / 255
    return "dark" if lum < 0.5 else "light"


def compatible_background(mode: str, color: str | None) -> str | None:
    """挂件可独立保存底色，旧底色不能覆盖应用的明暗设置。"""
    if color and QColor(color).isValid():
        derived = background_mode(color)
        if mode == derived:
            return color
    return None


def set_window_bg_override(color: str | None) -> None:
    """设置主窗口/卡片统一背景色；传 None 恢复跟随主题。"""
    global _bg_override
    if color is None:
        _bg_override = None
        return
    value = QColor(color)
    _bg_override = value.name() if value.isValid() else None


def window_bg_override() -> str | None:
    return _bg_override


class _PaletteMeta(type):
    """让 SiColors.XXX 动态代理当前明暗模式与主题色。"""

    def __getattr__(cls, name: str) -> str:
        try:
            return _palette(_current, _accent, _bg_override)[name]
        except KeyError:
            raise AttributeError(
                f"SiColors 无此语义色: {name}，可用键见 PALETTES") from None


class SiColors(metaclass=_PaletteMeta):
    """主题色按当前配色动态获取；状态灯和危险色独立于主题色。"""

    ONLINE = "#3dbba4"
    DANGER = DANGER
    DANGER_TEXT = DANGER_TEXT
    WHITE = WHITE


# ----------------------------------------------------------------------------
# 全局 QSS 生成：模板占位符 $KEY，由当前调色板填充
# ----------------------------------------------------------------------------
_QSS_TEMPLATE = Template("""
* {
    font-family: "Microsoft YaHei UI", "Segoe UI";
    font-size: 10pt;
    color: $TEXT_PRIMARY;
}

QMainWindow, QDialog, QMessageBox {
    background: qradialgradient(cx:0.22, cy:0.02, radius:1.2,
        fx:0.22, fy:0.02, stop:0 $WINDOW_GLOW,
        stop:0.58 $WINDOW_BG, stop:1 $WINDOW_BG_SOFT);
}

QToolTip {
    font-family: "Microsoft YaHei UI", "Segoe UI";
    font-size: 8pt;
    font-weight: 400;
    color: $TEXT_PRIMARY;
    background: $CARD;
    border: 1px solid $LINE;
    border-radius: 4px;
    padding: 4px 7px;
}

QWidget#contentHost, QWidget#gridHost {
    background: $WINDOW_BG;
}

/* ---------- 内嵌标题栏（无边框窗口） ---------- */

QFrame#titleBar {
    background: $GLASS_BG;
    border-bottom: 1px solid rgba(0, 0, 0, 0.04);
}

QLabel#titleBarText {
    font-size: 9pt;
    font-weight: 600;
    color: $TEXT_SUBTLE;
    background: transparent;
}

QLabel#statusHint {
    color: $TEXT_SUBTLE;
    background: transparent;
    font-size: 9pt;
    padding: 4px 0;
}

/* ---------- 顶栏家庭切换器 ---------- */

QPushButton#homeSwitcher {
    background: transparent;
    border: none;
    padding: 2px 0;
    font-size: 20.4pt;
    font-weight: 600;
    color: $TEXT_PRIMARY;
    text-align: left;
}

QPushButton#homeSwitcher:hover {
    color: $HOME_HOVER;
}

QPushButton#homeSwitcher:pressed {
    color: $HOME_PRESSED;
}

/* ---------- 顶栏玻璃圆钮（刷新/设置/更多/卡片页） ---------- */

QPushButton#refreshBtn, QPushButton#settingsBtn,
QPushButton#moreBtn, QPushButton#boardPageSwitcher {
    background: transparent;
    border: none;
}

QPushButton#refreshBtn:hover, QPushButton#settingsBtn:hover,
QPushButton#moreBtn:hover, QPushButton#boardPageSwitcher:hover {
    background: $CARD_HOVER;
    border-color: #8FC7F5;
}

QPushButton#refreshBtn:pressed, QPushButton#settingsBtn:pressed,
QPushButton#moreBtn:pressed, QPushButton#boardPageSwitcher:pressed {
    background: $BTN_PRESSED;
}

/* ---------- 详情页功能卡片（电源行/滑块/模式/输入/只读） ---------- */

QFrame#propCard {
    background: $CARD;
    border: 1px solid $LINE;
    border-radius: 14px;
}
QFrame#propCard:hover {
    background: $CARD_HOVER;
    border-color: $CARD_BORDER_HOVER;
}

QPushButton#propCardToggle {
    background: transparent;
    border: none;
    color: $THEME;
    font-size: 9pt;
    padding: 2px 6px;
}

QPushButton#propCardToggle:hover {
    color: $THEME_HOVER;
}

/* ---------- 原生菜单（家庭切换/更多操作） ---------- */

QMenu#appMenu {
    background: $CARD;
    border: 1px solid $LINE;
    border-radius: 8px;
    padding: 4px;
}

QMenu#appMenu::item {
    padding: 5px 26px 5px 6px;
    border-radius: 6px;
    font-size: 10pt;
    text-align: left;
    color: $TEXT_PRIMARY;
}

QMenu#appMenu::item:selected {
    background: $BTN_HOVER;
}

QMenu#appMenu::item:checked {
    color: $THEME;
}

QMenu#appMenu::indicator {
    width: 12px;
    height: 12px;
    subcontrol-origin: padding;
    subcontrol-position: center right;
    right: 6px;
}

/* ---------- 详情面板 ---------- */

QLabel#panelTitle {
    font-size: 15pt;
    font-weight: 600;
    color: $TEXT_PRIMARY;
}

QLabel#panelSubtitle {
    color: $TEXT_SECONDARY;
    font-size: 9pt;
}

QLabel#panelMetricsValue {
    font-size: 19pt;
    font-weight: 300;
    letter-spacing: 0.4px;
    color: $TEXT_PRIMARY;
}

QScrollArea {
    background: transparent;
}

QLabel {
    background: transparent;
}

/* ---------- 原生数值框（详情面板输入行） ---------- */

QSpinBox, QDoubleSpinBox {
    background: $CARD;
    border: 1px solid $LINE;
    border-radius: 8px;
    padding: 5px 10px;
    selection-background-color: $THEME;
}

QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: $THEME;
}

/* ---------- 滚动条 ---------- */

QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: $SCROLLBAR;
    border-radius: 4px;
    min-height: 30px;
}

QScrollBar::handle:vertical:hover {
    background: $SCROLLBAR_HOVER;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    height: 0;
    background: none;
}

QScrollBar:horizontal {
    height: 0;
    background: transparent;
}

/* ---------- 通知浮层 ---------- */

QFrame#toastCard {
    background: $FLOAT_SURFACE;
    border: 1px solid $FLOAT_BORDER;
    border-radius: 10px;
}

/* ---------- 语音控制悬浮球 ---------- */

QPushButton#voiceBall {
    background: $THEME;
    border: none;
    border-radius: 27px;
}
QPushButton#voiceBall:hover {
    background: $THEME_HOVER;
}
QPushButton#voiceBall:pressed {
    background: $THEME_PRESSED;
}

QFrame#voicePanel {
    background: $FLOAT_SURFACE;
    border: 1px solid $FLOAT_BORDER;
    border-radius: 12px;
}
""")


_QSS_PLACEHOLDER_RE = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


def _qss_identifiers(template: str) -> set[str]:
    """提取模板占位符名。

    string.Template 无公开的 get_identifiers()（3.11 才在某些实现出现，
    且非标准 API），这里用正则直接扫描 $KEY，兼容全部受支持的 Python。
    """
    return set(_QSS_PLACEHOLDER_RE.findall(template))


def build_qss() -> str:
    """由当前调色板生成全局 QSS。"""
    values = palette()
    # 模板里用到的固定主题色
    values.update(
        DANGER=DANGER, WHITE=WHITE,
    )
    # 缺键早失败：模板新增占位符而某套调色板漏配时给出可读报错
    missing = _qss_identifiers(_QSS_TEMPLATE.template) - set(values)
    assert not missing, f"QSS 模板占位符缺少调色板键: {missing}"
    qss = _QSS_TEMPLATE.substitute(values)
    noise = _noise_url()
    if noise:
        qss += (
            '\nQMenu#appMenu, QFrame#toastCard {\n'
            f'    background-image: url("{noise}");\n'
            '    background-repeat: repeat;\n}\n'
        )
    return qss


# ----------------------------------------------------------------------------
# siui 全局色组联动：SiCapsuleComboBox 弹层、tooltip 等内部件取色自这里
# ----------------------------------------------------------------------------

def sync_siui_colors() -> None:
    """把 siui 全局色组切到当前主题，并覆盖主题 token 为米家绿。

    siui 内置 Bright/Dark 两套色组；覆盖后 siui 内部件的青绿与
    应用主题色完全一致（内置 Bright 组的青绿偏亮，不是米家绿）。
    """
    from mihomehub.siui.core import SiColor, SiGlobal
    from mihomehub.siui.gui.color_group import BrightColorGroup, DarkColorGroup

    # 原地链到新色组而非重新绑定：siui 控件构造时缓存了色组引用，
    # 重新绑定会让未重建的旧控件继续用旧调色板
    group = SiGlobal.siui.colors
    # 保留原始回退色组，避免每次预览都把上一套主题串进引用链。
    if not hasattr(group, "_mihome_base_reference"):
        group._mihome_base_reference = group.reference
    fresh = DarkColorGroup() if _current == "dark" else BrightColorGroup()
    fresh.assign(SiColor.THEME, SiColors.THEME)
    fresh.assign(SiColor.THEME_TRANSITION_A, SiColors.THEME)
    fresh.assign(SiColor.THEME_TRANSITION_B, SiColors.THEME_HOVER)
    fresh.assign(SiColor.SVG_THEME, SiColors.THEME)
    group.valid_state = False  # 本组命中即转 reference，绕过陈旧覆盖
    group.reference = fresh
    fresh.reference = group._mihome_base_reference
    # 图标包默认色：浅色底上用深灰
    SiGlobal.siui.iconpack.setDefaultColor("#D1CBD4" if _current == "dark" else "#5f6368")


# ----------------------------------------------------------------------------
# siui 控件工厂（仅保留项目实际用到的）
# ----------------------------------------------------------------------------

def themed_switch() -> SiSwitchRefactor:
    """bool 属性用的开关，开启态轨道为主题色。"""
    switch = SiSwitchRefactor()
    switch.style_data.background_color_starting = QColor(SiColors.THEME)
    switch.style_data.background_color_ending = QColor(SiColors.THEME)
    switch.style_data.thumb_color_checked = QColor(SiColors.SWITCH_THUMB)
    switch.update()
    return switch


def on_accent_text(alpha: float = 1.0) -> str:
    """强调色实心控件上的文字色；alpha<1 用于说明文案（比正文弱一档）。"""
    color = QColor(accent_colors()["ON_THEME_TEXT"])
    if alpha >= 1.0:
        return color.name()
    return (f"rgba({color.red()}, {color.green()}, {color.blue()},"
            f" {int(round(min(max(alpha, 0.0), 1.0) * 255))})")


def on_accent_overlay(alpha: float = 0.18) -> str:
    """强调色实心区域上的半透明浮层（小按钮底），自动与文字色反色。"""
    text_is_white = accent_colors()["ON_THEME_TEXT"].lower() == "#ffffff"
    base = QColor(0, 0, 0) if text_is_white else QColor(255, 255, 255)
    return (f"rgba({base.red()}, {base.green()}, {base.blue()},"
            f" {int(round(min(max(alpha, 0.0), 1.0) * 255))})")


def themed_label(text: str = "", color: str | None = None) -> "SiLabelRefactor":
    """自绘文字标签，颜色不受全局 QSS 影响；缺省为主文字色。"""
    from mihomehub.siui.components.label import SiLabelRefactor

    label = SiLabelRefactor()
    label.setText(text)
    label.setTextColor(color or SiColors.TEXT_PRIMARY)
    # QFrame 子类卡片加 WA_StyledBackground 后，某些渲染路径会让
    # 无样式表的 SiLabel 背景按 palette 画成不透明色块，必须显式
    # 强制透明（widget 级样式表优先级最高，直接覆盖任何级联来源）
    label.setStyleSheet("background: transparent;")
    return label


def themed_tab_button(text: str) -> SiToggleButtonRefactor:
    """房间筛选 tab，选中态为浅底强调色文字。"""
    button = SiToggleButtonRefactor()
    button.setText(text)
    # siui 按钮的默认 size hint 偏大且水平可扩展，强制固定尺寸
    # 避免三个 tab 在整行里分散排布
    button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    button.style_data.button_color = QColor("#00" + SiColors.CARD[1:])
    button.style_data.text_color = QColor(SiColors.TEXT_SECONDARY)
    button.style_data.toggled_button_color = QColor(SiColors.ACCENT_SURFACE)
    button.style_data.toggled_text_color = QColor(SiColors.THEME_DIM)
    button.style_data.hover_color = QColor("#1a" + SiColors.THEME[1:])
    button.style_data.idle_color = QColor("#00" + SiColors.THEME[1:])
    button.style_data.click_color = QColor("#40" + SiColors.THEME[1:])
    button.reloadStyleData()
    return button


class _SelectAllLineEdit(QLineEdit):
    """editable 下拉的输入框：聚焦/点击时自动全选。

    用户点进输入框直接输入新数字即整体替换（否则光标在末尾，
    输入会追加到 "100" 后变 "1001"）。
    """

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.selectAll()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        self.selectAll()


def themed_combo(options: list[str], current: str = "",
                 editable: bool = False) -> "QComboBox":
    """设置页等处的下拉选择器：原生 QComboBox + 主题化样式。

    曾用过 siui 的 SiCapsuleComboBox，但其胶囊风格与设置页卡片
    不搭且依赖图标包资源，改回原生控件按调色板着色。

    editable=True 时允许直接键入任意文本（如缩放百分比），下拉仍
    提供预设档位；输入不会插入列表（保持档位干净）。
    """
    import qtawesome as qta
    from PySide6.QtWidgets import QLabel, QComboBox

    class _NoWheelCombo(QComboBox):
        """禁用滚轮 + 自绘主题色下拉三角的原生下拉框。

        QSS 的 border 三角技巧在 down-arrow 上会渲染成色块长条，
        改为子控件摆一个 qtawesome 三角图标，颜色随调色板。
        """

        def __init__(self):
            super().__init__()
            self._arrow = QLabel(self)
            self._arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        def set_arrow_color(self, color: str) -> None:
            self._arrow.setPixmap(qta.icon('mdi.chevron-down', color=color).pixmap(14, 14))

        def resizeEvent(self, event) -> None:  # noqa: N802
            super().resizeEvent(event)
            self._arrow.move(self.width() - 20, (self.height() - 14) // 2)

        def wheelEvent(self, event) -> None:  # noqa: N802
            # 禁用滚轮切换：设置页滚动浏览时容易误改选项
            event.ignore()

    combo = _NoWheelCombo()
    combo.addItems(options)
    if editable:
        combo.setEditable(True)
        # 键入文本不进列表，档位保持预设干净；回车/失焦提交由调用方处理
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        # 替换输入框为自动全选版：聚焦/点击即全选，直接输入整体替换
        combo.setLineEdit(_SelectAllLineEdit(combo))
        # 关键：移除 completer 关闭自动补全——否则输入 "12" 会被自动匹配
        # 替换成列表里的 "125%" 之类（用户反馈「输 2 变 75」即此）。
        # 必须在 setLineEdit 之后：setLineEdit 会重置 completer。
        combo.setCompleter(None)
        combo.setCurrentText(current)
    elif current and current in options:
        combo.setCurrentText(current)
    combo.setCursor(Qt.CursorShape.PointingHandCursor)
    combo.setFixedHeight(32)
    # 选项最多四个字，固定窄宽即可，避免被布局撑得过宽；
    # 可编辑下拉同样保持此宽度，与设置页其他下拉（如主题配色）一致。
    # 弹出列表异常（压缩成几像素）的原因是 drop-down 区被隐藏，
    # 由 apply_combo_qss(editable=True) 保留 24px 下拉区解决，与宽度无关。
    combo.setFixedWidth(112)
    apply_combo_qss(combo, editable=editable)
    combo.set_arrow_color(SiColors.TEXT_SECONDARY)
    return combo


def apply_combo_qss(combo, editable: bool = False) -> None:
    """下拉框与弹出列表按当前调色板着色（主题切换时重设）。

    editable=True 时保留 ::drop-down 区域宽度：可编辑下拉需要点
    下拉区才弹出列表（点正文是输入）；隐藏该区域会导致点不开。
    """
    combo.setStyleSheet(f"""
        QComboBox {{
            background: {SiColors.SURFACE};
            border: 1px solid {SiColors.LINE};
            border-radius: 8px;
            padding: 4px {8 if editable else 28}px 4px 12px;
            color: {SiColors.TEXT_PRIMARY};
            font-size: 9pt;
        }}
        QComboBox:hover {{ border-color: {SiColors.THEME}; }}
        QComboBox::drop-down {{ border: none; width: {24 if editable else 0}px; }}
        QComboBox::down-arrow {{ width: 0px; height: 0px; }}
        QComboBox QAbstractItemView {{
            background: {SiColors.CARD};
            border: 1px solid {SiColors.LINE};
            border-radius: 6px;
            color: {SiColors.TEXT_PRIMARY};
            selection-background-color: {SiColors.BTN_HOVER};
            selection-color: {SiColors.TEXT_PRIMARY};
            outline: none;
        }}
        QComboBox QLineEdit {{
            background: transparent;
            border: none;
            color: {SiColors.TEXT_PRIMARY};
        }}
    """)
