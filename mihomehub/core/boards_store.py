"""多桌面卡片（内部称“板 / board”）的持久化与作用域视图。

存储布局对齐 DeskBox：
- ``board.json``          —— 全局偏好（沿用 ``board_store`` 的 enabled 总开关）
- ``board-layout.json``   —— ``{"version": 1, "boards": [ {id,name,enabled,room_binding,settings:{...}} ]}``

``settings`` 与旧 ``board.json`` 的字段完全同构（见 ``board_store._empty()``），
所以每块板都能复用既有的读取/校验逻辑。
"""

from __future__ import annotations

import copy
import time
import uuid

from mihomehub.core import board_store, _json_store as json_store

LAYOUT_FILENAME = "board-layout.json"
VERSION = 1

MAX_BOARDS = 8
MAX_DEVICES_PER_BOARD = 40

_cache: dict = {"data": None}

# 全部卡片共用的外观键：任何一张卡片的外观设置页改动，所有卡片同步生效。
# 设备清单 / 顺序 / 列数 / 透明度 / 置顶 / 锁定 / 图标尺寸仍是板级。
_SHARED_APPEARANCE_KEYS = (
    "bg", "bg_image", "blur", "radius", "accent", "card_size",
    "show_room", "show_metric", "show_status", "snap",
)


def _validate_appearance(key: str, value):
    """按板级 setter 的同一套规则清洗外观值；返回 (是否有效, 清洗值)。"""
    if key == "bg":
        if value is None:
            return True, None
        if isinstance(value, str) and board_store._BG_PATTERN.match(value):
            return True, value.lower()
        return False, None
    if key == "bg_image":
        return True, value if value is None else str(value)
    if key in ("blur", "snap", "show_room", "show_metric", "show_status"):
        return True, bool(value)
    if key == "radius":
        try:
            v = int(value)
        except (TypeError, ValueError):
            return False, None
        return True, min(max(v, 8), 24)
    if key == "accent":
        if value is None:
            return True, None
        if isinstance(value, str) and board_store._BG_PATTERN.match(value):
            return True, value.lower()
        return False, None
    if key == "card_size":
        v = str(value)
        return True, v if v in board_store._CARD_SIZES else "standard"
    return False, None


def _normalize_appearance(raw, boards: list[dict]) -> dict:
    """读出/补种全局外观。

    首次从板级升级时，以第一块卡片当前的外观作为全局起点，
    保证升级前后看到的样式不变。
    """
    raw_app = raw.get("appearance") if isinstance(raw, dict) else None
    app: dict = {}
    if isinstance(raw_app, dict):
        for k in _SHARED_APPEARANCE_KEYS:
            if k in raw_app:
                ok, v = _validate_appearance(k, raw_app[k])
                if ok:
                    app[k] = v
    if not app and boards:
        s = boards[0].get("settings") or {}
        for k in _SHARED_APPEARANCE_KEYS:
            if k in s:
                ok, v = _validate_appearance(k, s[k])
                if ok:
                    app[k] = v
    return app


# ---------------------------------------------------------------- 基础读写
def _default_settings() -> dict:
    s = dict(board_store._empty())
    s.pop("version", None)
    # 新卡片默认采用不透明圆角面板。Windows 的毛玻璃扩展按矩形窗口
    # 合成，在透明角部会露出黑色直角；用户可在外观设置中主动开启。
    s["blur"] = False
    return s


def _new_board(name: str, dids: list[str] | None = None,
               binding: dict | None = None, enabled: bool = True) -> dict:
    s = _default_settings()
    dids = [str(d) for d in (dids or [])]
    s["devices"] = dids
    s["order"] = [{"type": "device", "id": d} for d in dids]
    return {
        "id": "b_" + uuid.uuid4().hex[:8],
        "name": str(name or "桌面卡片"),
        "enabled": bool(enabled),
        "created_at": time.time(),
        "room_binding": binding or None,
        "settings": s,
    }


def _migrate_from_v2() -> dict:
    """把旧的单板 board.json 包成一块板（幂等：之后不再走这里）。"""
    try:
        old = board_store._read_raw()  # noqa: SLF001 - 同模块族，复用其校验
    except Exception:
        old = {}
    settings = _default_settings()
    for k in settings:
        if k in old:
            settings[k] = copy.deepcopy(old[k])
    settings.pop("version", None)
    board = {
        "id": "default",
        "name": "我的卡片",
        "enabled": bool(old.get("enabled", False)),
        "created_at": time.time(),
        "room_binding": None,
        "settings": settings,
    }
    data = {"version": VERSION, "boards": [board]}
    data["appearance"] = _normalize_appearance({}, data["boards"])
    return data


