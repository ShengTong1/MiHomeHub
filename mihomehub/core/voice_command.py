# SPDX-License-Identifier: GPL-3.0-or-later
"""本机解析单设备指令。仅执行白名单属性，绝不把原始文本发往服务。"""
from dataclasses import dataclass
from math import isclose, isfinite
import re
import unicodedata

from .device_controls import device_kinds, is_light, light_controls, supports_card_power
from .models import DeviceInfo, is_speaker


class CommandError(ValueError):
    """可直接向用户展示的拒绝原因。"""


@dataclass(frozen=True)
class Command:
    device: DeviceInfo
    kind: str
    value: bool | str | float
    relative: bool = False


_COLORS = {"红": 0xff0000, "绿": 0x00ff00, "蓝": 0x0000ff, "白": 0xffffff,
           "黄": 0xffff00, "紫": 0x800080, "橙": 0xffa500, "粉": 0xffc0cb,
           "青": 0x00ffff}
_MODES = {
    "自动": ("auto", "automatic"), "睡眠": ("sleep", "silent", "静音"),
    "最爱": ("favorite", "favourite", "收藏"), "手动": ("manual",),
    "制冷": ("cool", "cooling"), "制热": ("heat", "heating"),
    "除湿": ("dry", "dehumidify"), "送风": ("fan", "fanonly", "通风"),
    "节能": ("eco",), "强力": ("turbo", "strong"),
}
_AC = {"air-conditioner", "aircondition", "airconditioner"}
_PURIFIER = {"air-purifier", "airpurifier", "purifier", "airp"}
_SET = r"(?:调整至|调整到|调节至|调至|调节到|设置为|设置成|切换到|切换为|调为|调到|调成|设成|设为|设到|改成|换成|切到|设置|调)?"
_ON = ("打开", "开启", "点亮", "开亮", "开一下", "启动", "开")
_OFF = ("关闭", "熄灭", "关掉", "关上", "关一下", "关")


def _key(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).casefold()


def _normalize_brightness(t):
    # 仅转换亮度值，保留设备名、房间名中的数字。
    match = re.fullmatch(r"(.+?亮度" + _SET + r")(百分之)?([零一二三四五六七八九十百两]+|[0-9]+)(%)?", t)
    if not match:
        return t
    prefix, percent, number, unit = match.groups()
    if not number.isascii():
        digits = "零一二三四五六七八九"
        number = number.replace("两", "二")
        if number == "一百":
            number = "100"
        elif re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?", number):
            tens, ones = number.split("十")
            number = str(10 * digits.index(tens or "一") + digits.index(ones or "零"))
        elif len(number) == 1 and number in digits:
            number = str(digits.index(number))
        else:
            raise CommandError("亮度请使用 1% 到 100%")
    return prefix + number + ("%" if percent or unit else "")


