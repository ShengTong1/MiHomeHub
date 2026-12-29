# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""PowerTransport 抽象层：开关状态读取/写入的可插拔传输通道。

设计目标（M3a 纯重构）：把「读哪些设备、怎么合并、怎么下发」从界面层
抽离为可替换的传输实现，为后续接入本地 MQTT（M3b）预留插槽，同时让
现有云 HTTP 轮询（PollingTransport）行为严格保持不变。

- PowerTransport：接口契约，只有 4 个方法。
- PollingTransport：默认实现，完全委托给 MijiaService 的既有批量接口，
  语义与重构前逐字节一致。

线程模型：这些方法都会发起网络 IO，必须在 JobExecutor 的单线程队列里
调用；界面层（main_window）负责把调用提交到 jobs、把结果送回主线程。
"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


@dataclass
class GatewayInfo:
    """本地 MQTT 网关的连接参数。"""

    host: str
    port: int = 8883
    # 网关 MQTT 客户端凭据（用户名/密码/CA 等，M3b 真机段填充）
    username: str = ""
    password: str = ""
    # 下发/订阅用的标识；缺省用设备 did 组装 topic
    gateway_did: str = ""
    ca_cert: Optional[str] = None
    use_tls: bool = True


class PowerTransport(ABC):
    """开关状态传输通道的接口契约。

    实现者需保证：
    - 方法可被后台线程调用，内部不得直接触碰 Qt 对象；
    - read_states 返回 {did: True/False/None}，缺失或失败记为 None；
    - 写操作失败抛 ServiceError（携带中文可读信息）。
    """

    #: 传输通道标识，用于状态栏/诊断展示，如 'cloud-poll'、'local-mqtt'
    name: str = "abstract"

    @abstractmethod
    def read_states(self, dids: list[str]) -> dict[str, bool | None]:
        """批量读取若干设备的开关状态。"""

    @abstractmethod
    def write_state(self, did: str, state: bool) -> None:
        """把单台设备开关设为指定状态。"""

    @abstractmethod
    def toggle(self, did: str) -> bool:
        """读取当前状态并取反写入，返回新状态。"""

    def close(self) -> None:
        """释放底层资源（连接、会话等）；默认无操作。"""


class PollingTransport(PowerTransport):
    """默认传输：完全委托 MijiaService 的云 HTTP 批量接口。

    这是 M3a 重构前界面层直接调用的那套方法（power_states / set_power_state
    / toggle_power）。包一层不改变任何网络时序与缓存语义，只提供一个稳定
    的接缝，方便将来叠加本地 MQTT 并在连不上时回退到这里。
    """

    name = "cloud-poll"

    def __init__(self, service):
        # service 为 MijiaService 实例，或返回实例的零参可调用对象。
        # 用 __call__ 属性显式区分「延迟解析持有者」与「本身就是 Mock」的
        # 情形：真正的函数/闭包带 __call__；Mock 虽然 callable 但我们视为实例。
        self._service = service
        self._lazy = callable(service) and not hasattr(service, "_mock_name")

    def _svc(self):
        # Mock 也是 callable；只有真正的「延迟解析」语义才调用（约定：传入
        # 无参可调用对象表示持有者）。用显式标记区分，避免把 Mock 当工厂调。
        if getattr(self, "_lazy", False):
            return self._service()
        return self._service

    def read_states(self, dids: list[str]) -> dict[str, bool | None]:
        return self._svc().power_states(dids)

    def write_state(self, did: str, state: bool) -> None:
        self._svc().set_power_state(did, state)

    def toggle(self, did: str) -> bool:
        return self._svc().toggle_power(did)


def build_default_transport(service: Any) -> PowerTransport:
    """构造默认传输链。

    M3b：优先本地 MQTT，不可用或无凭据时回退云轮询。两条通道对界面
    暴露同一套 PowerTransport 方法，界面零改动即可享受本地低延迟。
    """
    polling = PollingTransport(service)
    mqtt = MqttTransport(gateway_locator=ServiceGatewayLocator(service))
    return FailoverTransport(primary=mqtt, fallback=polling)