def _normalize(raw: dict) -> dict:
    if not isinstance(raw, dict) or not isinstance(raw.get("boards"), list):
        return _migrate_from_v2()
    boards = []
    for i, b in enumerate(raw["boards"]):
        if not isinstance(b, dict):
            continue
        s = _default_settings()
        s.update(copy.deepcopy(b.get("settings") or {}))
        boards.append({
            "id": str(b.get("id") or f"b_{uuid.uuid4().hex[:8]}"),
            "name": str(b.get("name") or f"桌面卡片{i + 1}"),
            "enabled": bool(b.get("enabled", True)),
            "created_at": float(b.get("created_at") or time.time()),
            "room_binding": b.get("room_binding") or None,
            "settings": s,
        })
    if not boards:
        boards = _migrate_from_v2()["boards"]
    return {"version": VERSION, "boards": boards[:MAX_BOARDS],
            "appearance": _normalize_appearance(raw, boards)}


def load() -> dict:
    if _cache["data"] is None:
        raw = json_store.read_json(json_store.data_file(LAYOUT_FILENAME), None)
        data = _normalize(raw) if raw is not None else _migrate_from_v2()
        _cache["data"] = data
        if raw is None or raw.get("version") != VERSION:
            save()
    return _cache["data"]


def save() -> None:
    json_store.write_json(json_store.data_file(LAYOUT_FILENAME), load())


def invalidate() -> None:
    _cache["data"] = None


# ---------------------------------------------------------------- 板级查询
def boards() -> list[dict]:
    return list(load()["boards"])


def get(bid: str) -> dict | None:
    for b in load()["boards"]:
        if b["id"] == bid:
            return b
    return None


def board_ids() -> list[str]:
    return [b["id"] for b in load()["boards"]]


def get_appearance() -> dict:
    """全部卡片共用的外观（缺键由读取方给默认值）。"""
    app = load().get("appearance")
    return dict(app) if isinstance(app, dict) else {}


def set_appearance(key: str, value) -> bool:
    """写一个全局外观键；键名或值非法时忽略。"""
    if key not in _SHARED_APPEARANCE_KEYS:
        return False
    ok, v = _validate_appearance(key, value)
    if not ok:
        return False
    load().setdefault("appearance", {})[key] = v
    save()
    return True


def owner_of(did: str) -> str | None:
    for b in load()["boards"]:
        if str(did) in (b["settings"].get("devices") or []):
            return b["id"]
    return None


def owner_map() -> dict[str, str]:
    out = {}
    for b in load()["boards"]:
        for d in b["settings"].get("devices") or []:
            out.setdefault(str(d), b["id"])
    return out


def default_board() -> dict:
    """第一个板；没有就建一块。"""
    bs = load()["boards"]
    if bs:
        return bs[0]
    return create("桌面卡片1")


# ---------------------------------------------------------------- 板级修改
def create(name: str, dids: list[str] | None = None, binding: dict | None = None,
           enabled: bool = True) -> dict:
    data = load()
    if len(data["boards"]) >= MAX_BOARDS:
        raise ValueError(f"最多只能创建 {MAX_BOARDS} 块桌面卡片")
    cleaned: list[str] = []
    taken = owner_map()
    for d in dids or []:
        d = str(d)
        if d in taken or d in cleaned:
            continue
        cleaned.append(d)
    board = _new_board(name, cleaned, binding, enabled)
    data["boards"].append(board)
    save()
    return board


def delete(bid: str) -> bool:
    data = load()
    before = len(data["boards"])
    data["boards"] = [b for b in data["boards"] if b["id"] != bid]
    if len(data["boards"]) == before:
        return False
    save()
    return True


def rename(bid: str, name: str) -> bool:
    b = get(bid)
    if b is None or not str(name).strip():
        return False
    b["name"] = str(name).strip()[:40]
    save()
    return True


def set_enabled(bid: str, value: bool) -> bool:
    b = get(bid)
    if b is None:
        return False
    b["enabled"] = bool(value)
    save()
    return True


