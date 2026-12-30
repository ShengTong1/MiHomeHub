# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""应用设置的本地持久化。

与 tray.json / workbench.json 同目录，单独文件 settings.json，
保存用户在设置界面中调整的偏好。
"""

import copy
import re
import sys
from pathlib import Path

from mihomehub.core import _json_store

_VERSION = 1
_FILENAME = "settings.json"

_DEFAULTS: dict = {
    "version": _VERSION,
    "minimize_to_tray": True,
    "start_minimized": False,
    "voice_fab_enabled": True,
    "theme": "system",  # system / light / dark
    "theme_color": "green",
    "custom_theme_color": "#333333",
    "hide_no_func_devices": False,
    "ui_scale": 1.0,    # 界面缩放个人微调乘数（叠加在系统 DPI 缩放之上），需重启生效
    "device_card_density": "standard",
    "tray_columns": 2,  # 托盘快捷窗口卡片列数：1 或 2
    "tray_position": None,  # screen name and logical offsets within its work area
    "check_update_enabled": True,  # 启动时自动检查 GitHub 新版本
    "tray_intro_seen": False,  # First-use guidance for the click-only tray controls.
    "metrics_selection": {},  # did -> 卡片副标题要显示的属性名列表
}


def _read_raw() -> dict:
    # 深拷贝：metrics_selection 是嵌套 dict，浅拷贝会让所有调用方共享
    # 同一个对象，setdefault/set_metrics_selection 会直接把默认值改脏
    raw = _json_store.read_json(_json_store.data_file(_FILENAME), copy.deepcopy(_DEFAULTS))
    if raw.get("version") != _VERSION:
        return copy.deepcopy(_DEFAULTS)
    raw.pop("default_speaker_did", None)  # 旧版输出音箱，下一次保存时清理
    for k, v in _DEFAULTS.items():
        raw.setdefault(k, copy.deepcopy(v))
    # 手工编辑或旧版迁移后的字符串 "false" 不能按非空字符串判作开启。
    for key in ("minimize_to_tray", "start_minimized", "hide_no_func_devices",
                "check_update_enabled", "tray_intro_seen"):
        value = raw[key]
        if not isinstance(value, bool):
            raw[key] = str(value).strip().lower() in ("true", "1")
    return raw


def _write_raw(raw: dict) -> None:
    _json_store.write_json(_json_store.data_file(_FILENAME), raw)


def save_app_features(*, tray: bool, minimized: bool, hide: bool, updates: bool) -> None:
    """四个本地选项一起落盘，避免父子开关部分写入或失败后误报成功。"""
    raw = _read_raw()
    raw.update(minimize_to_tray=tray, start_minimized=tray and minimized,
               hide_no_func_devices=hide, check_update_enabled=updates)
    _json_store.write_json(_json_store.data_file(_FILENAME), raw, strict=True)


def get_minimize_to_tray() -> bool:
    """关闭窗口时是否最小化到托盘，默认 True。"""
    return bool(_read_raw().get("minimize_to_tray", True))


def set_minimize_to_tray(value: bool) -> None:
    raw = _read_raw()
    raw["minimize_to_tray"] = bool(value)
    _write_raw(raw)


def get_start_minimized() -> bool:
    """启动时是否以托盘方式静默启动，不唤出主界面。默认 False。"""
    return bool(_read_raw().get("start_minimized", False))


def get_tray_intro_seen() -> bool:
    return bool(_read_raw().get('tray_intro_seen', False))


def set_tray_intro_seen(value: bool) -> None:
    raw = _read_raw()
    raw['tray_intro_seen'] = bool(value)
    _write_raw(raw)


def should_start_hidden() -> bool:
    from mihomehub import __version__
    return (get_start_minimized() and get_minimize_to_tray() and get_tray_intro_seen()
            and _read_raw().get('last_started_version') == __version__)


def mark_version_started(version=None) -> None:
    """Remember a displayed startup without changing the user's tray preference."""
    from mihomehub import __version__
    raw = _read_raw()
    raw['last_started_version'] = version or __version__
    _write_raw(raw)


def set_start_minimized(value: bool) -> None:
    raw = _read_raw()
    raw["start_minimized"] = bool(value)
    _write_raw(raw)


def get_voice_fab_enabled() -> bool:
    """是否启用本地助手悬浮对话按钮，默认 True。"""
    return bool(_read_raw().get("voice_fab_enabled", True))


def set_voice_fab_enabled(value: bool) -> None:
    raw = _read_raw()
    raw["voice_fab_enabled"] = bool(value)
    _write_raw(raw)


def get_hide_no_func_devices() -> bool:
    """是否隐藏无可控制功能的设备（无 spec / spec 无属性），默认关闭。"""
    return bool(_read_raw().get("hide_no_func_devices", False))


