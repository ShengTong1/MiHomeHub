# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""桌面卡片（Widgets Board）的本地持久化。

与 tray.json / workbench.json 同目录，单独文件 board.json。
与托盘快捷面板的设备清单**相互独立**：托盘是"临时呼出、用完即走"，
Board 是"常驻抬眼即用"，两者设备诉求不同（Board 放常开的灯与空调，
托盘放偶尔查看的摄像头），互不牵连。

持久化字段：
    enabled  是否启用桌面卡片（开启即启动时显示，关闭则整块不出现）
    devices  设备 did 列表，顺序即展示顺序
    columns  单排最多放几张设备卡片（1–9）
    opacity  窗口透明度（0.30–1.00，拖动滑块时实时写入）
    geom     窗口位置与宽高，恢复上次摆放
    collapsed 折叠为细横条的开关
    bg       背景色（"#rrggbb"）；None = 跟随主题
    topmost  窗口是否置顶（默认 False：与普通窗口一样会被别的窗口盖住）
    order    设备展示顺序，元素 {"type":"device","id":...}
    locked   是否锁定（锁定后隐藏标题栏、禁止拖动、形态固定）
"""

import re

from mihomehub.core import _json_store

_VERSION = 2
_FILENAME = "board.json"

_OPACITY_MIN, _OPACITY_MAX = 0.30, 1.00
_COLUMN_MIN, _COLUMN_MAX = 1, 9
# 只接受 #rrggbb：写盘的值一律来自取色器或预设色板，格式不对按"跟随主题"处理
_BG_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
_CARD_SIZES = ("compact", "standard", "large")
_RADIUS_MIN, _RADIUS_MAX = 8, 24
def _empty() -> dict:
    return {
        "version": _VERSION,
        # 桌面卡片总开关：开启即"常驻且启动时显示"，关闭则整块卡片不存在。
        # 它同时替代了旧版的两个字段（autostart / visible）：
        # 两者叠在一起时"勾了自动显示却关不掉"这类歧义都从这里来。
        "enabled": False,
        "devices": [],
        "columns": 3,
        # 手动拖动调整的宽度（None = 按列数自动计算）。用户拖动边缘改宽后
        # 列数随宽度自适应，不再依赖固定列数。
        "width": None,
        "opacity": 0.92,
        "geom": None,   # [x, y, w, h]
        "collapsed": False,
        # None = 跟随主题（默认，与 0.3.1 之前的行为一致）
        "bg": None,
        # 默认**不置顶**：常驻置顶会把别的窗口挡住，用户要求可关
        "topmost": False,
        # 设备展示顺序（旧数据没有 order 字段时按 devices 顺序处理）
        "order": [],
        # 锁定：隐藏标题栏 + 禁止拖动 + 形态固定，默认关
        "locked": False,
        # ---- v2：自由度 / 玻璃外观 ----
        # 手动拖动调整的高度（None = 按行数自适应）；宽度仍用 width 字段
        "height": None,
        # 卡片密度：compact 54 / standard 70 / large 92（见 widgets_board._CARD_SIZES）
        "card_size": "standard",
        # 圆角半径（px，8–24）
        "radius": 14,
        # 强调色 None = 跟随米家绿主题；否则 "#rrggbb"
        "accent": None,
        # 背景图绝对路径；None = 纯色/磨砂
        "bg_image": None,
        # 磨砂（Win10/11 亚克力）；系统不支持时自动回退纯色
        "blur": True,
        # 卡片副标题逐项显隐
        "show_room": True,
        "show_metric": True,
        "show_status": True,
        # 家庭 / 房间筛选：None = 全部（回退当前默认家庭），否则为名称
        "home": None,
        "room": None,
        # 贴边吸附（拖动到屏幕边缘时自动吸附）
        "snap": True,
        # 每台设备在卡片卡片里自己的图标大小（px）。缺省 30，范围 20..44。
        "icon_sizes": {},
    }


def _read_raw() -> dict:
    raw = _json_store.read_json(_json_store.data_file(_FILENAME), _empty())
    version = raw.get("version")
    # 只接受到当前版本的旧数据（v1 与 v2 字段兼容，缺的用 _empty 补齐）；
    # 高于当前版本说明是更新版本写的，按空配置处理避免误读
    if not isinstance(version, int) or version > _VERSION:
        return _empty()
    devices = raw.get("devices")
    if not isinstance(devices, list) or not all(isinstance(d, str) for d in devices):
        return _empty()
    _migrate_legacy_flags(raw)
    for k, v in _empty().items():
        raw.setdefault(k, v)
    # 旧版本只做一次写回：之后文件里已经是 _VERSION，读路径不会再落盘
    if version != _VERSION:
        raw["version"] = _VERSION
        _write_raw(raw)
    return raw


def _migrate_legacy_flags(raw: dict) -> None:
    """把旧版的 autostart / visible 折算成 enabled，并清掉旧键。

    旧语义：autostart=每次启动强制显示；visible=上次是否开着。两者任一为真
    都说明用户想要卡片，折算成 enabled=True；都没有则保持关闭（不会因为
    升级就凭空弹出一块面板）。
    """
    if "enabled" in raw:
        raw.pop("autostart", None)
        raw.pop("visible", None)
        return
    raw["enabled"] = bool(raw.get("autostart") or raw.get("visible"))
    raw.pop("autostart", None)
    raw.pop("visible", None)


def _write_raw(raw: dict) -> None:
    _json_store.write_json(_json_store.data_file(_FILENAME), raw)


def _clamp(value: float, lo: float, hi: float, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return min(max(v, lo), hi)


def load_devices() -> list[str]:
    """Board 设备 did 列表，按添加顺序。"""
    return list(_read_raw().get("devices", []))


def save_devices(dids: list[str]) -> None:
    raw = _read_raw()
    seen: set[str] = set()
    uniq: list[str] = []
    for d in dids:
        s = str(d)
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    raw["devices"] = uniq
    _write_raw(raw)


def get_columns() -> int:
    """单排最多放几张卡片，仅认 1–9，其余值回退 3。"""
    try:
        value = int(_read_raw().get("columns", 3))
    except (TypeError, ValueError):
        return 3
    return value if _COLUMN_MIN <= value <= _COLUMN_MAX else 3


def set_columns(value: int) -> None:
    raw = _read_raw()
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = 3
    raw["columns"] = min(max(v, _COLUMN_MIN), _COLUMN_MAX)
    # 一旦显式选列数，就取消手动定宽（两者互斥，列数优先）
    raw["width"] = None
    _write_raw(raw)


_WIDTH_MIN, _WIDTH_MAX = 200, 4000


def get_width() -> int | None:
    """手动拖动的卡片宽度；未设置或越界时返回 None（按列数自适应）。"""
    raw = _read_raw()
    value = raw.get("width")
    if value is None:
        return None
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    if v < _WIDTH_MIN or v > _WIDTH_MAX:
        return None
    return v


def set_width(value: int | None) -> None:
    raw = _read_raw()
    if value is None:
        raw["width"] = None
    else:
        try:
            v = int(value)
        except (TypeError, ValueError):
            raw["width"] = None
        else:
            raw["width"] = min(max(v, _WIDTH_MIN), _WIDTH_MAX)
    _write_raw(raw)


def get_opacity() -> float:
    """窗口透明度，范围 0.30–1.00，越界钳制。"""
    return round(_clamp(_read_raw().get("opacity", 0.92), _OPACITY_MIN, _OPACITY_MAX, 0.92), 2)


def set_opacity(value: float) -> None:
    raw = _read_raw()
    raw["opacity"] = round(_clamp(value, _OPACITY_MIN, _OPACITY_MAX, 0.92), 2)
    _write_raw(raw)


def get_geometry() -> tuple[int, int, int, int] | None:
    """上次摆放的位置与尺寸；无记录或格式不对时返回 None。"""
    geom = _read_raw().get("geom")
    if not isinstance(geom, list) or len(geom) != 4:
        return None
    try:
        x, y, w, h = (int(v) for v in geom)
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def set_geometry(x: int, y: int, w: int, h: int) -> None:
    raw = _read_raw()
    raw["geom"] = [int(x), int(y), int(w), int(h)]
    _write_raw(raw)


def get_collapsed() -> bool:
    """是否处于折叠（细横条）状态。"""
    return bool(_read_raw().get("collapsed", False))


def set_collapsed(value: bool) -> None:
    raw = _read_raw()
    raw["collapsed"] = bool(value)
    _write_raw(raw)


def get_enabled() -> bool:
    """是否启用桌面卡片。

    开启 = 启动时自动显示并常驻（用户点 × 只是本次收起，下次启动仍会打开）；
    关闭 = 卡片完全不出现，主界面与托盘里的卡片入口一并隐藏。
    """
    return bool(_read_raw().get("enabled", False))


def set_enabled(value: bool) -> None:
    raw = _read_raw()
    raw["enabled"] = bool(value)
    _write_raw(raw)


def get_bg() -> str | None:
    """卡片背景色；None 表示跟随主题（默认）。

    只认 `#rrggbb`，非法值（手工改坏、旧版本遗留）一律当作跟随主题，
    不让一个坏字符串把卡片刷成透明或全黑。
    """
    value = _read_raw().get("bg")
    if isinstance(value, str) and _BG_PATTERN.match(value):
        return value.lower()
    return None


def set_bg(value: str | None) -> None:
    raw = _read_raw()
    if value is None:
        raw["bg"] = None
    elif isinstance(value, str) and _BG_PATTERN.match(value):
        raw["bg"] = value.lower()
    else:
        # 非法输入不写盘：宁可不改，也不要把配色改坏
        return
    _write_raw(raw)


def get_topmost() -> bool:
    """卡片是否置顶；默认 False（与普通窗口一致，会被其他窗口盖住）。"""
    return bool(_read_raw().get("topmost", False))


def set_topmost(value: bool) -> None:
    raw = _read_raw()
    raw["topmost"] = bool(value)
    _write_raw(raw)


# ---------- 设备展示顺序 ----------

def load_order() -> list[dict]:
    """设备展示顺序，元素 {"type":"device","id"}。"""
    raw = _read_raw().get("order")
    if isinstance(raw, list):
        result = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            t = str(item.get("type") or "")
            i = str(item.get("id") or "")
            if t == "device" and i:
                result.append({"type": t, "id": i})
        if result:
            return result
    return [{"type": "device", "id": d} for d in load_devices()]


def save_order(order: list[dict]) -> None:
    raw = _read_raw()
    seen: set[tuple[str, str]] = set()
    uniq: list[dict] = []
    for item in order:
        if not isinstance(item, dict):
            continue
        t = str(item.get("type") or "")
        i = str(item.get("id") or "")
        if t != "device" or not i or (t, i) in seen:
            continue
        seen.add((t, i))
        uniq.append({"type": t, "id": i})
    raw["order"] = uniq
    _write_raw(raw)


# ---------- 锁定 ----------

def get_locked() -> bool:
    """卡片是否锁定（隐藏标题栏、禁止拖动、形态固定）；默认 False。"""
    return bool(_read_raw().get("locked", False))


def set_locked(value: bool) -> None:
    raw = _read_raw()
    raw["locked"] = bool(value)
    _write_raw(raw)


# ---------- v2：自由度 / 玻璃外观 ----------

_HEIGHT_MIN, _HEIGHT_MAX = 44, 2000


def get_height() -> int | None:
    """手动拖动调整的高度；未设置或越界返回 None（按行数自适应）。"""
    value = _read_raw().get("height")
    if value is None:
        return None
    try:
        v = int(value)
    except (TypeError, ValueError):
        return None
    if v < _HEIGHT_MIN or v > _HEIGHT_MAX:
        return None
    return v


def set_height(value: int | None) -> None:
    raw = _read_raw()
    if value is None:
        raw["height"] = None
    else:
        try:
            raw["height"] = min(max(int(value), _HEIGHT_MIN), _HEIGHT_MAX)
        except (TypeError, ValueError):
            raw["height"] = None
    _write_raw(raw)


def get_card_size() -> str:
    value = _read_raw().get("card_size")
    return value if value in _CARD_SIZES else "standard"


def set_card_size(value: str) -> None:
    if value not in _CARD_SIZES:
        return
    raw = _read_raw()
    raw["card_size"] = value
    _write_raw(raw)


_ICON_MIN, _ICON_MAX = 20, 44


def get_icon_size(did: str, default: int = 30) -> int:
    """返回某台设备单独的图标像素尺寸；未设置时返回 default。"""
    sizes = _read_raw().get("icon_sizes")
    if not isinstance(sizes, dict):
        return default
    try:
        v = int(sizes.get(str(did), default))
    except (TypeError, ValueError):
        return default
    return min(max(v, _ICON_MIN), _ICON_MAX)


def set_icon_size(did: str, value: int) -> None:
    """保存单台设备的图标尺寸；键是 did，避免同类设备互相覆盖。"""
    raw = _read_raw()
    sizes = raw.get("icon_sizes")
    if not isinstance(sizes, dict):
        sizes = {}
    try:
        sizes[str(did)] = min(max(int(value), _ICON_MIN), _ICON_MAX)
    except (TypeError, ValueError):
        return
    raw["icon_sizes"] = sizes
    _write_raw(raw)


def get_radius() -> int:
    try:
        v = int(_read_raw().get("radius", 14))
    except (TypeError, ValueError):
        return 14
    return min(max(v, _RADIUS_MIN), _RADIUS_MAX)


def set_radius(value: int) -> None:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return
    raw = _read_raw()
    raw["radius"] = min(max(v, _RADIUS_MIN), _RADIUS_MAX)
    _write_raw(raw)


def get_accent() -> str | None:
    """强调色；None=跟随米家绿。只认 #rrggbb。"""
    value = _read_raw().get("accent")
    if isinstance(value, str) and _BG_PATTERN.match(value):
        return value.lower()
    return None