# ======================================================================
# M3b：本地 MQTT 传输（骨架 + 回退链）
#
# 目标链路：界面 -> PowerTransport（优先本地 MQTT，不可用回退云轮询）
# 本地 MQTT 直连网关 8883（TLS），推送状态、下发开关，几十毫秒级且断外网可用。
#
# 现实约束（已核实）：mijiaAPI 5.x 只提供云 HTTP，没有网关/MQTT/设备本地
# token 能力；网关的 host/port/TLS 客户端凭据需自行取得。为了让这一段代码
# 在「没有真机、没有凭证」时也能安全上线，本段刻意做成：
#   * GatewayLocator 负责给出网关连接参数（可注入，缺省从 service 云端
#     设备条目里的 localip/token 拼装；拿不到就返回 None）；
#   * MqttTransport 连不上/参数缺失时 available=False，组合链自动回退；
#   * 真正的 paho 会话延迟导入，paho 未安装也不影响导入本模块。
# ======================================================================

#: 本地 MQTT 一次操作的最长等待（秒）。超时即判本通道本轮不可用并回退。
MQTT_OP_TIMEOUT = 3.0
#: 连续失败多少次后冷却一段时间不再尝试本地通道，避免每步都卡超时。
MQTT_FAILURE_COOLDOWN = 30.0
_TOPIC_STATUS = "device/{did}/status"
_TOPIC_CONTROL = "device/{did}/control"


class GatewayLocator(ABC):
    """网关连接参数来源的接口契约。"""

    @abstractmethod
    def locate(self, did: Optional[str] = None) -> Optional[GatewayInfo]:
        """返回可用网关参数；拿不到返回 None。"""


class ServiceGatewayLocator(GatewayLocator):
    """从 MijiaService 的云端设备条目里组装网关参数。

    米家云端 /home/home_device_list 返回的 device_info 条目在网关/子设备
    上带有 localip 与 token（设备本地密钥）字段。这里的取法保持防御性：
    缺字段即视为不可用，交由上层回退，绝不因拿不到而抛错。

    M3b 真机段会在此接入更完整的 TLS 客户端凭据（用户名/证书）；本骨架
    先把 host/port 与 token 语义打通，凭证部分留 TODO 占位。
    """

    def __init__(self, service):
        self._service = service

    def locate(self, did: Optional[str] = None) -> Optional[GatewayInfo]:
        svc = self._service
        # 与 PollingTransport 的延迟解析约定一致：调用方可能传零参可调用
        # 对象（如 build_default_transport(lambda: self._service)）。不解引用
        # 会让 hasattr(函数对象, "gateway_candidates") 恒为假，本地通道永不启用。
        if callable(svc) and not hasattr(svc, "_mock_name"):
            svc = svc()
        try:
            raw = svc.gateway_candidates() if hasattr(
                svc, "gateway_candidates") else []
        except Exception as exc:  # noqa: BLE001 - 来源失败一律视为不可用
            logger.debug("读取网关候选失败: %s", exc)
            return None
        if not isinstance(raw, (list, tuple)):
            return None
        for item in raw:
            localip = str(item.get("localip") or "").strip()
            if not localip:
                continue
            try:
                port = int(item.get("port") or 8883)
            except (TypeError, ValueError):
                logger.debug("网关端口不是数字，跳过: %r", item.get("port"))
                continue
            if not 1 <= port <= 65535:
                continue
            return GatewayInfo(
                host=localip,
                port=port,
                # TODO(M3b 真机段): 用 token 走米家 MQTT 认证派生实际客户端
                # 凭据；此处先放占位，认证失败会被回退链兜住，不影响现网。
                username=str(item.get("did") or ""),
                password="__TOKEN_DERIVATION_PENDING__",
                gateway_did=str(item.get("gateway_did") or item.get("did") or ""),
            )
        return None