def set_hide_no_func_devices(value: bool) -> None:
    raw = _read_raw()
    raw["hide_no_func_devices"] = bool(value)
    _write_raw(raw)


def get_tray_columns() -> int:
    """托盘快捷窗口卡片列数，仅认 1 / 2，其余值回退双列。"""
    try:
        value = int(_read_raw().get("tray_columns", 2))
    except (TypeError, ValueError):
        return 2
    return value if value in (1, 2) else 2


def set_tray_columns(value: int) -> None:
    raw = _read_raw()
    raw["tray_columns"] = int(value) if int(value) in (1, 2) else 2
    _write_raw(raw)


def get_tray_position() -> dict | None:
    value = _read_raw().get("tray_position")
    if (not isinstance(value, dict) or not isinstance(value.get("screen"), str)
            or type(value.get("x")) is not int or type(value.get("y")) is not int):
        return None
    return {key: value[key] for key in ("screen", "x", "y")}


def set_tray_position(value: dict | None) -> None:
    raw = _read_raw()
    raw["tray_position"] = value
    _write_raw(raw)


def get_check_update_enabled() -> bool:
    """启动时是否自动检查 GitHub 新版本，默认开启。"""
    return bool(_read_raw().get("check_update_enabled", True))


def set_check_update_enabled(value: bool) -> None:
    raw = _read_raw()
    raw["check_update_enabled"] = bool(value)
    _write_raw(raw)


def get_metrics_selection() -> dict[str, list[str]]:
    """did -> 卡片副标题要显示的属性名列表。

    三种状态靠键是否存在来区分：没有这个 did 表示从未设置过（用默认
    温湿度）；值是空列表表示用户明确选择了不外显；值非空则是具体的
    属性。调用方要用 in / is not None 判断，不能靠真假值。
    """
    raw = _read_raw().get("metrics_selection")
    if not isinstance(raw, dict):
        return {}
    result: dict[str, list[str]] = {}
    for did, props in raw.items():
        if isinstance(props, list):
            result[str(did)] = [str(p) for p in props
                                if isinstance(p, str) and p][:2]
    return result


def set_metrics_selection(did: str, props: list[str]) -> None:
    """写入某台设备的副标题属性。

    传空列表表示明确不显，会保留一条空记录；要恢复默认请调用
    clear_metrics_selection 把键删掉，两者语义不同。
    """
    raw = _read_raw()
    current = raw.get("metrics_selection")
    if not isinstance(current, dict):
        current = {}
    current[did] = [str(p) for p in props if isinstance(p, str) and p][:2]
    raw["metrics_selection"] = current
    _write_raw(raw)


def clear_metrics_selection(did: str) -> None:
    """删掉这台设备的记录，回到默认温湿度。"""
    raw = _read_raw()
    current = raw.get("metrics_selection")
    if not isinstance(current, dict):
        return
    if current.pop(did, None) is not None:
        raw["metrics_selection"] = current
        _write_raw(raw)


# 界面缩放档位（设置页下拉选项），范围 50%–200%
UI_SCALES = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)
_UI_SCALE_MIN, _UI_SCALE_MAX = 0.5, 2.0


_UI_SCALE_DEFAULT = 1.0


def get_ui_scale() -> float:
    """界面缩放个人微调乘数（叠加在系统 DPI 缩放之上），默认 100%。

    档位值直接用；手工改配置文件的任意值按范围收窄；非法值回退默认。
    """
    try:
        value = float(_read_raw().get("ui_scale", _UI_SCALE_DEFAULT))
    except (TypeError, ValueError):
        return _UI_SCALE_DEFAULT
    if value in UI_SCALES:
        return value
    return min(max(value, _UI_SCALE_MIN), _UI_SCALE_MAX) if value > 0 else _UI_SCALE_DEFAULT


def set_ui_scale(value: float) -> None:
    raw = _read_raw()
    value = float(value)
    # 超出 50%-200% 范围的值钳制到边界
    raw["ui_scale"] = min(max(value, _UI_SCALE_MIN), _UI_SCALE_MAX)
    _write_raw(raw)


def get_device_card_density() -> str:
    value = str(_read_raw().get("device_card_density", "standard"))
    return value if value in ("compact", "standard", "spacious") else "standard"


def set_device_card_density(value: str) -> None:
    raw = _read_raw()
    raw["device_card_density"] = (
        value if value in ("compact", "standard", "spacious") else "standard")
    _write_raw(raw)


def get_theme_mode() -> str:
    """主题配色设置：system（跟随系统）/ light / dark，默认 system。"""
    value = str(_read_raw().get("theme", "system"))
    return value if value in ("system", "light", "dark") else "system"


