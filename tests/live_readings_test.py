# SPDX-License-Identifier: GPL-3.0-or-later
"""只用模拟 MIoT 返回，不连接真实设备。"""
import time
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import pytest

from mihomehub.core import cache
from mihomehub.core.models import DeviceInfo
from mihomehub.core.service import (
    MijiaService, format_metric, format_metrics_text, metric_number, _attach_units,
)


def prop(name, siid, piid, **extra):
    return dict(name=name, rw="r", method=dict(siid=siid, piid=piid), **extra)


def service(*props):
    svc = object.__new__(MijiaService)
    svc._specs_for = lambda devices: {d: {"properties": props} for d in devices}
    svc._api = Mock()
    return svc


@pytest.mark.parametrize("bad", [None, False, "", "unknown", "NaN", float("inf"), -1, 0, "0"])
def test_unknown_hcho(bad):
    assert format_metrics_text({"hcho-density": bad}) == "甲醛 —"


def test_actual_precision_and_valid_zero():
    assert format_metric("hcho-density", 0.026) == "0.026mg/m³"
    assert format_metric("temperature", 0) == "0.0°C"
    assert format_metric("pm2.5-density", 0) == "0μg/m³"
    assert format_metric("co2-density", 0) == "—"
    assert format_metric("temperature", 79) == "79.0°C"
    assert format_metric("humidity", 101) == "—"


def test_step_is_not_scale_and_units_are_matched_by_instance():
    hcho = prop("hcho-density", 7, 3, range=[0, 500, 1])
    raw = {"services": [{"iid": 7, "properties": [
        {"iid": 6, "unit": "mg/m3"}, {"iid": 3, "unit": "μg/m3"}]}]}
    with patch("mihomehub.core.diagnostics.fetch_public_spec", return_value=(raw, "ok")):
        _attach_units({"properties": [hcho]}, "mock")
    assert metric_number("hcho-density", 26, hcho) == 0.026
    assert metric_number("temperature", 25, {"range": [-30, 100, 0.1]}) == 25
    assert metric_number("temperature", 245, {"scale": 0.1}) == 24.5
    assert metric_number("temperature", 77, {"unit": "fahrenheit"}) == 25
    assert metric_number("brightness", 128, {"range": [1, 255, 1]}) == pytest.approx(50.196, abs=.001)
    assert metric_number("co2-density", 400, {"unit": "mg/m3"}) is None


def test_partial_reply_failures_and_expiry():
    svc = service(prop("hcho-density", 3, 6, range=[0, .5, .001]),
                  prop("pm2.5-density", 3, 4))
    row = dict(did="a", code=0, siid=3, piid=6, value=.026)
    for bad in [dict(row, did="b"), dict(row, code=-1), dict(row, value=2),
                dict(row, updateTime=time.time()-7200), dict(row, siid=4), None]:
        svc._api.get_devices_prop.return_value = [bad, dict(row, piid=4, value=0)]
        assert svc.read_metrics(["a"])["a"] == "PM2.5 0μg/m³ · 甲醛 —"
    svc._api.get_devices_prop.side_effect = TimeoutError()
    assert svc.read_metrics(["a"])["a"] == "PM2.5 — · 甲醛 —"


def test_alias_and_shared_address_fan_out():
    svc = service(prop("humidity", 2, 1))
    svc._api.get_devices_prop.return_value = [dict(did="a", code=0, siid=2, piid=1, value=19)]
    climate = {}
    text = svc.read_metrics(["a", "a.s2"], {"a": ["humidity"]}, climate)
    assert text["a"] == text["a.s2"] == "湿度 19%"
    assert climate["a"]["relative-humidity"] == 19
    assert len(svc._api.get_devices_prop.call_args.args[0]) == 1


def test_disk_snapshot_never_restores_live_values():
    with TemporaryDirectory() as root, patch.dict("os.environ", {"MIJIADECK_DATA_DIR": root}):
        check_snapshot()


def check_snapshot():
    device = DeviceInfo("a", "测试", "m", "h", "r", True)
    cache.save([device], {"a": True}, {"a": "旧值"})
    devices, power, metrics = cache.load()
    assert devices[0].online is None and not power and not metrics
    assert device.online is True
    with patch("mihomehub.core.cache.time.time", return_value=time.time()+86401):
        assert cache.load() is None