def set_binding(bid: str, binding: dict | None) -> bool:
    b = get(bid)
    if b is None:
        return False
    b["room_binding"] = binding or None
    save()
    return True


# ---------------------------------------------------------------- 设备归属
def add_device(bid: str, did: str) -> str | None:
    """返回 None 表示成功；否则返回已占用该设备的板 id。"""
    did = str(did)
    owner = owner_of(did)
    b = get(bid)
    if b is None:
        return bid
    if owner is not None:
        return owner
    devs = b["settings"].setdefault("devices", [])
    if len(devs) >= MAX_DEVICES_PER_BOARD:
        return bid
    devs.append(did)
    order = b["settings"].setdefault("order", [])
    order.append({"type": "device", "id": did})
    save()
    return None


def remove_device(bid: str, did: str) -> None:
    b = get(bid)
    if b is None:
        return
    did = str(did)
    s = b["settings"]
    s["devices"] = [d for d in s.get("devices") or [] if d != did]
    s["order"] = [o for o in s.get("order") or []
                  if not (o.get("type") == "device" and o.get("id") == did)]
    save()


def set_devices(bid: str, dids: list[str]) -> list[str]:
    """整板设置设备列表；自动跳过被其他板占用的设备，返回跳过的 did。"""
    b = get(bid)
    if b is None:
        return []
    owners = owner_map()
    keep: list[str] = []
    skipped: list[str] = []
    for d in dids:
        d = str(d)
        if d in keep:
            continue
        o = owners.get(d)
        if o is not None and o != bid:
            skipped.append(d)
            continue
        keep.append(d)
    b["settings"]["devices"] = keep
    b["settings"]["order"] = [{"type": "device", "id": d} for d in keep]
    save()
    return skipped


def move_device(did: str, from_bid: str, to_bid: str) -> bool:
    did = str(did)
    if owner_of(did) != from_bid:
        return False
    remove_device(from_bid, did)
    if add_device(to_bid, did) is not None:
        add_device(from_bid, did)  # 回滚
        return False
    return True


# ---------------------------------------------------------------- 房间绑定
def bound_rooms(exclude_bid: str | None = None) -> set[tuple[str, str]]:
    out = set()
    for b in load()["boards"]:
        rb = b.get("room_binding")
        if not rb or b["id"] == exclude_bid:
            continue
        out.add((str(rb.get("home") or ""), str(rb.get("room") or "")))
    return out


def reconcile(devices: list) -> list[dict]:
    """按房间绑定同步各板设备。

    ``devices`` 为当前设备列表（DeviceInfo 或 dict，需有 home/room 名称与 did）。
    返回变更摘要：``[{"board": name, "added": n, "removed": n}]``。
    """
    def info(d):
        if isinstance(d, dict):
            return (str(d.get("did") or d.get("id") or ""),
                    str(d.get("home_name") or d.get("home") or ""),
                    str(d.get("room_name") or d.get("room") or ""))
        return (str(getattr(d, "did", "")),
                str(getattr(d, "home_name", "") or ""),
                str(getattr(d, "room_name", "") or ""))

    by_room: dict[tuple[str, str], list[str]] = {}
    for d in devices:
        did, home, room = info(d)
        if did:
            by_room.setdefault((home, room), []).append(did)

    changed: list[dict] = []
    owners = owner_map()
    for b in load()["boards"]:
        rb = b.get("room_binding")
        if not rb:
            continue
        key = (str(rb.get("home") or ""), str(rb.get("room") or ""))
        desired = [d for d in by_room.get(key, [])]
        cur = list(b["settings"].get("devices") or [])
        excluded = set(rb.get("excluded") or [])
        wanted = [d for d in desired if d not in excluded]
        added = [d for d in wanted if d not in cur and owners.get(d, b["id"]) == b["id"]]
        # 排除=从绑定房间里移除：已在板上的排除设备也要删掉，
        # 不能只拦未来自动加入（否则「排除」名不副实）
        removed = [d for d in cur if d not in desired or d in excluded]
        if not added and not removed:
            continue
        for d in added:
            b["settings"]["devices"].append(d)
            owners[d] = b["id"]
        if removed:
            b["settings"]["devices"] = [d for d in b["settings"]["devices"] if d not in removed]
            # 归属快照同步释放：否则同一次 reconcile 里，设备搬到房间 B
            # 的板会因 owners 仍指向 A 而被 added 判据跳过，要等下一轮
            for d in removed:
                if owners.get(d) == b["id"]:
                    owners.pop(d, None)
        order = [o for o in b["settings"].get("order") or []
                 if o.get("type") != "device" or o.get("id") in b["settings"]["devices"]]
        have = {o.get("id") for o in order if o.get("type") == "device"}
        for d in b["settings"]["devices"]:
            if d not in have:
                order.append({"type": "device", "id": d})
        b["settings"]["order"] = order
        changed.append({"board": b["name"], "board_id": b["id"],
                        "added": len(added), "removed": len(removed)})
    if changed:
        save()
    return changed