def set_theme_mode(value: str) -> None:
    raw = _read_raw()
    raw["theme"] = value if value in ("system", "light", "dark") else "system"
    _write_raw(raw)


def get_theme_color() -> str:
    value = str(_read_raw().get("theme_color", "green"))
    return normalize_theme_color(value) or "green"


def set_theme_color(value: str) -> None:
    raw = _read_raw()
    raw["theme_color"] = normalize_theme_color(value) or "green"
    _write_raw(raw)


def normalize_theme_color(value: str) -> str | None:
    value = str(value).strip().lower()
    if value in ("green", "pink", "yellow", "blue") or re.fullmatch(r"#[0-9a-f]{6}", value):
        return value
    return None


def get_custom_theme_color() -> str:
    value = normalize_theme_color(_read_raw().get("custom_theme_color", "#333333"))
    return value if value and value.startswith("#") else "#333333"


def set_custom_theme_color(value: str) -> None:
    value = normalize_theme_color(value)
    if not value or not value.startswith("#"):
        raise ValueError("请输入 #RRGGBB 格式的色值")
    raw = _read_raw()
    raw["custom_theme_color"] = value
    _write_raw(raw)


# ---------- 开机自启动（Windows 注册表 HKCU Run） ----------

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE_NAME = "MiHomeHub"


def autostart_supported() -> bool:
    """仅构建版（Nuitka standalone exe）支持开机自启动。

    开发模式写入的是 venv 解释器 + run.py：任务管理器显示为无名
    "Python"、venv 一旦清理即失效、安全软件对解释器自启天然不信任
    （火绒报「无效/建议删除」即此情形），因此不提供。
    """
    from mihomehub import is_packaged

    return is_packaged() and sys.platform == "win32"


def _autostart_command() -> str:
    """注册表里写入的启动命令（仅打包形态调用）。

    不能用 sys.executable：Nuitka standalone 会在产物目录附带一个
    python.exe 且 sys.executable 指向它（已实测），写进注册表就是
    开机启动裸解释器——任务管理器显示 "Python"、安全软件报无效。
    sys.argv[0] 才是用户实际启动的 exe 路径（已实测）。
    """
    argv0 = Path(sys.argv[0]).resolve()
    return f'"{argv0}"'


def get_autostart() -> bool:
    """读取注册表实际状态（而非偏好文件），外部改动也能反映。

    目标文件已不存在的残留条目视为未开启（返回 False），开关重新
    打开时会用正确的命令覆写——否则无效条目会永远谎报「已开启」。
    """
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_VALUE_NAME)
    except OSError:
        return False
    target = _command_target(value)
    return (target is not None and target == Path(sys.argv[0]).resolve()
            and target.is_file())


def _command_target(value: str) -> Path | None:
    """从 Run 条目命令里解析目标可执行文件路径。"""
    # Run 值被外部软件/手工改成 REG_DWORD/REG_BINARY 等非字符串时，
    # 直接 .strip() 会抛 AttributeError（get_autostart 调用点不在 try 内，
    # 异常会瘫痪整个设置页），一律按「无效条目」处理返回 None。
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    if value.startswith('"'):
        end = value.find('"', 1)
        if end == -1:
            return None
        inner = value[1:end]
        # 空引号命令解析为 Path(".")，目录 exists() 恒真，需显式拒绝
        return Path(inner) if inner else None
    bare = value.split(" ", 1)[0]
    return Path(bare) if bare else None


def set_autostart(value: bool) -> None:
    """开启自启动仅在构建版受支持；关闭（清理残留）任何形态都允许。"""
    if sys.platform != "win32":
        return
    if value and not autostart_supported():
        # 开发模式拒绝写入（调用方负责置灰开关并提示）
        return
    import winreg

    if value:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _RUN_VALUE_NAME, 0, winreg.REG_SZ,
                              _autostart_command())
        return
    # 关闭前校验现有值归属：源码形态（开发模式）与打包形态共用同名 Run 值，
    # 不得因关闭自启而删掉其他安装已写入的合法自启条目。
    # 仅当现有值指向打包版 exe（本形态）或目标已不存在（残留清理）时才删除；
    # 指向其他可执行文件时保留（可能属另一形态或第三方占用）。
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            existing, _ = winreg.QueryValueEx(key, _RUN_VALUE_NAME)
    except FileNotFoundError:
        return  # 值不存在，无需删除
    existing_target = _command_target(existing)
    if existing_target is None:
        return
    if existing_target.exists() \
            and existing_target.resolve() != Path(sys.argv[0]).resolve():
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _RUN_VALUE_NAME)
    except FileNotFoundError:
        pass