def set_accent(value: str | None) -> None:
    raw = _read_raw()
    if value is None:
        raw["accent"] = None
    elif isinstance(value, str) and _BG_PATTERN.match(value):
        raw["accent"] = value.lower()
    else:
        return
    _write_raw(raw)


def get_bg_image() -> str | None:
    value = _read_raw().get("bg_image")
    return value if isinstance(value, str) and value.strip() else None


def set_bg_image(value: str | None) -> None:
    raw = _read_raw()
    raw["bg_image"] = value if isinstance(value, str) and value.strip() else None
    _write_raw(raw)


def _get_bool(key: str, default: bool) -> bool:
    return bool(_read_raw().get(key, default))


def _set_bool(key: str, value: bool) -> None:
    raw = _read_raw()
    raw[key] = bool(value)
    _write_raw(raw)


def get_blur() -> bool:
    return _get_bool("blur", True)


def set_blur(value: bool) -> None:
    _set_bool("blur", value)


def get_show_room() -> bool:
    return _get_bool("show_room", True)


def set_show_room(value: bool) -> None:
    _set_bool("show_room", value)


def get_show_metric() -> bool:
    return _get_bool("show_metric", True)


def set_show_metric(value: bool) -> None:
    _set_bool("show_metric", value)


def get_show_status() -> bool:
    return _get_bool("show_status", True)


def set_show_status(value: bool) -> None:
    _set_bool("show_status", value)


def get_snap() -> bool:
    return _get_bool("snap", True)


def set_snap(value: bool) -> None:
    _set_bool("snap", value)


def get_filter() -> tuple[str | None, str | None]:
    """(home, room) 筛选；None 表示全部。"""
    raw = _read_raw()
    home = raw.get("home")
    room = raw.get("room")
    home = home.strip() if isinstance(home, str) and home.strip() else None
    room = room.strip() if isinstance(room, str) and room.strip() else None
    return home, room


def set_filter(home: str | None, room: str | None) -> None:
    raw = _read_raw()
    raw["home"] = home.strip() if isinstance(home, str) and home.strip() else None
    raw["room"] = room.strip() if isinstance(room, str) and room.strip() else None
    _write_raw(raw)
