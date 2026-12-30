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
    _json_store.write_json(_json_store.data_file(_FILENAME), raw, strict=True)


def load() -> list[str]:
    """托盘设备 did 列表（与 order 中设备的相对顺序一致）。"""
    raw = _read_raw()
    members = dict.fromkeys(raw["devices"])
    order = raw.get("order")
    if isinstance(order, list):
        ordered = [i["id"] for i in order if isinstance(i, dict) and i.get("type") == "device"
                   and isinstance(i.get("id"), str) and i["id"] in members]
        return list(dict.fromkeys([*ordered, *members]))
    return list(members)


def save(dids: list[str]) -> None:
    """一次原子替换，成员与顺序永远来自同一个快照。"""
    raw = _read_raw()
    raw["devices"] = list(dict.fromkeys(str(d) for d in dids if d))
    raw["order"] = [{"type": "device", "id": d} for d in raw["devices"]]
    _write_raw(raw)


def load_order() -> list[dict]:
    return [{"type": "device", "id": d} for d in load()]


def save_order(order: list[dict]) -> None:
    save([item.get("id") for item in order if item.get("type") == "device"])


def add(did: str) -> None:
    set_device_selected(did, True)


def remove(did: str) -> None:
    set_device_selected(did, False)


def contains(did: str) -> bool:
    return str(did) in load()


def set_device_selected(did: str, selected: bool) -> None:
    did = str(did)
    devices = load()
    if selected and did not in devices:
        save([*devices, did])
    elif not selected and did in devices:
        save([d for d in devices if d != did])


def remove_item(kind: str, item_id: str) -> None:
    if kind == 'device':
        set_device_selected(item_id, False)
