# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""mijiaAPI 适配层——全项目唯一允许 import mijiaAPI 的模块。

上游库只从 PyPI 安装升级（版本锁 5.x，见 pyproject.toml），接口一旦变化
只需要修改这里；界面层与线程层完全不感知第三方类型的存亡。

依赖的上游半公开方法说明：扫码登录拆成 _get_qr_login_data 与
_complete_qr_login 两步使用，是因为上游的 login() 会把二维码打印到
终端，图形界面拿不到；官方 MCP server 也采用同样的两步组合。

设备规格自上游 5.x 起按 spec_type（云端下发的规格 URN）获取，
取代旧版按 model 在 home.miot-spec.com 抓页解析的方式。
"""

import json
import math
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import mijiaAPI as _mijia_api_pkg
from mijiaAPI import (
    DeviceNotFoundError,
    GetDeviceInfoError,
    get_device_info,
    mijiaAPI,
    mijiaDevice,
)
from mijiaAPI.devices import DevAction, DevProp
from mijiaAPI.miutils import decrypt, generate_enc_params, gen_nonce, get_signed_nonce
import mijiaAPI.apis as _sdk_apis
import mijiaAPI.devices as _sdk_devices

from .http_timeout import TimeoutRequests
# SDK 5.x omits timeouts on cloud calls, token refresh and spec downloads.
# Its local transport references are scoped here; installed SDK files, global
# requests, explicit long-poll waits and certificate verification stay intact.
_sdk_apis.requests = TimeoutRequests()
_sdk_devices.requests = TimeoutRequests()

from . import icon_store, name_store, spec_zh
from .models import ActionInfo, DeviceDetail, DeviceInfo, PropInfo, humanize_device_name, speaker_identity

logger = logging.getLogger(__name__)


def _device_address(did: str) -> tuple[str, int | None]:
    """Split MIoT service cards use parent hardware ID + service instance ID.

    Xiaomi's ha_xiaomi_home miot_cloud.py likewise separates .sN sub-devices;
    spec RPCs address the parent DID and the corresponding SIID.
    """
    match = re.fullmatch(r"(.+)\.s([0-9]+)", did)
    return (match[1], int(match[2])) if match else (did, None)


def _is_enum_property(prop: dict) -> bool:
    """枚举属性没有可读的单位，不能当成数值外显。"""
    return bool(prop.get("value-list") or prop.get("value_list"))


def _channel_spec(info: dict, did: str) -> dict:
    _, siid = _device_address(did)
    if siid is None:
        return info
    # Never mutate the shared spec cache: siblings use the same full spec.
    return {**info, **{
        key: [item for item in info.get(key, [])
              if item.get("method", {}).get("siid") == siid]
        for key in ("properties", "actions")
    }}

# 单次批量属性读取的设备数上限，防止请求体过大被网关拒绝
_BATCH_SIZE = 15
# spec 并发拉取线程数；目标是 miot-spec.org 的独立请求，无会话竞争
_SPEC_WORKERS = 8
# _fetch_spec 的瞬时失败哨兵：与「确认无此规格」的 None 区分开
_SPEC_TRANSIENT = object()


class ServiceError(Exception):
    """携带用户可直接阅读的中文信息，界面层直接展示 message 即可。"""


def _wrap_error(exc: Exception, context: str) -> ServiceError:
    # 上游异常的 args 结构各不相同，原样拼接足够定位问题又不至于暴露噪音；
    # 调用方统一用 raise ... from exc 保持原始堆栈链
    detail = "; ".join(str(a) for a in exc.args)
    return ServiceError(f"{context}: {detail}")


def _blocked_action(name):
    return re.sub(r"(?:-[0-9]+)+$", "", name.replace("_", "-")) in {
        "execute-text-directive", "play-text", "play-music", "play-radio"}


class MijiaService:
    def set_control_access(self, message: str = '') -> None:
        self._control_block_reason = message

    def _require_control_access(self) -> None:
        if reason := getattr(self, '_control_block_reason', ''):
            raise ServiceError(reason)

    def _cache_guard(self):
        """惰性创建缓存锁：测试会用 object.__new__ 绕过 __init__。"""
        lock = getattr(self, "_cache_lock", None)
        if lock is None:
            lock = self._cache_lock = threading.RLock()
        return lock

    def __init__(self):
        # 认证文件沿用上游默认位置 ~/.config/mijia-api/auth.json，
        # 这样 CLI 里扫过的码在 GUI 直接生效，反之亦然
        self._api = self._init_api()
        self._device_cache: dict[str, mijiaDevice] = {}
        # did -> (model, spec_type, name) 索引，批量读状态与共享设备组装时
        # 避免反复拉设备列表；自有与共享设备都在其中
        self._device_index: dict[str, tuple[str, str, str]] = {}
        self._panel_parents = None
        # spec_type -> spec 内存缓存，轮询命中后不再读文件/打网络
        self._spec_cache: dict[str, dict | None] = {}
        # 规格拉取瞬时失败的退避表：60 秒内不重复打同一规格，但也不会
        # 像旧实现那样把 None 永久写进 _spec_cache 让设备永远失去能力
        self._spec_retry_at: dict[str, float] = {}
        # spec 产品名缓存就绪后的产品页中文名缓存：
        # model -> 中文名或 None（已确认无中文名，不再重查）
        # model -> 产品页中文名或 None（会话内负缓存）；启动即从磁盘加载成功结果
        self._product_page_names: dict[str, str | None] = dict(name_store.load())
        # model -> 图标 URL 或 None（拉取失败，会话内不再重试）；
        # 启动即从磁盘加载，此后只增不删（见 icon_store）
        self._icon_cache: dict[str, str | None] = icon_store.load_urls()
        # 缓存字典会被 UI 主线程与 jobs 工作线程同时访问：加锁避免
        # “读 dict 时另一线程重建/写入”导致的 RuntimeError 或脏读
        self._cache_lock = threading.RLock()

    def _init_api(self) -> mijiaAPI:
        """构造上游客户端；认证文件损坏时隔离坏文件并降级为未登录。

        上游构造函数同步读取并解析 auth.json 且写入非原子，进程被杀
        可能留下半截文件；不在这里接住，异常会穿透到 QApplication
        之前，用户只会看到进程无声退出。
        """
        try:
            return mijiaAPI()
        except (json.JSONDecodeError, KeyError, TypeError, OSError) as exc:
            auth_path = Path.home() / ".config" / "mijia-api" / "auth.json"
            try:
                auth_path.replace(auth_path.with_name("auth.json.corrupt"))
            except OSError:
                pass
            logger.warning("认证文件损坏已隔离为 auth.json.corrupt，请重新扫码登录: %s", exc)
            # 文件已移除，上游按「无认证文件」处理，available 恒为 False
            return mijiaAPI()

    @staticmethod
    def api_version() -> str:
        """上游 mijiaAPI 的实际安装版本（关于页展示）。

        运行时从包元信息读取而非从依赖清单抄写，包升级/降级后
        界面展示自动跟随；取不到时返回空串由调用方决定是否展示。
        """
        return getattr(_mijia_api_pkg, "__version__", "")

    # ---------- 登录 ----------

    def account_id(self) -> str:
        return str(self._api.auth_data.get('userId') or '')

    def logout(self) -> None:
        """Remove local login only, after pending network work has completed."""
        from . import account_store
        account_id = self.account_id()
        account_store.activate(account_id)
        account_store.deactivate()
        try:
            self._api.auth_data_path.unlink(missing_ok=True)
        except OSError:
            account_store.activate(account_id)
            raise ServiceError('退出账号失败，请检查登录文件的访问权限')
        session = getattr(self._api, 'session', None)
        if session is not None:
            session.close()
        path = self._api.auth_data_path
        self._api.auth_data.clear()
        self._api = mijiaAPI(auth_data_path=str(path))
        self._device_cache.clear()
        self._device_index.clear()
        self._camera_observations = {}
        self._panel_parents = None
    def login_status(self) -> bool:
        try:
            return self._api.available
        except Exception:
            return False

    def qr_login_begin(self) -> dict | None:
        """获取扫码登录数据。

        返回 None 表示本地凭据已自动刷新、无需扫码；
        否则返回含 loginUrl 的 dict，交由界面渲染二维码。
        """
        try:
            data = self._api._get_qr_login_data()
        except Exception as exc:
            # 不只捕 LoginError：断网时 requests 连接异常也要转成
            # 界面可直接展示的中文信息
            raise _wrap_error(exc, "获取登录二维码失败") from exc
        if data.get("refreshed"):
            return None
        return data

    def qr_login_wait(self, login_data: dict) -> None:
        """长轮询等待用户扫码，阻塞可达两分钟，必须放在后台线程调用。"""
        try:
            self._api._complete_qr_login(login_data)
        except Exception as exc:
            raise _wrap_error(exc, "扫码登录未完成") from exc

    # ---------- 设备列表 ----------

    def list_devices(self, progress=None) -> list[DeviceInfo]:
        """拉取全部家庭和共享设备并补齐房间归属。

        设备信息本身不含房间字段，参照 CLI 的实现思路：
        遍历每个家庭的 roomlist[].dids[] 反查出 did -> (家庭, 房间)。
        """
        try:
            if progress:
                progress(8, '正在获取家庭信息…')
            homes = self._api.get_homes_list()
            if progress:
                progress(25, '正在读取设备列表…')
            devices = self._api.get_devices_list()
            if progress:
                progress(45, '正在读取共享设备…')
            devices = devices + self._api.get_shared_devices_list()
        except Exception as exc:
            raise _wrap_error(exc, "获取设备列表失败") from exc

        if progress:
            progress(55, '正在整理房间和设备…')
        location: dict[str, tuple[str, str]] = {}
        for home in homes:
            for room in home.get("roomlist", []):
                for did in room.get("dids", []) or []:
                    location[str(did)] = (home["name"], room["name"])

        devices = merge_device_entries(devices)
        # 刷新后移除已消失的父通道及旧规格对象，避免固件换版仍按旧地址读属性。
        active = {str(d["did"]): (d.get("model", ""), d.get("spec_type") or "",
                                 d.get("name", "")) for d in devices}
        with self._cache_guard():
            for did in list(getattr(self, "_device_cache", {})):
                parent = _device_address(did)[0]
                if (active.get(did) != self._device_index.get(did)
                        or active.get(parent) != self._device_index.get(parent)):
                    self._device_cache.pop(did, None)
            self._device_index = active
        result = []
        for d in devices:
            did = str(d["did"])
            home_name, room_name = location.get(did, ("未知", "未知"))
            result.append(DeviceInfo(
                did=did,
                name=d.get("name", did),
                model=d.get("model", ""),
                home_name=home_name,
                room_name=room_name,
                online=parse_flag(d.get("isOnline")),
                # 云端对无公开规格的设备（手表、第三方牙刷等）不下发该字段
                spec_type=d.get("spec_type") or "",
                firmware=(d.get('extra') or {}).get('fw_version', '') if isinstance(d.get('extra'), dict) else '',
            ))
        from .device_controls import is_light, light_controls, prepare_device_cards, is_status_candidate
        candidates = [device for device in result if is_light(device) or is_status_candidate(device)]
        if progress:
            progress(65, '正在识别灯光控制能力…')
        specs = self._specs_for([device.did for device in candidates]) if candidates else {}
        for device in candidates:
            props = [PropInfo(name=p['name'],
                     desc=spec_zh.prop_desc_zh(p['name'], p.get('description', '')),
                     type=p.get('type', ''), readable='r' in p.get('rw', ''),
                     writable='w' in p.get('rw', ''), range=p.get('range'))
                     for p in (specs.get(device.did) or {}).get('properties', [])]
            if is_light(device):
                device.light_features = list(light_controls(props))
            if specs.get(device.did) is not None:
                device.metric_features = [p.name for p in props if p.readable and
                    p.name in ('temperature', 'relative-humidity', 'humidity')]
        prepare_device_cards(result)
        self._panel_parents = {device.did for device in result if device.switch_channels}
        if progress:
            progress(75, '设备列表已就绪…')
        return sorted(result, key=lambda x: (x.home_name, x.room_name, x.name))

    def refresh_online_flags(self) -> dict[str, bool | None]:
        """属性接口 datasource=1 可返回缓存，不能用其成功响应推翻列表离线。"""
        try:
            devices = self._api.get_devices_list() + self._api.get_shared_devices_list()
        except Exception as exc:
            raise _wrap_error(exc, "获取设备在线状态失败") from exc
        return {str(d["did"]): parse_flag(d.get("isOnline"))
                for d in merge_device_entries(devices)}

    # ---------- 设备控制 ----------

    def gateway_candidates(self) -> list[dict]:
        """返回可作本地 MQTT 网关的云端设备条目（仅本地直连用，勿外传）。

        米家云端 /home/home_device_list 的 device_info 条目在网关/子设备上
        带 localip（局域网地址）与 token（设备本地密钥）。这里只抽取本地
        直连所需的最小字段，供 core.transports.ServiceGatewayLocator 消费；
        拿不到或异常时返回空列表，交由上层回退云轮询，绝不阻断主流程。

        注意：token 属敏感本地凭据，本方法结果不得写日志或持久化。
        """
        try:
            devices = self._api.get_devices_list() + self._api.get_shared_devices_list()
        except Exception as exc:  # noqa: BLE001 - 探路失败只是回退
            logger.debug("读取网关候选失败: %s", exc)
            return []
        out: list[dict] = []
        for d in devices or []:
            if speaker_identity(d.get("model"), d.get("spec_type")):
                continue
            localip = str(d.get("localip") or "").strip()
            token = str(d.get("token") or "").strip()
            if not localip:
                continue
            out.append({
                "did": str(d.get("did") or ""),
                "localip": localip,
                "token": token,
                "model": str(d.get("model") or ""),
                # 子设备可能通过 parent_id 指向网关；真机段用它把 topic 归到网关
                "gateway_did": str(d.get("parent_id") or d.get("did") or ""),
            })
        return out

    def prepare_camera_source(self, device: DeviceInfo):
        self._require_control_access()
        from .camera_access import build_camera_source
        from .camera_preview import CameraPreviewError
        if not device.online:
            raise CameraPreviewError("摄像头当前离线，请先确认电源和网络。")
        observations = getattr(self, '_camera_observations', None)
        if observations is None:
            self._camera_observations = observations = {}
        if len(observations) >= 64:
            observations.pop(next(iter(observations)))
        observations.setdefault(device.did, {})
        for field in ('vendor_id', 'protocol', 'authorization_fields_present', 'cloud_code', 'http_status',
                      'video_codec', 'gop_bootstrap', 'player_error', 'width', 'height'):
            observations[device.did].pop(field, None)
        record = observations[device.did].update
        return build_camera_source(device.did, device.model,
            lambda uri, data: self._camera_cloud_request(uri, data, diagnostic=record), diagnostic=record)

    def record_device_observation(self, did, observation):
        from .diagnostics import safe_observation
        if not hasattr(self, '_camera_observations'):
            self._camera_observations = {}
        if did not in self._camera_observations and len(self._camera_observations) >= 64:
            self._camera_observations.pop(next(iter(self._camera_observations)))
        self._camera_observations.setdefault(did, {}).update(safe_observation(observation))

    def device_diagnostic_report(self, device, observation=None):
        """User-triggered metadata sample. Public specs only; no read/write/action RPC."""
        from .diagnostics import build_report, fetch_public_spec, region_from_url
        spec_type = getattr(device, 'spec_type', '')
        raw, status = None, 'offline_or_not_authorized'
        if device.online and not getattr(self, '_control_block_reason', ''):
            raw, status = fetch_public_spec(spec_type)
        cached = getattr(self, '_spec_cache', {}).get(spec_type)
        observed = dict(getattr(self, '_camera_observations', {}).get(device.did, {}))
        observed.update(observation or {})
        return build_report(device, spec=raw, cached_spec=cached, spec_status=status,
            region=region_from_url(getattr(self._api, 'api_base_url', '')), observation=observed)

    def _camera_cloud_request(self, uri: str, data: dict, diagnostic=lambda **_: None) -> dict:
        """Bounded read-only RPC. Never log the fresh video keys or signed URL."""
        self._require_control_access()
        from .camera_preview import CameraPreviewError
        try:
            security = self._api.auth_data["ssecurity"]
            nonce = gen_nonce()
            params = generate_enc_params(uri, "POST", get_signed_nonce(security, nonce), nonce,
                                         {"data": json.dumps(data, separators=(",", ":"))}, security)
            ret = self._api.session.post(self._api.api_base_url + uri, data=params, timeout=(3, 8))
            diagnostic(http_status=ret.status_code)
            ret.raise_for_status()
            try:
                payload = json.loads(ret.text)
            except json.JSONDecodeError:
                payload = json.loads(decrypt(security, nonce, ret.text))
            if payload.get("code", 0) != 0 or not isinstance(payload.get("result"), dict):
                diagnostic(cloud_code=payload.get('code'))
                raise CameraPreviewError("米家暂未授权摄像头视频连接，请确认账号权限和摄像头状态后重试。", code='CLOUD_REJECTED')
            diagnostic(cloud_code=payload.get('code', 0))
            return payload["result"]
        except CameraPreviewError:
            raise
        except Exception:
            raise CameraPreviewError("摄像头视频授权请求失败，请检查网络后重试。", code='REQUEST_FAILED') from None

    def device_detail(self, did: str) -> DeviceDetail:
        dev = self._get_device(did)
        # prop_list 对属性名里的 '-' 额外注册了一份 '_' 别名键，
        # 两者指向同一对象，按对象身份去重避免面板出现重复控件
        seen: set[int] = set()
        props: list[PropInfo] = []
        for prop in dev.prop_list.values():
            if id(prop) in seen:
                continue
            seen.add(id(prop))
            props.append(PropInfo(
                name=prop.name,
                desc=spec_zh.prop_desc_zh(prop.name, prop.desc or prop.name),
                type=prop.type,
                readable="r" in prop.rw,
                writable="w" in prop.rw,
                range=tuple(prop.range) if prop.range else None,
                value_list=prop.value_list,
            ))
        actions = [
            ActionInfo(name=a.name,
                       desc=spec_zh.prop_desc_zh(a.name, a.desc or a.name))
            for a in dev.action_list.values() if not _blocked_action(a.name)
        ]
        return DeviceDetail(did=did, name=dev.name, model=dev.model,
                            props=props, actions=actions)

    def read_prop(self, did: str, name: str):
        self._require_control_access()
        dev = self._get_device(did)
        try:
            return dev.get(name)
        except Exception as exc:
            raise _wrap_error(exc, f"读取属性 {name} 失败") from exc

    def read_props(self, did: str, names: list[str]) -> dict[str, Any | None]:
        """批量读取同一台设备的多个属性，一次请求替代逐个轮询。

        逐个读取时上游每个属性固定 sleep 0.5 秒，详情面板十几项
        属性要等近十秒；合并为批量请求后整面板一次往返即可完成。
        """
        self._require_control_access()
        dev = self._get_device(did)
        queries: list[dict] = []
        key_to_name: dict[tuple, str] = {}
        for name in names:
            prop = dev.prop_list.get(name)
            if prop is None or "r" not in prop.rw:
                continue
            method = prop.method.copy()
            method["did"] = dev.did
            queries.append(method)
            key_to_name[(method["siid"], method["piid"])] = name

        result: dict[str, Any | None] = {name: None for name in key_to_name.values()}
        for start in range(0, len(queries), _BATCH_SIZE):
            batch = queries[start:start + _BATCH_SIZE]
            try:
                rets = self._api.get_devices_prop(batch)
            except Exception as exc:
                raise _wrap_error(exc, "批量读取属性失败") from exc
            for item in rets if isinstance(rets, list) else ():
                if not isinstance(item, dict):
                    continue
                key = (item.get("siid"), item.get("piid"))
                name = key_to_name.get(key)
                if name is None:
                    continue
                if str(item.get("did")) != str(dev.did) or item.get("code") != 0:
                    continue
                value = item.get("value")
                prop = dev.prop_list[name]
                if prop.type == "bool":
                    value = parse_flag(value)
                elif name in ENVIRONMENT and "w" not in prop.rw:
                    if not fresh_sample(item.get("updateTime")):
                        value = None
                    else:
                        spec = self._specs_for([did]).get(did) or {}
                        meta = next((p for p in spec.get("properties", [])
                                     if p.get("method") == prop.method), {})
                        value = metric_number(name, value, meta)
                elif prop.type in ("float", "uint", "int"):
                    if metric_number("", value, {"range": prop.range}) is None:
                        value = None
                    elif isinstance(value, str):
                        value = float(value)
                result[name] = value
        return result

    def write_prop(self, did: str, name: str, value) -> None:
        self._require_control_access()
        dev = self._get_device(did)
        if self._is_split_parent(did):
            raise ServiceError('面板本体仅展示信息，请操作对应灯路')
        try:
            dev.set(name, value)
        except Exception as exc:
            raise _wrap_error(exc, f"设置属性 {name} 失败") from exc

    def run_action(self, did: str, name: str, *, _in=None) -> None:
        self._require_control_access()
        # 仅开放小爱文字指令，普通面板仍禁止音箱读写和播放动作。
        if name == "execute-text-directive" and _in is not None:
            model = self._device_index.get(did, ("",))[0] or ""
            if ("wifispeaker" not in model.lower() or not isinstance(_in, list)
                    or len(_in) != 2 or not isinstance(_in[0], str)
                    or not _in[0].strip() or _in[1] != 0):
                raise ServiceError("无效的小爱音箱或指令")
            dev = self._get_device(did, directive=True)
            try:
                dev.run_action(name, _in=_in)
            except Exception as exc:
                raise _wrap_error(exc, "发送小爱指令失败") from exc
            return
        if _in is not None or _blocked_action(name):
            raise ServiceError("不支持音箱或文本播放动作")
        dev = self._get_device(did)
        if self._is_split_parent(did):
            raise ServiceError('面板本体仅展示信息，请操作对应灯路')
        try:
            dev.run_action(name)
        except Exception as exc:
            raise _wrap_error(exc, f"执行动作 {name} 失败") from exc

    def _speaker_target(self, did):
        return any(speaker_identity(*self._device_index.get(key, ("", ""))[:2])
                   for key in (did, _device_address(did)[0]))

    def _get_device(self, did: str, *, directive=False) -> mijiaDevice:
        if did not in self._device_index and _device_address(did)[0] not in self._device_index:
            self._refresh_device_index()
        if self._speaker_target(did) and not directive:
            raise ServiceError("音箱仅支持通过语音控制发送文字指令")
        if did not in self._device_index and _device_address(did)[0] not in self._device_index:
            raise ServiceError("设备不在当前账号列表中")
        # 按 did 缓存实例，面板切换时才不会反复打接口
        if did not in self._device_cache:
            entry = self._device_index.get(did)
            if entry is not None and not entry[1]:
                # 云端未下发 spec_type（手表、第三方牙刷等无公开规格的
                # 设备），上游 5.x 会拿空值拉规格抛 ValueError；这里提前
                # 拦截给出用户可读提示，仅对确实存在于列表的无规格设备生效
                raise ServiceError(
                    "该设备无公开的功能规格（常见于仅蓝牙连接的产品），"
                    "无法提供控制面板")
            try:
                if _device_address(did)[1] is not None:
                    self._device_cache[did] = self._build_shared_device(did)
                else:
                    self._device_cache[did] = mijiaDevice(self._api, did=did)
            except (DeviceNotFoundError, OSError):
                # 上游构造只查自有设备列表（不含共享设备），共享设备
                # 必然在此失败；另外 Windows 上 mijiaDevice 构造内部用
                # urn:... 冒号名写缓存会抛 OSError(Errno 22)。两种情形都
                # 回退到手工组装，后续 get/set/run_action 代码路径完全一致。
                self._device_cache[did] = self._build_shared_device(did)
            except GetDeviceInfoError as exc:
                # 无公开功能规格的设备（常见于仅蓝牙连接的产品）：
                # 没有属性/动作可控制，给出用户可读的明确提示
                raise ServiceError(
                    "该设备无公开的功能规格（常见于仅蓝牙连接的产品），"
                    "无法提供控制面板") from exc
            except Exception as exc:
                raise _wrap_error(exc, "加载设备信息失败") from exc
            self._patch_device_zh(self._device_cache[did])
        return self._device_cache[did]

    @staticmethod
    def _patch_device_zh(dev: mijiaDevice) -> None:
        """给 mijiaDevice 的属性/动作描述补齐中文兜底。

        上游构造从磁盘缓存读原始 spec，部分品类（音箱、温湿度计等）
        缺中文 comment 会退化为纯英文；缓存文件不归适配层管、无法在
        源头补，只能在对象组装后按名补一条，与 _fetch_spec 的内存
        dict 路径保持同源逻辑（见 spec_zh）。
        """
        seen: set[int] = set()
        for prop in dev.prop_list.values():
            if id(prop) in seen:
                continue  # 连字符与下划线两个键指向同一对象，去重防双写
            seen.add(id(prop))
            prop.desc = spec_zh.prop_desc_zh(prop.name, prop.desc)
        for act in dev.action_list.values():
            act.desc = spec_zh.action_desc_zh(act.name, act.desc)

    def _build_shared_device(self, did: str) -> mijiaDevice:
        """组装共享设备或拆分通道，保留展示身份，按真实硬件地址通信。"""
        if (_device_address(did)[0] not in self._device_index
                and did not in self._device_index):
            self._refresh_device_index()
        model, spec_type, name = self._device_index.get(did, ("", "", ""))
        if not model:
            raise ServiceError(f"未找到设备 {did}")
        if not spec_type:
            raise ServiceError(
                "该设备无公开的功能规格（常见于仅蓝牙连接的产品），"
                "无法提供控制面板")
        # 复用 _fetch_spec：它用「冒号转下划线」的安全缓存名读取/拉取规格，
        # 规避上游 get_device_info 在 Windows 上把 urn:miot-spec-v2:... 当作
        # 缓存文件名写入时抛 OSError(Errno 22) 的缺陷。否则每台设备的
        # mijiaDevice 都组装失败，主界面点任何设备都打不开控制页。
        dev_info = self._fetch_spec(spec_type, self._api.auth_data_path.parent)
        if dev_info is _SPEC_TRANSIENT:
            raise ServiceError("设备规格下载暂时失败，请稍后重试")
        if not dev_info:
            raise ServiceError(
                "该设备无公开的功能规格（常见于仅蓝牙连接的产品），"
                "无法提供控制面板")

        dev_info = _channel_spec(dev_info, did)
        dev = mijiaDevice.__new__(mijiaDevice)
        dev.api = self._api
        dev.did = _device_address(did)[0]
        dev.model = model
        dev.name = name or dev_info.get("name", did)
        dev.sleep_time = 0.5
        # prop_list/action_list 必须最后赋值：上游 __setattr__ 在
        # prop_list 存在后会拦截同名属性写入并转发为设备控制
        prop_list: dict[str, DevProp] = {}
        for prop in dev_info.get("properties", []):
            prop_obj = DevProp(prop)
            prop_list[prop["name"]] = prop_obj
            if "-" in prop["name"]:
                prop_list[prop["name"].replace("-", "_")] = prop_obj
        dev.prop_list = prop_list
        dev.action_list = {
            act["name"]: DevAction(act) for act in dev_info.get("actions", [])
        }
        return dev

    # ---------- 开关状态（卡片快速控制用） ----------

    def power_state(self, did: str) -> bool | None:
        """读取单台设备开关状态；无可写开关属性的设备返回 None。

        走 power_states 的 spec 批量路径：model/spec 全部命中缓存时
        只剩一次属性请求，避免为单个开关构造 mijiaDevice（两次请求）。
        """
        return self.power_states([did]).get(did)

    def toggle_power(self, did: str) -> bool:
        """读取当前开关并取反写入，返回新状态。

        读与写必须串在同一任务里完成（调用方经单线程队列提交），
        否则两次轮询之间会出现读后写的竞态。
        """
        current = self.power_state(did)
        if current is None:
            raise ServiceError("设备不支持开关控制或已离线")
        new_state = not current
        self.set_power_state(did, new_state)
        return new_state

    def set_power_state(self, did: str, state: bool) -> None:
        """写入开关状态：spec method 直接构造批量写请求。

        不经 mijiaDevice.set——那条路要构造设备对象并逐属性写入，
        首次点击要等两三次网络往返；直写批量接口一次请求完成。
        """
        self._require_control_access()
        if (_device_address(did)[0] not in self._device_index
                and did not in self._device_index):
            self._refresh_device_index()
        if not self._supports_card_power(did):
            raise ServiceError('该设备仅展示信息，不提供快捷电源控制')
        info = self._specs_for([did]).get(did)
        method = self._find_on_method(info) if info else None
        if method is None:
            raise ServiceError("设备不支持开关控制")
        try:
            rets = self._api.set_devices_prop(
                [{"did": _device_address(did)[0], **method, "value": state}]
            )
        except Exception as exc:
            raise _wrap_error(exc, "设置开关状态失败") from exc
        # 写接口的 code 语义与读不同：上游把 code∈(0,1) 的响应统一
        # 改写为「成功」（apis.py set_devices_prop 出口），其余一律失败
        items = rets if isinstance(rets, list) else [rets]
        if not items or any(not isinstance(item, dict) for item in items):
            raise ServiceError("未收到有效的开关写入响应")
        for item in items:
            code = item.get("code")
            if code in (0, 1):
                continue
            raise ServiceError(
                f"设置失败（{item.get('message', '未知错误')}，错误码 {code}）"
            )

    def power_states(self, dids: list[str]) -> dict[str, bool | None]:
        """批量读取多台设备的开关状态。

        三段式压缩网络开销：did->model 映射增量补齐（一次设备列表）、
        spec 线程池并发拉取（本地文件缓存后零开销）、属性按批合并
        读取。全部命中缓存时整批设备只剩一两次属性请求。
        """
        self._require_control_access()
        if any(_device_address(did)[0] not in self._device_index
               and did not in self._device_index for did in dids):
            self._refresh_device_index()
        spec_map = self._specs_for([did for did in dids if self._supports_card_power(did)])

        queries: list[dict] = []
        result: dict[str, bool | None] = dict.fromkeys(dids)
        targets: dict[tuple, list[str]] = {}
        for did in dids:
            info = spec_map.get(did)
            method = self._find_on_method(info) if info and not self._is_split_parent(did) else None
            if method is None:
                # spec 缺失或无开关属性，直接记为无能力
                result[did] = None
            else:
                hardware = _device_address(did)[0]
                key = (hardware, method["siid"], method["piid"])
                if key not in targets:
                    queries.append({"did": hardware, **method})
                targets.setdefault(key, []).append(did)

        for start in range(0, len(queries), _BATCH_SIZE):
            batch = queries[start:start + _BATCH_SIZE]
            try:
                rets = self._api.get_devices_prop(batch)
            except Exception as exc:
                raise _wrap_error(exc, "批量读取设备状态失败") from exc
            for item in rets if isinstance(rets, list) else ():
                if not isinstance(item, dict):
                    continue
                key = (str(item.get("did")), item.get("siid"), item.get("piid"))
                # code 非 0 多为设备离线，视为状态未知而非无能力；
                # 这里同样记 None：按钮隐藏，下轮轮询会再尝试
                for did in targets.get(key, []):
                    result[did] = (parse_flag(item["value"])
                                   if item.get("code") == 0 and "value" in item else None)
        return result

    def _fetch_spec(self, spec_type: str, cache_dir) -> dict | None:
        if not spec_type:
            return None
        retry_map = getattr(self, "_spec_retry_at", None)
        if retry_map is None:
            retry_map = self._spec_retry_at = {}
        retry_at = retry_map.get(spec_type)
        if retry_at is not None and time.monotonic() < retry_at:
            return _SPEC_TRANSIENT
        # Windows 文件名不允许出现冒号，而上游 get_device_info 会用
        # f"{device_model}.json" 写缓存；这里的 device_model 实际是
        # urn:miot-spec-v2:... 形式的 spec_type，直接把它交给上游会在
        # 写缓存时抛 OSError(Errno 22: Invalid argument)，导致整个规格
        # 取不到、卡片副标题读数/外显属性/温湿度控件全部失效。
        # 因此改成用「冒号转下划线」的安全文件名自建缓存，并让上游只做
        # 纯网络拉取（cache_path=None），彻底绕开该 Windows 兼容性问题。
        safe_path = Path(cache_dir) / f"{spec_type.replace(':', '_')}.json"
        if safe_path.is_file():
            try:
                info = json.loads(safe_path.read_text(encoding="utf-8"))
                if not isinstance(info, dict):
                    raise ValueError("spec cache is not a JSON object")
                _attach_units(info, spec_type)
                spec_zh.apply_fallback(info)
                return info
            except (json.JSONDecodeError, UnicodeDecodeError, OSError, ValueError):
                # 缓存损坏（多见于并发写坏）→ 删掉重新拉取
                try:
                    safe_path.unlink(missing_ok=True)
                except OSError:
                    pass
        try:
            info = get_device_info(spec_type, cache_path=None)
        except Exception as error:
            # 网络超时/证书错误是瞬时的，不能当成「无此规格」永久缓存
            retry_map[spec_type] = time.monotonic() + 60
            logger.warning("拉取设备规格失败（%.0fs 后重试）: %s (%s)",
                           spec_type, error, type(error).__name__)
            return _SPEC_TRANSIENT
        if not info:
            return None
        _attach_units(info, spec_type)
        try:
            safe_path.write_text(
                json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        # 部分品类（音箱、温湿度计等）官方数据缺中文 comment，
        # 按属性/动作名兜底补齐，避免界面退化为纯英文（见 spec_zh）
        spec_zh.apply_fallback(info)
        return info

    @staticmethod
    def _find_on_method(info: dict) -> dict | None:
        for prop in info.get("properties", []):
            if prop.get("type") == "bool" and "w" in prop.get("rw", "") and (
                prop["name"] == "on"
                or prop["name"].replace("_", "-").startswith("on-")
            ):
                return prop["method"]
        return None

    def _is_split_parent(self, did: str) -> bool:
        if getattr(self, '_panel_parents', None) is not None:
            return did in self._panel_parents
        model, spec_type, _ = self._device_index.get(did, ('', '', ''))
        if '.switch.' not in model and ':device:switch:' not in spec_type:
            return False
        return any(_device_address(child)[0] == did and child != did
                   for child in self._device_index)

    def _supports_card_power(self, did):
        from .device_controls import supports_card_power
        if self._speaker_target(did) or self._is_split_parent(did):
            return False
        info = (self._device_index.get(_device_address(did)[0])
                or self._device_index.get(did, ('', '', '')))
        model, spec_type, name = info
        return supports_card_power(DeviceInfo(did, name, model, '', '', True, spec_type))

    # ---------- 环境读数（卡片副标题展示用） ----------

    def read_metrics(self, dids: list[str],
                     selections: dict[str, list[str]] | None = None,
                     climate_out: dict[str, dict[str, float]] | None = None,
                     climate_candidates: list[str] | None = None
                     ) -> dict[str, str | None]:
        """批量读取卡片副标题要显示的属性，拼成展示文案。

        按可读属性优先级或用户选择展示。已选项读不到显示破折号，
        没有可展示属性时返回 None。
        多通道设备的同名属性取第一个通道。

        climate_out 传入字典时，会把每台设备读到的温湿度原始值一并
        写进去：顶部环境胶囊固定展示温湿度，不能从用户自定义过的
        副标题文案里反推。climate_candidates 是没有副标题需求、但仍要
        为胶囊读温湿度的设备（比如用户把外显改成不外显或换成功率），
        规格里没有温湿度属性的会被自动跳过。
        """
        # 读属性是只读操作，不要求控制权限：与 MiHome 一致，账号受限时
        # 卡片副标题仍应能显示温湿度，不能因缺写权限整批失败
        selections = selections or {}
        devices = list(dict.fromkeys([*dids, *(climate_candidates or [])]))
        specs = self._specs_for(devices)
        targets = {}
        shown = {}
        metadata = {}
        for did in devices:
            by_name = {}
            for prop in (specs.get(did) or {}).get("properties", []):
                if "r" in (prop.get("rw") or ""):
                    by_name.setdefault(prop.get("name"), prop)
            shown[did] = []
            if did in dids:
                shown[did] = (list(selections[did] or []) if did in selections
                              else _pick_default_metrics(by_name))
            for name in dict.fromkeys([*shown[did], *_DEFAULT_METRICS]):
                prop = by_name.get(name)
                if not prop and name in ("humidity", "relative-humidity"):
                    prop = by_name.get("relative-humidity") or by_name.get("humidity")
                method = (prop or {}).get("method") or {}
                if not method.get("siid") or not method.get("piid"):
                    continue
                key = (_device_address(did)[0], method["siid"], method["piid"])
                targets.setdefault(key, []).append((did, name))
                metadata[did, name] = prop

        queries = [dict(did=d, siid=s, piid=p) for d, s, p in targets]
        values = {did: {} for did in devices}
        for start in range(0, len(queries), _BATCH_SIZE):
            try:
                rows = self._api.get_devices_prop(queries[start:start + _BATCH_SIZE])
            except Exception:
                logger.warning("读取外显属性批次失败", exc_info=True)
                continue
            for item in rows if isinstance(rows, list) else ():
                if not isinstance(item, dict) or item.get("code") != 0:
                    continue
                key = (str(item.get("did")), item.get("siid"), item.get("piid"))
                for did, name in targets.get(key, []):
                    prop = metadata[did, name]
                    raw = item.get("value")
                    if name in ENVIRONMENT and not fresh_sample(item.get("updateTime")):
                        continue
                    values[did][name] = metric_value(name, raw, prop)

        if climate_out is not None:
            for did, got in values.items():
                climate_out[did] = {n: got[n] for n in _DEFAULT_METRICS
                                    if isinstance(got.get(n), (float, int))}
        return {did: format_metrics_text({
            n: values[did].get(n) for n in shown[did]
            if (did, n) in metadata or did in selections
        }) for did in dids}

    def _specs_for(self, dids: list[str]) -> dict[str, dict | None]:
        """did -> spec 映射，spec_type 增量补齐 + spec 并发拉取。

        与 power_states 共用设备索引、内存 spec 缓存与上游文件缓存，
        轮询同时刷开关和读数时不会产生额外请求。同一规格多台设备只拉
        一次：上游把 spec 缓存在按规格命名的同一个文件里，并发拉取
        同规格会互相覆盖写坏缓存。
        """
        if any(_device_address(d)[0] not in self._device_index
               and d not in self._device_index for d in dids):
            self._refresh_device_index()

        result: dict[str, dict | None] = {}
        to_fetch: list[str] = []
        with self._cache_guard():
            for did in dids:
                # 子通道 did（xxx.s2）没有独立索引，用父设备查 spec
                base_did = _device_address(did)[0]
                info = (self._device_index.get(base_did)
                        or self._device_index.get(did, ("", "", "")))
                spec_type = info[1]
                if not spec_type or self._speaker_target(did):
                    result[did] = None
                elif spec_type in self._spec_cache:
                    result[did] = self._spec_cache[spec_type]
                else:
                    to_fetch.append(spec_type)
        # 保序去重：同上循环里内存缓存未命中时会把同规格多台设备重复
        # 入列，并发线程拉同一规格会同时写同一个缓存文件互相覆盖
        to_fetch = list(dict.fromkeys(to_fetch))

        if to_fetch:
            cache_dir = self._api.auth_data_path.parent
            with ThreadPoolExecutor(max_workers=min(_SPEC_WORKERS, len(to_fetch))) as pool:
                fetched = pool.map(
                    lambda st: self._fetch_spec(st, cache_dir), to_fetch
                )
                # pool.map 是惰性迭代器：先在锁外把网络结果全部收齐，
                # 再进锁写缓存，避免持锁等 HTTP 超时阻塞其它线程
                fetched = list(fetched)
                with self._cache_guard():
                    for spec_type, spec in zip(to_fetch, fetched):
                        if spec is not _SPEC_TRANSIENT:
                            self._spec_cache[spec_type] = spec
                            getattr(self, "_spec_retry_at", {}).pop(spec_type, None)
            with self._cache_guard():
                for did in dids:
                    if did not in result:
                        base_did = _device_address(did)[0]
                        info = (self._device_index.get(base_did)
                                or self._device_index.get(did, ("", "", "")))
                        result[did] = self._spec_cache.get(
                            info[1]
                        )
        return {did: _channel_spec(info, did) if info else None
                for did, info in result.items()}

    def _refresh_device_index(self) -> None:
        """重建 did -> (model, spec_type, name) 索引，自有与共享设备合并。

        采用 upsert 而非整体清空重建：列表接口偶发返回空（尤其共享
        列表）时，旧条目仍在才能继续组装共享设备；已移除设备的残留
        条目无害，UI 不会再给出入口。
        """
        try:
            all_devices = (
                self._api.get_devices_list()
                + self._api.get_shared_devices_list()
            )
        except Exception as exc:
            raise _wrap_error(exc, "获取设备列表失败") from exc
        clean = [d for d in all_devices if str(d.get("did") or "")]
        with self._cache_guard():
            for d in clean:
                did = str(d["did"])
                self._device_index[did] = (
                    d.get("model", ""), d.get("spec_type") or "", d.get("name", ""))
            # 面板父设备判定与 prepare_device_cards 的 switch_channels 同口径：
            # 父自身是开关 + 存在 父.sN 子通道。旧实现要求子通道 model 含
            # switch，面板下挂子灯（子条目不属开关类）时漏判，且该口径在
            # list_devices 之后覆盖口径 A，导致 _is_split_parent 拦截漂移。
            channel_parents = {_device_address(str(d['did']))[0]
                               for d in clean
                               if _device_address(str(d['did']))[1] is not None}
            self._panel_parents = {
                p for p in channel_parents
                if ('.switch.' in self._device_index.get(p, ('', '', ''))[0]
                    or ':device:switch:' in self._device_index.get(p, ('', '', ''))[1])
            }

    # ---------- 设备图标 ----------

    def icon_urls(self, models: list[str]) -> dict[str, str | None]:
        """model -> 图标 URL，增量拉取：只对缓存里没有的型号调接口。

        成功结果写入内存与磁盘缓存；失败仅记内存 None（本次会话不再
        重试，下次启动重新尝试），避免网络抖动时每轮刷新重复打接口。
        """
        if not models:
            return {}
        with self._cache_guard():
            missing = [m for m in models if m not in self._icon_cache]
        if missing:
            for model in missing:
                url = self._fetch_icon_url(model)
                with self._cache_guard():
                    self._icon_cache[model] = url
            with self._cache_guard():
                snapshot = {k: v for k, v in self._icon_cache.items() if v}
            icon_store.save_urls(snapshot)
        with self._cache_guard():
            return {m: self._icon_cache[m] for m in models
                    if self._icon_cache.get(m)}

    def _fetch_icon_url(self, model: str) -> str | None:
        """调 productconfig/get_icon 取图标 CDN 地址（302 重定向的 Location）。

        与 _request 的差异：这个接口靠重定向返回图片地址而非 JSON 响应体，
        必须关闭自动跟随重定向自己读 Location；签名与刷新逻辑保持一致。
        """
        uri = "/v2/productconfig/get_icon"
        try:
            self._api._refresh_token()
            params = {"data": json.dumps(
                {"icon_name": "icon_real", "model": model},
                separators=(",", ":"))}
            nonce = gen_nonce()
            signed_nonce = get_signed_nonce(self._api.auth_data["ssecurity"], nonce)
            params = generate_enc_params(
                uri, "POST", signed_nonce, nonce, params,
                self._api.auth_data["ssecurity"])
            ret = self._api.session.post(
                self._api.api_base_url + uri, data=params,
                allow_redirects=False, timeout=(3.05, 6))
        except Exception as exc:
            logger.warning("获取设备图标失败 %s: %s", model, exc)
            return None
        if ret.status_code != 302:
            logger.info("获取设备图标未重定向 %s: HTTP %s", model, ret.status_code)
            return None
        return ret.headers.get("Location")

    def icon_file(self, model: str, url: str) -> Path | None:
        """下载图标到本地缓存并返回文件路径；已存在直接返回，失败返回 None。"""
        path = icon_store.icon_path(model)
        if path.exists():
            return path
        import requests

        try:
            r = requests.get(url, timeout=(3.05, 6))
            if r.status_code != 200 or not r.content:
                logger.warning("下载设备图标失败 %s: HTTP %s", model, r.status_code)
                return None
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(r.content)
            return path
        except Exception as exc:
            logger.warning("下载设备图标失败 %s: %s", model, exc)
            return None

    def has_product_page_name(self, model: str) -> bool:
        """该型号的产品页中文名是否已解析过（含“确认无”的情况）。"""
        with self._cache_guard():
            return model in self._product_page_names

    def cached_product_page_names(self, models: list[str]) -> dict[str, str]:
        """已解析且含中文的产品页名称（model -> name）。"""
        result: dict[str, str] = {}
        with self._cache_guard():
            for model in models:
                name = self._product_page_names.get(model)
                if name and any("\u4e00" <= ch <= "\u9fff" for ch in name):
                    result[model] = name
        return result

    def product_page_name(self, model: str) -> str | None:
        """抓取 miot-spec 产品页（/p/<model>）的中文商品名。

        用于无公开 spec 的设备（如仅蓝牙类）：这类设备在 /spec/ 路径
        404、specSummary.available=False，没有 spec 产品名可读，只有
        产品页里有本地化商品名。任何失败都缓存 None（含网络超时）：
        该功能只是显示名锦上添花，而 jobs 是单线程串行队列，若失败不
        记忆，秒级的轮询会把超时请求反复排进队列，堵死后续设备控制。
        老站已基本不可用（响应超时或 404），失败记忆让每型号一个会
        话只踩一次坑。阻塞，须后台线程调用。
        """
        with self._cache_guard():
            if model in self._product_page_names:
                return self._product_page_names[model]
        import requests

        name = None
        def _fetch(path: str) -> str | None:
            """取某个详情页里的商品名，任何异常都当没有。"""
            try:
                resp = requests.get(
                    f"https://home.miot-spec.com/{path}/{model}", timeout=3,
                    headers={"User-Agent": "Mozilla/5.0"})
                if resp.status_code != 200:
                    return None
                matched = re.search(
                    r'<script data-page="app" type="application/json">(.*?)</script>',
                    resp.text, re.S)
                if not matched:
                    return None
                product = json.loads(matched.group(1)).get("props", {}).get("product", {})
                return product.get("name") or None
            except Exception as exc:
                logger.warning("产品页名称查询失败 %s/%s: %s", path, model, exc)
                return None

        # 两个路径登记的信息并不一致：有的型号 /p/ 是 404 或超时，
        # 但 /spec/ 里有商品名，所以前一个拿不到时补查一次
        for path in ("p", "spec"):
            candidate = _fetch(path)
            if candidate and any("一" <= ch <= "鿿" for ch in candidate):
                name = candidate
                break
        with self._cache_guard():
            self._product_page_names[model] = name
            snapshot = {m: n for m, n in self._product_page_names.items() if n}
        if name:
            # 只把成功结果落盘：失败留给下次启动重试
            name_store.save(snapshot)
        return name

    def spec_has_published_functions(self, spec_type: str) -> bool | None:
        """该规格是否发布过含属性的功能 spec。

        True=有属性；False=无公开规格（云端未下发 spec_type）或无属性
        （无可控制功能）；None=spec 尚未拉取（未知，调用方应视为有并
        等待轮询证实）。
        """
        if not spec_type:
            # 云端不下发 spec_type 即官方确认无公开规格，无需等待轮询
            return False
        if spec_type not in self._spec_cache:
            return None
        spec = self._spec_cache[spec_type]
        return bool(spec and spec.get("properties"))

    def localized_product_names(self, dids: list[str], names: dict[str, str]) -> dict[str, str]:
        """did -> spec 中文产品名，用于替换未改名的英文默认设备名。

        米家 APP 对未改名设备显示的是产品库本地化商品名，而第三方
        设备列表接口的 name 字段只有英文默认名（国际版产品尤甚）。
        spec 数据里带有中文产品名，本方法从**已缓存的 spec**（不发起
        网络请求）读取：仅当云端名为纯 ASCII（未改名）且 spec 产品名
        含中文时返回，否则该 did 不在结果中（保持云端原名）。
        """
        def has_cjk(s: str) -> bool:
            return any("\u4e00" <= ch <= "\u9fff" for ch in s)

        result: dict[str, str] = {}
        for did in dids:
            name = names.get(did, "")
            if not name or has_cjk(name):
                continue  # 已是中文（用户改名或国内默认名），不替换
            model, spec_type, _ = self._device_index.get(did, ("", "", ""))
            spec = self._spec_cache.get(spec_type) if spec_type else None
            if spec:
                spec_name = str(spec.get("name") or "")
                if spec_name and has_cjk(spec_name) and spec_name != name:
                    result[did] = humanize_device_name(spec_name)
                    continue
            # spec 往往只在打开过详情后才进内存；启动首屏必须同时看
            # 产品页中文名缓存，否则像 Xiaomi_FA8A 这类英文默认名会
            # 一直留在主界面，直到用户逐台打开详情才被纠正。
            product_names = getattr(self, "_product_page_names", None) or {}
            product_name = product_names.get(model) if model else None
            if product_name and has_cjk(product_name) and product_name != name:
                result[did] = humanize_device_name(product_name)
        return result


# 卡片副标题默认显示的两项；插座的功率这类需求由用户自选覆盖
_DEFAULT_METRICS = ("temperature", "relative-humidity")

# 各类设备默认外显优先级：按规格里实际存在的属性依次挑前两项
_DEFAULT_PRIORITY = (
    "pm2.5-density", "pm25-density", "hcho-density", "formaldehyde",
    "pm10-density", "pm1", "co2-density",
    "brightness", "color-temperature", "temperature",
    "relative-humidity", "humidity", "current-power", "power-consumption",
)


def _pick_default_metrics(by_name: dict) -> list[str]:
    """默认只展示该规格实际可读的属性。"""
    return [n for n in _DEFAULT_PRIORITY if n in by_name][:2]

# 打包 RGB 的整数值（0xRRGGBB）不是可读数值：直接显示会变成卡片上
# 莫名其妙的「0」。外显选择与副标题拼接都要把它排除掉。
_COLOR_METRIC_NAMES = frozenset({"color", "rgb", "rgb-color"})


def is_color_metric(name: str) -> bool:
    """属性名是否是打包 RGB 颜色值（color / rgb / color-2 等）。"""
    return re.sub(r"-[0-9]+$", "", str(name).replace("_", "-")) in _COLOR_METRIC_NAMES


ENVIRONMENT = {"temperature", "relative-humidity", "humidity", "pm2.5-density",
               "pm25-density", "pm10-density", "pm1", "co2-density",
               "hcho-density", "formaldehyde", "tvoc-density"}


def _attach_units(info, spec_type):
    # mijiaAPI 5 的扁平化结果遗漏 unit。按实例 ID 连接公开规格，保留 SDK 路由。
    props = [p for p in info.get("properties", [])
             if p.get("name") in ENVIRONMENT and "unit" not in p]
    if not props:
        return
    from .diagnostics import fetch_public_spec
    raw, _ = fetch_public_spec(spec_type)
    if not raw:
        return
    units = {(s.get("iid"), p.get("iid")): p
             for s in raw["services"] if isinstance(s, dict)
             for p in s.get("properties") or [] if isinstance(p, dict)}
    for prop in props:
        method = prop.get("method") or {}
        source = units.get((method.get("siid"), method.get("piid")), {})
        prop["unit"] = source.get("unit")
        if "scale" in source:
            prop["scale"] = source["scale"]


def fresh_sample(timestamp):
    # updateTime 是最后一次变化时间。只对环境采样设限，开关可数天不变。
    if timestamp is None:
        return True
    try:
        stamp = float(timestamp)
    except (ValueError, TypeError, OverflowError):
        return False
    return -300 <= time.time() - stamp <= 3600


def metric_number(name, raw, prop=None):
    if isinstance(raw, bool):
        return None
    prop = prop or {}
    try:
        value = float(raw)
        bounds = prop.get("range") or prop.get("value-range")
        if bounds and not float(bounds[0]) <= value <= float(bounds[1]):
            return None
        # 步长只描述分辨率，不是倍乘系数。仅应用明确声明的倍率。
        value *= float(prop.get("scale", 1))
    except (ValueError, TypeError, OverflowError, IndexError):
        return None
    if not math.isfinite(value):
        return None
    unit = str(prop.get("unit") or "").lower().replace("µ", "μ").replace("³", "3")
    if name in ("hcho-density", "formaldehyde", "tvoc-density"):
        if unit in ("μg/m3", "ug/m3"):
            value /= 1000
        elif unit not in ("", "mg/m3"):
            return None
    if name in ("pm2.5-density", "pm25-density", "pm10-density", "pm1"):
        if unit == "mg/m3":
            value *= 1000
        elif unit not in ("", "μg/m3", "ug/m3"):
            return None
    if name in ("humidity", "relative-humidity") and unit not in ("", "percentage", "%"):
        return None
    if name == "co2-density" and unit not in ("", "ppm"):
        return None
    if name == "temperature" and unit not in ("", "celsius", "°c", "fahrenheit", "°f"):
        return None
    if name == "temperature" and unit in ("fahrenheit", "°f"):
        value = (value - 32) / 1.8
    if name == "temperature" and value < -273.15:
        return None
    if name == "brightness" and bounds and float(bounds[1]) > 100:
        value = value * 100 / float(bounds[1])
    if name in ("relative-humidity", "humidity", "battery-level", "brightness") and not 0 <= value <= 100:
        return None
    if name in ("color-temperature", "hcho-density", "formaldehyde", "co2-density") and value <= 0:
        return None
    if name in ENVIRONMENT and name != "temperature" and value < 0:
        return None
    return value if math.isfinite(value) else None


def metric_value(name, raw, prop):
    if prop.get("type") == "bool" and name not in ENVIRONMENT:
        flag = parse_flag(raw)
        return None if flag is None else "开" if flag else "关"
    if prop.get("type") == "string" and name not in ENVIRONMENT:
        return raw.strip() if isinstance(raw, str) else None
    value = metric_number(name, raw, prop)
    if value is not None and _is_enum_property(prop):
        for option in prop.get("value-list") or prop.get("value_list"):
            if option.get("value") == value:
                return spec_zh.translate_value(option.get("description") or option.get("desc") or "")
        return None
    return value


def is_displayable_metric(name, value) -> bool:
    if is_color_metric(name):
        return False
    if isinstance(value, str) and name not in ENVIRONMENT:
        return bool(value.strip())
    return metric_number(name, value) is not None


# 属性名 -> 展示单位。规格里的 unit 字段大量为 null，不能依赖，
# 这里按 SI 标准属性名兜底；未收录的属性只显示数值不带单位
_UNIT_BY_PROP = {
    "temperature": "°C",
    "relative-humidity": "%",
    "humidity": "%",
    "battery-level": "%",
    "power": "W",
    "electric-power": "W",
    "voltage": "V",
    "electric-current": "A",
    "power-consumption": "kWh",
    "pm2.5-density": "μg/m³",
    "pm25-density": "μg/m³",
    "pm10-density": "μg/m³",
    "pm1": "μg/m³",
    "formaldehyde": "mg/m³",
    "hcho-density": "mg/m³",
    "tvoc-density": "mg/m³",
    "co2-density": "ppm",
    "illumination": "lx",
}


def parse_flag(value) -> bool | None:
    """JSON 布尔值、0/1 及其字符串形式。未知值绝不按 Python 真值推断。"""
    if isinstance(value, str):
        value = value.strip().lower()
    if value in (True, "1", "true"):
        return True
    if value in (False, "0", "false"):
        return False
    return None


def merge_device_entries(devices: list[dict]) -> list[dict]:
    """合并自有/共享两份设备列表，按 did 去重并保留首次出现顺序。

    同一台设备可能同时出现在两份列表里（共享回自己的家庭、多家庭
    账号）。两份条目的 isOnline 可能不一致，只要任一份在线就算在线，
    否则会出现「手机里开着、桌面端显示离线」。其余字段只在首份为空
    时用后份补齐，避免后份的空值覆盖有效信息。
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    for entry in devices:
        did = str(entry.get("did") or "")
        if not did:
            continue
        if did not in merged:
            merged[did] = dict(entry)
            order.append(did)
            continue
        base = merged[did]
        flags = (parse_flag(base.get("isOnline")), parse_flag(entry.get("isOnline")))
        base["isOnline"] = True if True in flags else False if False in flags else None
        for key in ("name", "model", "spec_type", "extra"):
            if not base.get(key) and entry.get(key):
                base[key] = entry[key]
    return [merged[did] for did in order]


