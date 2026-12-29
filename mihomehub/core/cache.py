# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""本地快照仅用于设备元数据，不能恢复实时状态或读数。"""

import json
import time

from mihomehub.core import _json_store
from mihomehub.core.models import DeviceInfo

_CACHE_VERSION = 5
_MAX_AGE = 24 * 3600
_FILENAME = "devices_cache.json"


def load() -> tuple[list[DeviceInfo], dict[str, bool | None], dict[str, str]] | None:
    """兼容旧返回结构，但不将静态快照作为实时状态。"""
    path = _json_store.data_file(_FILENAME)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("version") != _CACHE_VERSION:
        return None
    stamp = raw.get("saved_at")
    if not isinstance(stamp, (int, float)) or not 0 <= time.time() - stamp <= _MAX_AGE:
        return None
    items = raw.get("devices")
    if not isinstance(items, list):
        return None
    try:
        devices = [DeviceInfo(**item) for item in items]
    except TypeError:
        return None
    for device in devices:
        device.online = None
    return devices, {}, {}


def save(
    devices: list[DeviceInfo],
    known_power: dict[str, bool | None],
    metrics: dict[str, str | None] | None = None,
) -> None:
    data = {
        "version": _CACHE_VERSION,
        "saved_at": time.time(),
        "devices": [dict(vars(device), online=None) for device in devices],
    }
    # 写失败不影响主流程，下次刷新会再次尝试
    _json_store.write_json(_json_store.data_file(_FILENAME), data)