class MqttTransport(PowerTransport):
    """本地 MQTT 通道：直连网关 8883，推送状态、下发开关。

    行为约定：
    - available 反映「当前是否具备可用连接」；不满足即令调用方回退。
    - read_states 在可用时优先读推送缓存（subscribe 后维护），缓存未命中
      的 did 返回 None 交由上层补齐；不可用则整批抛 TransportUnavailable。
    - 网络、认证、超时任何异常都包成 TransportUnavailable，触发回退。
    """

    name = "local-mqtt"

    def __init__(self, gateway_locator: GatewayLocator,
                 connect_timeout: float = MQTT_OP_TIMEOUT):
        self._locator = gateway_locator
        self._gw: Optional[GatewayInfo] = None
        self._client = None
        self._connect_timeout = connect_timeout
        self._lock = threading.RLock()
        self._cache: dict[str, bool | None] = {}
        self._last_failure_at = 0.0
        self._fail_streak = 0
        # 待订阅的设备 did 集合；subscribe_needed 声明目标，连上后订阅
        self._pending_subs: set[str] = set()
        # 已在当前 client 上完成 subscribe 的 did；新 did 到达时补订阅
        self._subscribed: set[str] = set()

    # ---------- 连接管理 ----------
    def _cooling(self) -> bool:
        if self._fail_streak <= 0:
            return False
        return (time.monotonic() - self._last_failure_at) < MQTT_FAILURE_COOLDOWN

    def _mark_failure(self) -> None:
        self._fail_streak += 1
        self._last_failure_at = time.monotonic()
        self._disconnect()

    def _disconnect(self):
        # 旧客户端要显式断开：只把引用置 None 会留下仍在跑的 paho
        # 网络线程和 socket，反复失败时越积越多
        client, self._client = self._client, None
        if client is not None:
            try:
                client.loop_stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                client.disconnect()
            except Exception:  # noqa: BLE001
                pass

        self._subscribed.clear()
        self._cache.clear()

    def _mark_success(self) -> None:
        self._fail_streak = 0

    def _ensure_client(self):
        """返回可用 paho 客户端；不可用返回 None（不抛错，交由调用方回退）。"""
        with self._lock:
            if self._client is not None:
                # 连接建立后才出现的 did 也要补订阅，否则缓存永远 miss
                self._subscribe_pending(self._client)
                return self._client
            if self._cooling():
                return None
            gw = self._locator.locate()
            if gw is None:
                return None
            try:
                import paho.mqtt.client as mqtt  # 延迟导入：无 paho 也不崩
            except Exception as exc:  # noqa: BLE001
                logger.info("本地 MQTT 不可用（未安装 paho）: %s", exc)
                self._mark_failure()
                return None
            try:
                client = mqtt.Client(client_id=gw.username or "mihome-win")
                self._client = client  # 超时或认证失败也由 _mark_failure 停止网络线程
                if gw.use_tls:
                    client.tls_set(ca_certs=gw.ca_cert)
                if gw.username:
                    client.username_pw_set(gw.username, gw.password)
                # connect 是阻塞式 TCP 建连且无超时参数：目标 IP 黑洞（设备
                # 休眠但 DHCP 租约仍在）时 SYN 重试可阻塞 20s+，而所有米家
                # 调用都排在同一单线程队列里，一次失败就卡死整条网络链。
                # 改用 connect_async + 等 on_connect 回调：超时即判本轮不可用。
                conn_ready = threading.Event()
                client.on_connect = (
                    lambda _c, _u, _f, _rc, *_a, e=conn_ready: e.set()
                )
                client.connect_async(gw.host, gw.port, keepalive=30)
                client.loop_start()
                if not conn_ready.wait(self._connect_timeout) \
                        or not client.is_connected():
                    raise TimeoutError("MQTT connect timeout")
            except Exception as exc:  # noqa: BLE001 - 连接失败即回退
                logger.info("本地 MQTT 连接失败，回退云轮询: %s", exc)
                self._mark_failure()
                return None
            self._gw = gw
            # 订阅：连上后订阅所有目标设备的状态 topic，推送经 on_message
            # 回填 self._cache，read_states 即可零网络命中。真机段在此挂
            # 真实 on_connect/on_message 回调；骨架先接自维护回调，broker
            # 无真实数据也不会误判可用（仅当 connect 成功才走到这里）。
            try:
                self._client.on_connect = self._on_connect
                self._client.on_message = self._on_message
                self._subscribed.clear()
                self._subscribe_pending(client)
            except Exception as exc:  # noqa: BLE001 - 订阅失败不致命
                logger.debug("本地 MQTT 订阅接线失败（忽略）: %s", exc)
            self._mark_success()
            return client

    def _subscribe_pending(self, client) -> None:
        """对尚未订阅过的 did 补发 subscribe（重复调用安全）。"""
        new = [d for d in self._pending_subs if d not in self._subscribed]
        if not new:
            return
        try:
            for did in new:
                client.subscribe(_TOPIC_STATUS.format(did=did), qos=0)
                self._subscribed.add(did)
        except Exception as exc:  # noqa: BLE001 - 订阅失败不致命
            logger.debug("本地 MQTT 订阅接线失败（忽略）: %s", exc)

    def _on_connect(self, client, userdata, flags, rc, *args):
        # rc==0 表示连接被接受；此时按已知设备补齐订阅
        if rc == 0:
            self._subscribed.clear()
            self._subscribe_pending(client)

    def _on_message(self, client, userdata, msg):
        # 真机段按米家 MQTT 载荷解析真实状态；骨架先把 topic 尾段当 did、
        # 载荷 'on'/'off'/'1'/'0'/'true'/'false' 解析，其余忽略。
        try:
            topic = msg.topic or ""
            payload = (msg.payload or b"").decode("utf-8", "ignore").strip().lower()
            if "/status" in topic:
                # topic 形如 device/{did}/status → 取倒数第二段作 did
                parts = topic.split("/")
                did = parts[-2] if len(parts) >= 2 else topic
                if payload in ("on", "1", "true"):
                    self._cache[did] = True
                elif payload in ("off", "0", "false"):
                    self._cache[did] = False
        except Exception as exc:  # noqa: BLE001
            logger.debug("本地 MQTT 载荷解析失败（忽略）: %s", exc)

    @property
    def available(self) -> bool:
        return self._ensure_client() is not None

    # ---------- PowerTransport ----------
    def read_states(self, dids: list[str]) -> dict[str, bool | None]:
        # 声明订阅意图：连上后这些 did 的 status 会被推送回填缓存
        self._pending_subs.update(dids)
        client = self._ensure_client()
        if client is None:
            raise TransportUnavailable("本地 MQTT 通道不可用")
        # 推送缓存里已有的直接返回；未命中的置 None，交由回退链补齐
        return {did: self._cache.get(did) for did in dids}

    def write_state(self, did: str, state: bool) -> None:
        client = self._ensure_client()
        if client is None:
            raise TransportUnavailable("本地 MQTT 通道不可用")
        try:
            result = client.publish(_TOPIC_CONTROL.format(did=did),
                                    payload="on" if state else "off", qos=0)
            if result.rc != 0:
                raise TransportUnavailable(f"MQTT 发布失败：{result.rc}")
            self._cache[did] = state
        except Exception as exc:  # noqa: BLE001
            self._mark_failure()
            raise TransportUnavailable(f"本地下发失败: {exc}") from exc

    def toggle(self, did: str) -> bool:
        current = self._cache.get(did)
        if current is None:
            # 缓存未命中时不能把 None 当成「关着」：会把已开的设备
            # 再发一次开。交给回退链先读真实状态再取反。
            raise TransportUnavailable("本地 MQTT 尚未收到该设备状态")
        target = not bool(current)
        self.write_state(did, target)
        return target

    def update_from_push(self, did: str, state: bool) -> None:
        """供 MQTT on_message 回调更新推送缓存（真机段接线）。"""
        self._cache[did] = state

    def close(self) -> None:
        with self._lock:
            self._disconnect()
            self._fail_streak = 0
            self._pending_subs.clear()
            self._gw = None


