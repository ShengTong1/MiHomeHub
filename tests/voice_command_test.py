# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
from unittest.mock import Mock, call

import pytest

from mihomehub.core.models import DeviceDetail, DeviceInfo, PropInfo
from mihomehub.core.service import MijiaService, ServiceError
from mihomehub.core.voice_command import CommandError, execute_command, parse_command


LIGHT = DeviceInfo("light", "桌面显示器挂灯", "xiaomi.light.bar2", "家", "卧室", True,
                   cloud_name="米家显示器挂灯2")
SPEAKER = DeviceInfo("s", "小爱音箱", "xiaomi.wifispeaker.l15a", "家", "卧室", True)
AC = DeviceInfo("ac", "空调", "test.aircondition.a", "家", "卧室", True)
AIR = DeviceInfo("air", "净化器", "xiaomi.airp.va5", "家", "卧室", True,
                 spec_type="urn:miot-spec-v2:device:air-purifier:1")
DEVICES = [SPEAKER, LIGHT, AC, AIR]


def fake_service():
    service = Mock()
    props = [
        PropInfo("brightness", "", "uint", True, True, (1, 100, 1)),
        PropInfo("color-temperature", "", "uint", True, True, (2700, 6500, 100)),
        PropInfo("color", "", "uint", True, True),
        PropInfo("target-temperature", "", "float", True, True, (16, 30, 0.5)),
        PropInfo("mode", "", "uint", True, True, value_list=[
            {"description": "Cool", "value": 4},
            {"description": "Auto", "value": 7},
            {"desc_zh_cn": "睡眠模式", "value": 9}]),
    ]
    service.device_detail.side_effect = lambda did: DeviceDetail(did, "", "", props, [])
    state = {"brightness": 60}
    service.write_prop.side_effect = lambda did, key, value: state.update({key: value})
    service.read_props.side_effect = lambda did, names: state
    return service


@pytest.mark.parametrize("text,on", [
    ("点亮挂灯", True), ("熄灭挂灯", False),
    ("关闭显示器挂灯", False), ("小爱同学，请帮我把卧室的挂灯关掉！", False),
    ("打开桌面显示器挂灯", True), ("开启米家显示器挂灯2", True),
    ("打开XIAOMI.LIGHT.BAR2", True), ("关掉bar2", False),
])
def test_power_and_aliases(text, on):
    service = fake_service()
    service.power_state.return_value = on
    msg, state = execute_command(parse_command(text, DEVICES), service)
    assert state is on and "已确认" in msg
    assert service.mock_calls == [call.set_power_state("light", on), call.power_state("light")]


@pytest.mark.parametrize("text,did,key,value", [
    ("将显示器挂灯亮度调整至20%", "light", "brightness", 20),
    ("挂灯亮度调整到百分之二十", "light", "brightness", 20),
    ("挂灯亮度调至一百％", "light", "brightness", 100),
    ("挂灯亮度调到百分之九", "light", "brightness", 9),
    ("挂灯亮度设为十一", "light", "brightness", 11),
    ("挂灯亮度设置成 20%", "light", "brightness", 20),
    ("挂灯亮度改成三十五%", "light", "brightness", 35),
    ("挂灯亮度调成百分之20", "light", "brightness", 20),
    ("挂灯亮度调高", "light", "brightness", 70),
    ("调低挂灯亮度", "light", "brightness", 50),
    ("把显示器挂灯调暗一点", "light", "brightness", 50),
    ("挂灯亮度调到８０％", "light", "brightness", 80),
    ("把挂灯调到30%", "light", "brightness", 30),
    ("挂灯色温调到4000K", "light", "color-temperature", 4000),
    ("挂灯调成蓝色", "light", "color", 255),
    ("挂灯颜色设为#FF00AA", "light", "color", 0xff00aa),
    ("空调调到26度", "ac", "target-temperature", 26),
    ("空调温度设为25.5℃", "ac", "target-temperature", 25.5),
    ("空调切换到制冷模式", "ac", "mode", 4),
    ("净化器模式设为自动", "air", "mode", 7),
    ("净化器睡眠模式", "air", "mode", 9),
])
def test_property(text, did, key, value):
    service = fake_service()
    msg, _ = execute_command(parse_command(text, DEVICES), service)
    assert "已确认" in msg
    service.write_prop.assert_called_once_with(did, key, value)
    service.run_action.assert_not_called()
    assert all(c.args[0] == did for c in service.mock_calls)


@pytest.mark.parametrize("text", [
    "关闭小爱音箱", "音量调到30", "播放音乐", "关闭不存在的挂灯", "打开", "打开挂灯然后关闭空调",
    "不要打开挂灯", "关掉客厅挂灯", "挂灯亮度调到101%", "挂灯调到30度", "净化器调到26度",
    "关闭挂灯？", "小爱同学，唤醒音箱", "打开挂灯并打开净化器", "打开空调制冷模式",
])
def test_unrecognized_or_invalid_never_dispatched(text):
    with pytest.raises(CommandError):
        parse_command(text, DEVICES)


