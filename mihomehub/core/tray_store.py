# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""托盘快捷项的本地持久化。

与 workbench.json 同目录，单独文件 tray.json，默认空列表，由用户
在管理对话框中自主添加。devices 记录设备 did 集合；order 记录设备
展示顺序，快捷窗口按它渲染。
"""

from mihomehub.core import _json_store

_VERSION = 1
_FILENAME = "tray.json"
def _empty() -> dict:
    return {"version": _VERSION, "devices": [], "order": []}


def _read_raw() -> dict:
    raw = _json_store.read_json(_json_store.data_file(_FILENAME), _empty())
    if raw.get("version") != _VERSION:
        return _empty()
    devices = raw.get("devices")
    if not isinstance(devices, list) or not all(isinstance(d, str) for d in devices):
        return _empty()
    return raw


def _write_raw(raw: dict) -> None:
    _json_store.write_json(_json_store.data_file(_FILENAME), raw)


def load() -> list[str]:
    """托盘设备 did 列表（与 order 中设备的相对顺序一致）。"""
    return list(_read_raw().get("devices", []))


def save(dids: list[str]) -> None:
    raw = _read_raw()
    # 去重保序
    seen: set[str] = set()
    uniq: list[str] = []
    for d in dids:
        s = str(d)
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    raw["devices"] = uniq
    _write_raw(raw)


def load_order() -> list[dict]:
    """设备展示顺序，元素为 {"type":"device","id"}。"""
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
    return [{"type": "device", "id": d} for d in load()]


def save_order(order: list[dict]) -> None:
    raw = _read_raw()
    seen: set[tuple[str, str]] = set()
    uniq: list[dict] = []
    for item in order:
        t = str(item.get("type") or "")
        i = str(item.get("id") or "")
        if t != "device" or not i or (t, i) in seen:
            continue
        seen.add((t, i))
        uniq.append({"type": t, "id": i})
    raw["order"] = uniq
    _write_raw(raw)


def add(did: str) -> None:
    dids = load()
    if str(did) not in dids:
        dids.append(str(did))
        save(dids)


def remove(did: str) -> None:
    dids = load()
    s = str(did)
    if s in dids:
        dids.remove(s)
        save(dids)
    raw = _read_raw()
    order = [item for item in raw.get("order", [])
             if not (isinstance(item, dict)
                     and item.get("type") == "device" and item.get("id") == s)]
    if order != raw.get("order"):
        raw["order"] = order
        _write_raw(raw)


def contains(did: str) -> bool:
    return str(did) in load()


def set_device_selected(did: str, selected: bool) -> None:
    """同时提交设备成员集合与展示顺序。"""
    did = str(did)
    raw = _read_raw()
    devices = list(dict.fromkeys(raw.get('devices', [])))
    order = load_order()
    if selected:
        if did not in devices:
            devices.append(did)
        if not any(item['type'] == 'device' and item['id'] == did for item in order):
            order.append({'type': 'device', 'id': did})
    else:
        devices = [item for item in devices if item != did]
        order = [item for item in order if not (item['type'] == 'device' and item['id'] == did)]
    raw['devices'], raw['order'] = devices, order
    _write_raw(raw)


def remove_item(kind: str, item_id: str) -> None:
    if kind == 'device':
        set_device_selected(item_id, False)