def _intent(t):
    # 全句匹配，不能把未理解的前后文当成可忽略的修饰语。
    for verb in (*_ON, *_OFF):
        if t.startswith(verb) and not (verb == "开" and t.startswith("开关")):
            return t[len(verb):], "power", verb in _ON, False
        if len(verb) > 1 and t.endswith(verb):
            return t[:-len(verb)], "power", verb in _ON, False
    m = re.fullmatch(r"(.+?)的?(亮度|色温|温度)" + _SET + r"(\d{1,5}(?:\.\d)?)(%|k|度|°c)?", t)
    if m:
        target, label, num, unit = m.groups()
        kind = {"亮度": "brightness", "色温": "temperature", "温度": "target"}[label]
        if unit and unit not in {"brightness": ("%",), "temperature": ("k", "度"),
                                "target": ("度", "°c")}[kind]:
            raise CommandError("请检查数值单位")
        return target, kind, float(num), False
    m = re.fullmatch(r"(.+?)的?" + _SET + r"(\d{1,5}(?:\.\d)?)(%|k|度|°c)", t)
    if m:
        return m[1], {"%": "brightness", "k": "temperature"}.get(m[3], "target"), float(m[2]), False
    adjust = r"(调高|调低|提高|降低|增加|减少|调亮|调暗|亮|暗)"
    m = re.fullmatch(r"(.+?)的?(?:亮度)?" + adjust + r"(?:一点|一些|(\d{1,3})%)?", t)
    if not m:
        prefix = re.fullmatch(adjust + r"(.+?)的?亮度", t)
        if prefix:
            return prefix[2], "brightness", 10 if prefix[1] in ("调高", "提高", "增加", "调亮", "亮") else -10, True
    elif "亮度" in t or m[2] in ("调亮", "调暗", "亮", "暗"):
        sign = 1 if m[2] in ("调高", "提高", "增加", "调亮", "亮") else -1
        return m[1], "brightness", sign * int(m[3] or 10), True
    m = re.fullmatch(r"(.+?)的?(?:颜色)?" + _SET + r"([红绿蓝白黄紫橙粉青]色|#[a-f0-9]{6})", t)
    if m:
        return m[1], "color", m[2], False
    modes = "|".join([*_MODES, "静音", "通风", "收藏"])
    m = re.fullmatch(r"(.+?)的?(?:模式)?" + _SET + f"({modes})(?:模式)?", t)
    if m:
        return m[1], "mode", m[2], False
    raise CommandError("暂不支持这条指令，请试试“关闭显示器挂灯”")


def _match(target, d):
    names = {_key(d.name), _key(d.cloud_name), _key(d.model)} - {""}
    # 用户填写的完整名称优先于产品别名，别名不能抢占另一台设备的名称。
    if target in names:
        return 5
    alias = "桌面显示器挂灯" if is_light(d) and any("显示器挂灯" in n for n in names) else None
    room = _key(d.room_name)
    home = _key(d.home_name)
    score = 0
    for prefix in (home + room, room, home, ""):
        if not target.startswith(prefix):
            continue
        part = target[len(prefix):].removeprefix("的") if prefix else target
        if not part:
            continue
        if part in names:
            return 5
        if part == alias:
            score = max(score, 4)
        if any(part in name for name in names if name != _key(d.model)) or (
                len(part) >= 3 and part in _key(d.model)):
            score = max(score, 3 if prefix else 1)
    return score


def parse_command(text, devices, *, home=None, room=None):
    t = _key(text).rstrip("。!！")
    t = re.sub(r"^(?:(?:小爱同学|小爱|请|帮我|帮忙|麻烦|把|将|给)[,，]*)+", "", t)
    if len(t) > 100 or re.search(r"[，,。;；?？]|不要|别|然后|并且|同时|能否|是否", t):
        raise CommandError("请一次输入一条明确的设备指令")
    target, kind, value, relative = _intent(_normalize_brightness(t))
    if not target or target in {"全部", "所有", "全屋"}:
        raise CommandError("请指定设备名称")
    scores = [(d, _match(target, d)) for d in devices if not home or home == d.home_name]
    best = max((score for _, score in scores), default=0)
    if not best:
        raise CommandError("未找到设备，请检查名称或当前家庭")
    matches = [d for d, score in scores if score == best]
    # 完整名称与另一台的“房间 + 名称”冲突时，不可由当前标签静默改写目标。
    explicit = any(_key(d.room_name) and target.startswith(_key(d.room_name)) for d in matches)
    if len(matches) > 1 and room and not explicit:
        matches = [d for d in matches if d.room_name == room] or matches
    if len(matches) != 1:
        choices = "、".join(f"{d.room_name}{d.name}" for d in matches[:3])
        raise CommandError(f"匹配多台，请指定房间或完整名称（{choices}）")
    d = matches[0]
    if is_speaker(d):
        raise CommandError("本地模式不控制实体音箱")
    if d.online is not True:
        raise CommandError(f"{d.name}离线或状态未知")
    kinds = device_kinds(d)
    allowed = {"power": supports_card_power(d), "target": bool(kinds & _AC),
               "mode": bool(kinds & (_AC | _PURIFIER))}
    if not allowed.get(kind, is_light(d)):
        raise CommandError(f"{d.name}不支持此操作")
    if kind == "brightness" and not 0 < abs(value) <= 100:
        raise CommandError("亮度请使用 1% 到 100%")
    return Command(d, kind, value, relative)