def validate() -> list[str]:
    """启动自检：修复跨板重复归属，返回被移出的 did。"""
    seen: dict[str, str] = {}
    fixed: list[str] = []
    data = load()
    for b in data["boards"]:
        keep = []
        for d in b["settings"].get("devices") or []:
            if d in seen:
                fixed.append(d)
                continue
            seen[d] = b["id"]
            keep.append(d)
        b["settings"]["devices"] = keep
        # 保留用户已有排序，只把缺失的 keep 设备补到末尾（原写法
        # 用 [d for d in keep if d in have] 恒真，会把自定义顺序覆盖掉）
        keep_set = set(keep)
        order = [o for o in b["settings"].get("order") or []
                 if o.get("type") != "device" or o.get("id") in keep_set]
        have = {o.get("id") for o in order if o.get("type") == "device"}
        for d in keep:
            if d not in have:
                order.append({"type": "device", "id": d})
        b["settings"]["order"] = order
    if fixed:
        save()
    return fixed


# ---------------------------------------------------------------- 作用域视图
class BoardStoreView:
    """把 board_store 那套 ``get_*/set_*`` 接口绑定到某一块板。"""

    def __init__(self, bid: str):
        self.bid = bid

    # --- 内部 ---
    def _s(self) -> dict:
        b = get(self.bid)
        if b is None:
            raise KeyError(f"board {self.bid} 不存在")
        return b["settings"]

    def _set(self, key, value) -> None:
        self._s()[key] = value
        save()

    # --- 设备 ---
    def load_devices(self) -> list[str]:
        return list(self._s().get("devices", []))

    def save_devices(self, dids: list[str]) -> None:
        self._s()["devices"] = [str(d) for d in dids]
        save()

    def load_order(self) -> list[dict]:
        raw = self._s().get("order")
        out = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and str(item.get("type")) == "device" and item.get("id"):
                    out.append({"type": "device", "id": str(item["id"])})
        if out:
            return out
        return [{"type": "device", "id": d} for d in self.load_devices()]

    def save_order(self, order: list[dict]) -> None:
        self._s()["order"] = [{"type": "device", "id": str(o.get("id"))}
                              for o in order if isinstance(o, dict) and o.get("id")]
        save()

    def get_icon_size(self, did: str, default: int = 30) -> int:
        sizes = self._s().get("icon_sizes") or {}
        try:
            v = int(sizes.get(str(did), default))
        except (TypeError, ValueError):
            return default
        return min(max(v, 20), 44)

    def set_icon_size(self, did: str, value: int) -> None:
        sizes = self._s().setdefault("icon_sizes", {})
        try:
            v = int(value)
        except (TypeError, ValueError):
            return
        sizes[str(did)] = min(max(v, 20), 44)
        save()

    # --- 列 / 尺寸 / 透明度 ---
    def get_columns(self) -> int:
        try:
            v = int(self._s().get("columns", 3))
        except (TypeError, ValueError):
            return 3
        return v if 1 <= v <= 9 else 3

    def set_columns(self, value: int) -> None:
        try:
            v = int(value)
        except (TypeError, ValueError):
            v = 3
        s = self._s()
        s["columns"] = min(max(v, 1), 9)
        s["width"] = None
        save()

    def get_width(self) -> int | None:
        v = self._s().get("width")
        if v is None:
            return None
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        return v if 200 <= v <= 4000 else None

    def set_width(self, value) -> None:
        if value is None:
            self._set("width", None)
            return
        try:
            v = int(value)
        except (TypeError, ValueError):
            self._set("width", None)
            return
        self._set("width", min(max(v, 200), 4000))

    def get_height(self) -> int | None:
        v = self._s().get("height")
        if v is None:
            return None
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        return v if 120 <= v <= 4000 else None

    def set_height(self, value) -> None:
        if value is None:
            self._set("height", None)
            return
        try:
            v = int(value)
        except (TypeError, ValueError):
            self._set("height", None)
            return
        self._set("height", min(max(v, 120), 4000))

    def get_opacity(self) -> float:
        try:
            v = float(self._s().get("opacity", 0.92))
        except (TypeError, ValueError):
            return 0.92
        return round(min(max(v, 0.30), 1.0), 2)

    def set_opacity(self, value) -> None:
        try:
            v = float(value)
        except (TypeError, ValueError):
            v = 0.92
        self._set("opacity", round(min(max(v, 0.30), 1.0), 2))

    # --- 几何 / 折叠 ---
    def get_geometry(self):
        g = self._s().get("geom")
        if not isinstance(g, list) or len(g) != 4:
            return None
        try:
            x, y, w, h = (int(v) for v in g)
        except (TypeError, ValueError):
            return None
        return (x, y, w, h) if w > 0 and h > 0 else None

    def set_geometry(self, x, y, w, h) -> None:
        self._set("geom", [int(x), int(y), int(w), int(h)])

    def get_collapsed(self) -> bool:
        return bool(self._s().get("collapsed", False))

    def set_collapsed(self, value: bool) -> None:
        self._set("collapsed", bool(value))

    # --- 外观（全部卡片共用：读写全局 appearance，不再按板存储） ---
    def _shared(self, key, default):
        return get_appearance().get(key, default)

    def get_bg(self):
        return self._shared("bg", None)

    def set_bg(self, value) -> None:
        set_appearance("bg", None if value is None else str(value))

    def get_bg_image(self):
        return self._shared("bg_image", None)

    def set_bg_image(self, path) -> None:
        set_appearance("bg_image", path)

    def get_blur(self) -> bool:
        return bool(self._shared("blur", True))

    def set_blur(self, value: bool) -> None:
        set_appearance("blur", bool(value))

    def get_radius(self) -> int:
        try:
            return int(self._shared("radius", 14))
        except (TypeError, ValueError):
            return 14

    def set_radius(self, value: int) -> None:
        set_appearance("radius", value)

    def get_accent(self):
        return self._shared("accent", None)

    def set_accent(self, value) -> None:
        set_appearance("accent", None if value is None else str(value))

    def get_card_size(self) -> str:
        v = self._shared("card_size", "standard")
        return v if v in board_store._CARD_SIZES else "standard"

    def set_card_size(self, size: str) -> None:
        set_appearance("card_size", str(size))

    def get_show_room(self) -> bool:
        return bool(self._shared("show_room", True))

    def get_show_metric(self) -> bool:
        return bool(self._shared("show_metric", True))

    def get_show_status(self) -> bool:
        return bool(self._shared("show_status", True))

    def set_show_room(self, value: bool) -> None:
        set_appearance("show_room", bool(value))

    def set_show_metric(self, value: bool) -> None:
        set_appearance("show_metric", bool(value))

    def set_show_status(self, value: bool) -> None:
        set_appearance("show_status", bool(value))

    def get_filter(self):
        s = self._s()
        return s.get("home"), s.get("room")

    def set_filter(self, home, room) -> None:
        s = self._s()
        # 归一化：带首尾空格的房间名匹配不上任何房间，筛选静默变空；
        # 空串与 None（未选）同语义，统一归一为 None
        s["home"] = home.strip() if isinstance(home, str) and home.strip() else None
        s["room"] = room.strip() if isinstance(room, str) and room.strip() else None
        save()

    # --- 其它 ---
    def get_topmost(self) -> bool:
        return bool(self._s().get("topmost", False))

    def set_topmost(self, value: bool) -> None:
        self._set("topmost", bool(value))

    def get_locked(self) -> bool:
        return bool(self._s().get("locked", False))

    def set_locked(self, value: bool) -> None:
        self._set("locked", bool(value))

    def get_snap(self) -> bool:
        return bool(self._shared("snap", True))

    def set_snap(self, value: bool) -> None:
        set_appearance("snap", bool(value))

    def get_enabled(self) -> bool:
        b = get(self.bid)
        return bool(b and b.get("enabled", True))

    def set_enabled(self, value: bool) -> None:
        set_enabled(self.bid, bool(value))
