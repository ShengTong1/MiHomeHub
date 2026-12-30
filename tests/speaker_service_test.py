# SPDX-License-Identifier: GPL-3.0-or-later
from unittest.mock import Mock

import pytest

from mihomehub.core.service import MijiaService, ServiceError


@pytest.mark.parametrize("model,spec", [
    ("xiaomi.wifispeaker.test", ""), ("other.speaker.x", ""),
    ("other.light.test", "urn:miot-spec-v2:device:speaker:1"),
])
def test_no_speaker_requests_even_with_cached_device(model, spec):
    svc = object.__new__(MijiaService)
    svc._api = Mock()
    svc._device_index = {"s": (model, spec, "灯")}
    svc._device_cache = {"s": Mock()}
    svc._spec_cache = {}
    for fn in (lambda: svc.device_detail("s"), lambda: svc.read_prop("s", "volume"),
               lambda: svc.read_props("s", ["mute"]), lambda: svc.write_prop("s", "on", False),
               lambda: svc.run_action("s", "play"), lambda: svc.set_power_state("s", True),
               lambda: svc.run_action("s", "execute_text_directive-3")):
        with pytest.raises(ServiceError):
            fn()
    assert svc.power_states(["s"]) == {"s": None}
    svc.read_metrics(["s"])
    assert not svc._api.mock_calls and not svc._device_cache["s"].mock_calls
    svc._api.get_devices_list.return_value = [
        {"did": "s", "model": model, "spec_type": spec, "localip": "192.0.2.1"}]
    svc._api.get_shared_devices_list.return_value = []
    assert svc.gateway_candidates() == []


def test_only_explicit_text_directive_reaches_mock_wifi_speaker():
    svc = object.__new__(MijiaService)
    svc._device_index = {"s": ("xiaomi.wifispeaker.test", "spec", "小爱"), "l": ("xiaomi.light.test", "spec", "灯")}
    svc._device_cache = {"s": Mock(), "l": Mock()}
    for did, args in (("l", ["模拟", 0]), ("s", ["模拟", 1]), ("s", ["模拟"]), ("s", None)):
        with pytest.raises(ServiceError):
            svc.run_action(did, "execute-text-directive", _in=args)
    svc.run_action("s", "execute-text-directive", _in=["模拟", 0])
    svc._device_cache["s"].run_action.assert_called_once_with("execute-text-directive", _in=["模拟", 0])
    assert not svc._device_cache["l"].mock_calls