def _mode_value(prop, label):
    aliases = next({name, *values} for name, values in _MODES.items()
                   if label in (name, *values))
    options = [item["value"] for item in prop.value_list or []
               if any(_key(item.get(key)).removesuffix("模式") in aliases
                      for key in ("desc_zh_cn", "description"))]
    if len(options) != 1:
        raise CommandError("设备没有唯一匹配的模式")
    return options[0]


def _numeric_value(cmd, prop, service):
    if not prop.range or len(prop.range) < 2 or prop.type not in ("uint", "int", "float"):
        raise CommandError("设备未提供可用的调节范围")
    low, high, *steps = prop.range
    step = steps[0] if steps else 1
    if (any(type(x) not in (int, float) or not isfinite(x) for x in (low, high, step))
            or step <= 0 or low >= high or (cmd.kind == "brightness" and high <= 0)
            or (prop.type != "float" and any(int(x) != x for x in (low, high, step)))):
        raise CommandError("设备调节范围无效")
    value = cmd.value
    if cmd.kind == "brightness":
        if cmd.relative:
            current = service.read_props(cmd.device.did, [prop.name]).get(prop.name) if prop.readable else None
            if type(current) not in (int, float) or not isfinite(current) or not low <= current <= high:
                raise CommandError("无法确认当前亮度，请直接指定百分比")
            value = current + value * high / 100
        else:
            value = value * high / 100
        value = min(high, max(low, low + round((value - low) / step) * step))
    if not low <= value <= high or not isclose((value-low)/step, round((value-low)/step), abs_tol=1e-7):
        raise CommandError(f"可调范围 {low}–{high}，步长 {step}")
    return float(value) if prop.type == "float" else int(value)


def execute_command(cmd, service):
    """在工作线程执行并回读。网关接收不能当作设备已经切换。"""
    d, kind = cmd.device, cmd.kind
    if is_speaker(d) or d.online is not True:
        raise CommandError("该设备不可控制")
    if kind == "power":
        service.set_power_state(d.did, cmd.value)
        label = "开启" if cmd.value else "关闭"
        expected = cmd.value

        def read():
            return service.power_state(d.did)
    else:
        detail = service.device_detail(d.did)
        if kind in ("mode", "target"):
            key = "mode" if kind == "mode" else "target-temperature"
            props = [p for p in detail.props if p.writable
                     and re.sub(r"(?:-[0-9]+)+$", "", p.name.replace("_", "-")) == key]
            prop = props[0] if len(props) == 1 else None
        else:
            prop = light_controls(detail.props).get(kind)
        if not prop:
            raise CommandError(f"{d.name}不支持该参数或没有写权限")
        if kind == "mode":
            expected = _mode_value(prop, cmd.value)
            label = f"{cmd.value}模式"
        elif kind == "color":
            expected = int(cmd.value[1:], 16) if cmd.value.startswith("#") else _COLORS[cmd.value[0]]
            label = cmd.value
        else:
            expected = _numeric_value(cmd, prop, service)
            if kind == "brightness":
                label = f"亮度 {expected / prop.range[1]:.0%}"
            elif kind == "temperature":
                label = f"色温 {expected:g} K"
            else:
                label = f"目标温度 {expected:g} ℃"
        service.write_prop(d.did, prop.name, expected)

        def read():
            return service.read_props(d.did, [prop.name]).get(prop.name) if prop.readable else None
    try:
        actual = read()
        # 网关刚接受开关写入时可能仍回旧状态。仅补读一次，绝不重发控制。
        if kind == "power" and actual is not expected and d.online is True:
            actual = read()
    except Exception:
        actual = None
    if actual == expected and (type(actual) is bool) == (kind == "power"):
        return f"已确认「{d.name}」{label}", actual if kind == "power" else None
    return f"已提交「{d.name}」{label}，状态尚未确认", None
