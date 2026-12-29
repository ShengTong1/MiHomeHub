# SPDX-License-Identifier: GPL-3.0-or-later
"""M3a：PowerTransport 抽象层单测。

锁定接缝：界面层通过 transport 读写开关，PollingTransport 必须逐字节委托
给 MijiaService 的既有批量接口，且支持延迟解析 service（运行期替换生效）。
"""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mihomehub.core.transports import (
    PowerTransport, PollingTransport, build_default_transport,
    GatewayInfo, GatewayLocator, ServiceGatewayLocator, MqttTransport,
    TransportUnavailable, FailoverTransport)


class PollingTransportTest(unittest.TestCase):
    def test_read_delegates_to_power_states(self):
        svc = Mock()
        svc.power_states.return_value = {"a": True, "b": None}
        t = PollingTransport(svc)
        self.assertEqual(t.read_states(["a", "b"]), {"a": True, "b": None})
        svc.power_states.assert_called_once_with(["a", "b"])

    def test_write_delegates_to_set_power_state(self):
        svc = Mock()
        PollingTransport(svc).write_state("a", True)
        svc.set_power_state.assert_called_once_with("a", True)

    def test_toggle_delegates_and_returns_new_state(self):
        svc = Mock()
        svc.toggle_power.return_value = False
        self.assertFalse(PollingTransport(svc).toggle("a"))
        svc.toggle_power.assert_called_once_with("a")

    def test_lazy_service_holder_tracks_replacement(self):
        # 传零参可调用对象：传输每次调用实时取最新 service，支持运行期替换
        current = SimpleNamespace(
            power_states=Mock(return_value={"a": True}))
        t = PollingTransport(lambda: current)
        self.assertEqual(t.read_states(["a"]), {"a": True})
        # 替换宿主后的 service
        newer = SimpleNamespace(power_states=Mock(return_value={"a": False}))
        current = newer
        self.assertEqual(t.read_states(["a"]), {"a": False})
        newer.power_states.assert_called_once_with(["a"])

    def test_build_default_returns_failover_over_polling(self):
        t = build_default_transport(Mock())
        self.assertIsInstance(t, FailoverTransport)
        self.assertIsInstance(t, PowerTransport)
        # 无网关参数（Mock 无 gateway_candidates 有效返回）时应回退到云轮询
        self.assertEqual(t.name, "cloud-poll")

    def test_transport_exposes_name(self):
        self.assertEqual(PollingTransport(Mock()).name, "cloud-poll")


class _NoGateway(GatewayLocator):
    def locate(self, did=None):
        return None


class _FixedGateway(GatewayLocator):
    def __init__(self, gw):
        self._gw = gw

    def locate(self, did=None):
        return self._gw


class FailoverTransportTest(unittest.TestCase):
    def test_falls_back_when_no_gateway(self):
        fb = PollingTransport(Mock())
        fb._service.power_states.return_value = {"a": True}
        t = FailoverTransport(MqttTransport(_NoGateway()), fb)
        self.assertFalse(getattr(t, "_primary").available)
        self.assertEqual(t.read_states(["a"]), {"a": True})
        self.assertEqual(t.name, "cloud-poll")

    def test_primary_used_when_available_and_fills_gaps(self):
        # primary=MQTT（有推送缓存 a），fallback=轮询填充未命中的 b
        class _AvailMqtt(MqttTransport):
            @property
            def available(self):
                return True
            def read_states(self, dids):
                return {d: (True if d == "a" else None) for d in dids}
        fb = PollingTransport(Mock())
        fb._service.power_states.return_value = {"b": False}
        t = FailoverTransport(_AvailMqtt(_NoGateway()), fb)
        self.assertEqual(t.read_states(["a", "b"]), {"a": True, "b": False})
        # name 返回「最近一次实际选择」的通道，读之前尚未选择
        self.assertEqual(t.name, "local-mqtt")
        fb._service.power_states.assert_called_once_with(["b"])

    def test_primary_write_falls_back_on_unavailable(self):
        class _UnavailMqtt(MqttTransport):
            @property
            def available(self):
                return True
            def write_state(self, did, state):
                raise TransportUnavailable("boom")
        fb = PollingTransport(Mock())
        t = FailoverTransport(_UnavailMqtt(_NoGateway()), fb)
        t.write_state("a", True)
        fb._service.set_power_state.assert_called_once_with("a", True)


class ServiceGatewayLocatorTest(unittest.TestCase):
    def test_empty_when_service_has_no_candidates(self):
        loc = ServiceGatewayLocator(SimpleNamespace(gateway_candidates=lambda: []))
        self.assertIsNone(loc.locate())

    def test_builds_info_from_candidate(self):
        svc = SimpleNamespace(gateway_candidates=lambda: [
            {"did": "1", "localip": "192.168.1.9", "token": "tok",
             "gateway_did": "1"}])
        gw = ServiceGatewayLocator(svc).locate()
        self.assertEqual(gw.host, "192.168.1.9")
        self.assertEqual(gw.port, 8883)
        self.assertEqual(gw.username, "1")


class MqttPushTest(unittest.TestCase):
    def test_timeout_stops_client_before_fallback(self):
        client = Mock()
        api = SimpleNamespace(Client=Mock(return_value=client))
        mqtt = SimpleNamespace(client=api)
        modules = {"paho": SimpleNamespace(mqtt=mqtt), "paho.mqtt": mqtt, "paho.mqtt.client": api}
        t = MqttTransport(_FixedGateway(GatewayInfo(host="test.invalid")), connect_timeout=0)
        with patch.dict("sys.modules", modules):
            self.assertFalse(t.available)
        client.loop_stop.assert_called_once()
        client.disconnect.assert_called_once()
        self.assertIsNone(t._client)

    def test_publish_failure_does_not_cache_success_and_close_forgets_account(self):
        t = MqttTransport(_NoGateway())
        t._client = Mock()
        t._client.publish.return_value.rc = 4
        t._pending_subs.add("a")
        t.update_from_push("a", False)
        with self.assertRaises(TransportUnavailable):
            t.write_state("a", True)
        self.assertFalse(t._cache)
        t.update_from_push("a", True)
        t.close()
        self.assertFalse(t._cache or t._pending_subs or t._subscribed or t._cooling())

    def test_on_message_updates_cache_and_reads_hit_cache(self):
        t = MqttTransport(_NoGateway())
        t._cache["a"] = None
        msg = SimpleNamespace(topic="device/a/status", payload=b"on")
        t._on_message(None, None, msg)
        self.assertEqual(t._cache["a"], True)
        msg2 = SimpleNamespace(topic="device/a/status", payload=b"off")
        t._on_message(None, None, msg2)
        self.assertEqual(t._cache["a"], False)

    def test_on_message_ignores_garbage(self):
        t = MqttTransport(_NoGateway())
        t._on_message(None, None, SimpleNamespace(topic="x", payload=b"???"))
        self.assertEqual(t._cache, {})


class ChannelCallbackTest(unittest.TestCase):
    def test_reports_channel_on_change(self):
        seen = []
        fb = PollingTransport(Mock())
        fb._service.power_states.return_value = {"a": True}
        t = FailoverTransport(MqttTransport(_NoGateway()), fb)
        t.set_channel_change_callback(seen.append)
        t.read_states(["a"])
        t.read_states(["a"])  # 同名不重复上报
        self.assertEqual(seen, ["cloud-poll"])


if __name__ == "__main__":
    unittest.main()