_ENUM_TEXT_ZH = {
    "Computer": "电脑", "Warmth": "暖光", "Leisure": "休闲", "Office": "办公",
    "Default": "默认", "On": "开", "Off": "关", "Custom-Mode": "自定义",
    # 空气净化器/环境类枚举描述
    "Excellent": "优", "Good": "良", "Moderate": "中", "Poor": "差", "Bad": "差",
    "Unhealthy": "不健康", "Very Unhealthy": "很不健康", "Severe": "严重",
    "None": "无", "Low": "低", "Medium": "中", "High": "高", "Auto": "自动",
    "Manual": "手动", "Silent": "静音", "Sleep": "睡眠", "Favorite": "收藏",
    "Idle": "待机", "Running": "运行中", "Normal": "正常",
}
# 规格 value-list 的英文描述统一并入这张表，格式化时优先命中
for _k, _v in spec_zh.VALUE_ZH.items():
    _ENUM_TEXT_ZH.setdefault(_k, _v)


def format_metrics_text(values: dict[str, float],
                        enum_labels: dict[str, dict[int, str]] | None = None) -> str | None:
    """把若干属性读数拼成卡片副标题文案；全无效时返回 None。

    values 的键是属性名，插入顺序即展示顺序。卡片副标题与详情面板
    回读共用，避免量纲启发式两处漂移。

    卡片宽度有限，但只写「1% 0」这种裸数值用户看不懂是在说什么：
    每项都带中文属性名，多项之间用中点分隔。属性名查不到时退回
    英文名，至少保持可诊断。
    """
    parts: list[str] = []
    enum_labels = enum_labels or {}
    for name, value in values.items():
        label = spec_zh.lookup_zh(name, spec_zh.PROPERTY_ZH) or name
        if is_color_metric(name):
            continue
        if name in ENVIRONMENT:
            value = metric_number(name, value)
        if value is None or (isinstance(value, str) and not value.strip()):
            parts.append(f"{label} —")
            continue
        if isinstance(value, str):
            text = _ENUM_TEXT_ZH.get(value.strip(), value.strip())
            if text:
                parts.append(f"{label} {text}")
            continue
        if metric_number("", value) is None:
            parts.append(f"{label} —")
            continue
        mapping = enum_labels.get(name)
        if mapping:
            raw = mapping.get(int(round(float(value))), str(value))
            text = _ENUM_TEXT_ZH.get(raw, raw)
            parts.append(f"{label} {text}")
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if not is_displayable_metric(name, numeric):
            continue
        parts.append(f"{label} {format_metric(name, numeric)}")
    return " · ".join(parts) if parts else None