class TransportUnavailable(Exception):
    """本通道本轮不可用，调用方应回退到备用通道。"""


class FailoverTransport(PowerTransport):
    """组合通道：优先 primary，任何不可用/异常回退 fallback。

    回退判定只看「可用性」，不看业务语义：primary 抛 TransportUnavailable
    （或伪造的可用性检查失败）时整批交给 fallback，保证行为与纯云轮询在
    无本地网关时逐字节一致。
    """

    def __init__(self, primary: PowerTransport, fallback: PowerTransport):
        self._primary = primary
        self._fallback = fallback
        self._on_channel_change: Optional[Callable[[str], None]] = None
        self._last_reported_name = ""
        self._active_name = ""

    def set_channel_change_callback(self, cb: Optional[Callable[[str], None]]) -> None:
        """注册通道切换回调（供状态栏展示当前走云轮询还是本地 MQTT）。"""
        self._on_channel_change = cb

    def _report_channel(self) -> None:
        try:
            name = self.name
        except Exception:  # noqa: BLE001
            return
        if name != self._last_reported_name:
            self._last_reported_name = name
            if self._on_channel_change is not None:
                try:
                    self._on_channel_change(name)
                except Exception:  # noqa: BLE001
                    pass

    @property
    def name(self) -> str:  # type: ignore[override]
        # 不能用 primary.available 现算：MqttTransport.available 会真的
        # 建连接，状态栏读一次名字就在主线程发起网络连接。这里返回
        # 最近一次实际选择通道时缓存的名字。
        return self._active_name or getattr(self._fallback, "name", "cloud-poll")

    def _use_primary(self) -> bool:
        avail = getattr(self._primary, "available", None)
        use = True if avail is None else False
        if avail is not None:
            try:
                use = bool(avail)
            except Exception:  # noqa: BLE001
                use = False
        self._active_name = (getattr(self._primary, "name", "local-mqtt") if use
                             else getattr(self._fallback, "name", "cloud-poll"))
        return use

    def read_states(self, dids: list[str]) -> dict[str, bool | None]:
        use_primary = self._use_primary()
        self._report_channel()
        if use_primary:
            try:
                states = self._primary.read_states(dids)
                # primary 只回推送缓存命中项（其余 None）；把 None 缺口交给
                # fallback 补齐，保证每个 did 都有确定结果或 None
                missing = [d for d in dids if states.get(d) is None]
                if missing:
                    filled = self._fallback.read_states(missing)
                    for d in missing:
                        if filled.get(d) is not None:
                            states[d] = filled[d]
                return {d: states.get(d) for d in dids}
            except Exception as exc:  # noqa: BLE001 - 任何通道异常都应回退
                logger.debug("本地读取不可用，回退: %s", exc)
        return self._fallback.read_states(dids)

    def write_state(self, did: str, state: bool) -> None:
        use_primary = self._use_primary()
        self._report_channel()
        if use_primary:
            try:
                self._primary.write_state(did, state)
                return
            except Exception as exc:  # noqa: BLE001
                logger.debug("本地下发不可用，回退: %s", exc)
        self._fallback.write_state(did, state)

    def toggle(self, did: str) -> bool:
        use_primary = self._use_primary()
        self._report_channel()
        if use_primary:
            try:
                return self._primary.toggle(did)
            except Exception as exc:  # noqa: BLE001
                logger.debug("本地切换不可用，回退: %s", exc)
        return self._fallback.toggle(did)

    def close(self) -> None:
        for t in (self._primary, self._fallback):
            try:
                t.close()
            except Exception:  # noqa: BLE001
                pass