def test_desktop_alias_for_cloud_product_name():
    device = replace(LIGHT, name="米家显示器挂灯2", cloud_name="")
    assert parse_command("关闭桌面显示器挂灯", [device]).device is device


def test_ambiguous_and_offline():
    other = replace(LIGHT, did="b", room_name="客厅", online=False)
    with pytest.raises(CommandError, match="多台"):
        parse_command("打开挂灯", [other, LIGHT])
    assert parse_command("打开挂灯", [other, LIGHT], room="卧室").device is LIGHT
    with pytest.raises(CommandError, match="离线"):
        parse_command("打开客厅挂灯", [other, LIGHT])
    with pytest.raises(CommandError, match="未找到"):
        parse_command("打开挂灯", DEVICES, home="公司")


@pytest.mark.parametrize("text", ["空调调到32度", "空调调到25.3度", "挂灯色温3001K", "净化器强力模式"])
def test_spec_limits(text):
    service = fake_service()
    with pytest.raises(CommandError):
        execute_command(parse_command(text, DEVICES), service)
    service.write_prop.assert_not_called()


def test_missing_reading_and_no_write_permission():
    service = fake_service()
    service.read_props.side_effect = lambda *_: {}
    with pytest.raises(CommandError, match="当前亮度"):
        execute_command(parse_command("挂灯亮度调低", DEVICES), service)
    service.device_detail("light").props[0].writable = False
    with pytest.raises(CommandError, match="写权限"):
        execute_command(parse_command("挂灯亮度调到90%", DEVICES), service)
    service.write_prop.assert_not_called()


@pytest.mark.parametrize("first", [True, None])
def test_delayed_power_confirmation_only_retries_read(first):
    service = fake_service()
    service.power_state.side_effect = [first, False]
    msg, state = execute_command(parse_command("关闭挂灯", DEVICES), service)
    assert "已确认" in msg and state is False
    assert service.mock_calls == [
        call.set_power_state("light", False), call.power_state("light"), call.power_state("light")]


def test_gateway_acceptance_is_not_confirmation():
    service = fake_service()
    cmd = parse_command("关闭挂灯", DEVICES)
    service.power_state.return_value = True
    assert "尚未确认" in execute_command(cmd, service)[0]
    service.power_state.side_effect = TimeoutError()
    assert "尚未确认" in execute_command(cmd, service)[0]
    service.set_power_state.side_effect = ServiceError("权限不足")
    with pytest.raises(ServiceError, match="权限不足"):
        execute_command(cmd, service)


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
    with pytest.raises(CommandError, match="音箱"):
        parse_command("关闭灯", [replace(SPEAKER, name="灯", model=model, spec_type=spec)])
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


def test_literal_name_wins_over_synthetic_alias_and_room_conflict_is_rejected():
    product = replace(LIGHT, did="b", name="显示器挂灯2", room_name="客厅")
    assert parse_command("打开桌面显示器挂灯", [LIGHT, product], room="客厅").device is LIGHT
    literal = replace(LIGHT, name="客厅显示器挂灯2")
    with pytest.raises(CommandError, match="多台"):
        parse_command("关闭客厅显示器挂灯2", [literal, product], room="卧室")


@pytest.mark.parametrize("bounds", [(1, 100, 0.5), (1, float("nan"), 1), (-1, 0, 1)])
def test_invalid_brightness_spec_never_writes(bounds):
    service = fake_service()
    service.device_detail("light").props[0].range = bounds
    with pytest.raises(CommandError):
        execute_command(parse_command("挂灯亮度50%", DEVICES), service)
    service.write_prop.assert_not_called()


def test_boolean_is_not_numeric_readback():
    service = fake_service()
    service.read_props.side_effect = lambda *_: {"brightness": True}
    msg, _ = execute_command(parse_command("挂灯亮度1%", DEVICES), service)
    assert "尚未确认" in msg


def test_multiple_light_channels_do_not_guess_brightness():
    service = fake_service()
    props = service.device_detail("light").props
    props.append(replace(props[0], name="brightness-2"))
    with pytest.raises(CommandError):
        execute_command(parse_command("挂灯亮度50%", DEVICES), service)
    service.write_prop.assert_not_called()


def test_only_explicit_text_directive_reaches_mock_wifi_speaker():
    svc = object.__new__(MijiaService)
    svc._device_index = {"s": (SPEAKER.model, "spec", "小爱"), "l": (LIGHT.model, "spec", "灯")}
    svc._device_cache = {"s": Mock(), "l": Mock()}
    for did, args in (("l", ["模拟", 0]), ("s", ["模拟", 1]), ("s", ["模拟"]), ("s", None)):
        with pytest.raises(ServiceError):
            svc.run_action(did, "execute-text-directive", _in=args)
    svc.run_action("s", "execute-text-directive", _in=["模拟", 0])
    svc._device_cache["s"].run_action.assert_called_once_with("execute-text-directive", _in=["模拟", 0])
    assert not svc._device_cache["l"].mock_calls