def format_metric(name: str, value: float) -> str:
    """只格式化校验过的物理量，不根据读数大小猜测单位。"""
    value = metric_number(name, value)
    if value is None:
        return "—"
    if name in ("hcho-density", "formaldehyde", "tvoc-density"):
        number = f"{value:.3f}" if round(value, 3) == value else f"{value:g}"
        return number + "mg/m³"
    if name in ENVIRONMENT - {"temperature", "relative-humidity", "humidity"}:
        return f"{value:g}{_UNIT_BY_PROP[name]}"
    if is_color_metric(name):
        # 打包 RGB：按网页习惯显示成 #RRGGBB，避免裸整数
        return f"#{max(0, min(0xFFFFFF, int(value))):06X}"
    if name == "temperature":
        return f"{value:g}°C" if value != round(value, 1) else f"{value:.1f}°C"
    if name in ("relative-humidity", "humidity"):
        return f"{value:g}%"
    if name == "battery-level":
        return f"{round(value)}%"
    if name in ("power", "electric-power"):
        return f"{value:.1f}W"
    if name == "power-consumption":
        return f"{value:.2f}kWh"
    if name == "brightness":
        # 灯具亮度：1–100 的百分比，四舍五入取整，避免出现 30.0000001%
        return f"{round(value)}%"
    if name == "color-temperature":
        # 色温：以色温 K 存储（2700–6500），直接显示整开尔文
        return f"{round(value)}K"
    unit = _UNIT_BY_PROP.get(name, "")
    if not unit:
        return f"{value:g}"
    # 带单位的整数量纲（电压、电流等）保留一位小数足够
    return f"{value:.1f}{unit}"
