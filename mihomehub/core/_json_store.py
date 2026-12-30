# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""JSON 持久化公共基础：数据目录解析、旧位置迁移、原子写入。

打包形态曾把配置写在 exe 同目录，装进 Program Files 等受保护位置后
写入失败且被静默吞掉，表现为设置每次启动重置；现统一写入
%LOCALAPPDATA%\\MiHomeHub\\，并把旧位置的已有文件一次性迁移过来。
开发形态仍为仓库根目录（文件均已 gitignore）。
"""

import json
import os
import sys
import threading
from pathlib import Path

_APP_DIR_NAME = "MiHomeHub"
_LEGACY_APP_DIR_NAMES = ("MijiaDeck", "MiHome-Windows")
# 旧版写在 exe 同目录的全部数据文件，发现即迁移
_KNOWN_FILES = ("settings.json", "tray.json", "workbench.json", "devices_cache.json", "account_profiles.json",
                "schedules.json", "board.json", "board-layout.json", "device_names.json")
_migrated = False


def data_dir() -> Path:
    from mihomehub import is_packaged

    # 便携/测试用：显式指定数据目录，优先级高于打包判定。
    # 测试与截图脚本必须设它，否则会写进仓库根目录，把假设备混进
    # 用户真实的 board.json / devices_cache.json。
    override = os.environ.get("MIHOMEHUB_DATA_DIR") or os.environ.get("MIJIADECK_DATA_DIR")
    if override:
        return Path(override)
    if is_packaged():
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / _APP_DIR_NAME
    return Path(__file__).resolve().parents[2]


def data_file(filename: str) -> Path:
    """数据文件完整路径，首次访问时尝试从旧的 exe 同目录迁移。"""
    global _migrated
    from mihomehub import is_packaged
    if is_packaged() and not _migrated:
        _migrated = True
        _migrate_legacy_files()
    return data_dir() / filename


def _migrate_legacy_files() -> None:
    target_dir = data_dir()
    legacy_dirs = [Path(os.environ.get("LOCALAPPDATA") or Path.home()) / name
                   for name in _LEGACY_APP_DIR_NAMES]
    legacy_dirs += [
                   Path(sys.argv[0]).resolve().parent, Path(sys.executable).resolve().parent]
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        for legacy_dir in dict.fromkeys(legacy_dirs):
            if legacy_dir == target_dir:
                continue
            for name in _KNOWN_FILES:
                legacy = legacy_dir / name
                target = target_dir / name
                if legacy.is_file() and not target.exists():
                    # Copy only: preserve old data and never overwrite new preferences.
                    target.write_bytes(legacy.read_bytes())
    except OSError:
        pass


def read_json(path: Path, default: dict) -> dict:
    """读取 JSON dict；文件缺失、损坏或类型不对时返回 default。

    用 utf-8-sig 读：记事本/其他工具保存过的文件可能带 BOM，普通 utf-8
    解码会把 BOM 留在首字符，json.loads 直接报错，配置被当成损坏重置。
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default
    if not isinstance(raw, dict):
        return default
    return raw


def write_json(path: Path, data: dict, *, strict: bool = False) -> None:
    """原子写入：先写同目录临时文件再 os.replace，进程被杀不会留半截文件。

    OSError 会导致整份配置静默丢失（表现为设置/重命名重启后回退），
    因此重试一次并至少把失败打到 stderr，不再完全无声。
    """
    payload = json.dumps(data, ensure_ascii=False, indent=1)
    for attempt in (1, 2):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # 临时名带 pid+线程号：固定名在并发写同一文件时会互相覆盖
            tmp = path.with_name(
                f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)
            return
        except OSError as err:
            if attempt == 2:
                if strict:
                    raise
                print(f"[MiHomeHub] 写入 {path} 失败（配置可能未保存）: {err}",
                      file=sys.stderr)
