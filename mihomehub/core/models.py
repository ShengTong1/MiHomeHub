# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""界面层专用的数据模型。

刻意与 mijiaAPI 的原始 dict / 对象结构解耦：上游返回格式变化时只需调整
core.service 适配层，界面层永远只依赖这里的稳定类型。
"""

import re
from dataclasses import dataclass, field

from mihomehub.core.product_names_zh import translate_product_name

# 产品页抓到的官方商品名里，路由器这类会把品牌写成拉丁字母前缀
# （"Xiaomi路由器AX3000T"），混在中文列表里很刺眼。只把紧贴中文的
# 品牌前缀换成中文，用户自己起的英文名不受影响。
_BRAND_PREFIX = (
    (re.compile(r"^Xiaomi(?=\s*[\u4e00-\u9fff])"), "小米"),
    (re.compile(r"^Xiaomi\s+"), "小米 "),
    (re.compile(r"^(?:Mijia|MIJIA)(?=\s*[\u4e00-\u9fff])"), "米家"),
    (re.compile(r"^(?:Mijia|MIJIA)\s+"), "米家 "),
)

# 部分品类的云端名是出厂代号（Xiaomi_FA8A、rn07_minet_9330 等），
# 产品页也没有中文商品名。按型号前缀给一个稳定的中文展示名，
# 避免主界面出现整排英文代号；用户自己改过名时仍以用户名为准。
_MODEL_ZH = {
    "xiaomi.router.rd03v2": "小米路由器 AX3000T",
    "xiaomi.router.rn07": "小米路由器 AX3000E",
    "xiaomi.wifispeaker.l15a": "小米 AI 音箱",
}


def model_display_name(model: str, name: str) -> str:
    """型号兜底中文名；只用于云端名仍不含中文的设备。"""
    if contains_cjk(name):
        return name
    key = (model or "").lower()
    if key in _MODEL_ZH:
        return _MODEL_ZH[key]
    if "router" in key:
        return "小米路由器"
    if "wifispeaker" in key or "speaker" in key:
        return "小米 AI 音箱"
    return name


def humanize_device_name(name: str, model: str = "") -> str:
    """把官方商品名里的英文换成中文，其余原样返回。

    先按产品名词表整体翻译（米家国际区下发的是 "Mijia Smart Air
    Purifier 5 Pro" 这类纯英文名），词表没覆盖的再退回到只换品牌前缀。
    """
    if not name:
        return name
    translated = translate_product_name(name)
    if translated != name:
        return model_display_name(model, translated)
    for pattern, repl in _BRAND_PREFIX:
        new = pattern.sub(repl, name, count=1)
        if new != name:
            return model_display_name(model, new)
    return model_display_name(model, name)


def contains_cjk(text: str) -> bool:
    """是否含中文（用于在多个候选名里挑可读的展示名）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def display_name_from(*candidates: str) -> str:
    """从若干名称候选里挑展示名：优先含中文的，否则取第一个非空。"""
    normalized = [humanize_device_name(c) for c in candidates if c]
    for name in normalized:
        if contains_cjk(name):
            return name
    return normalized[0] if normalized else ""


@dataclass
class DeviceInfo:
    """设备列表条目，只保留界面展示需要的最小字段集。

    spec_type 是云端下发的设备规格 URN（可能为空：手表、第三方牙刷
    等无公开规格的设备），上游 5.x 按它拉取设备规格，取代旧版的 model。
    """

    did: str
    name: str
    model: str
    home_name: str
    room_name: str
    online: bool | None
    spec_type: str = ""
    switch_channels: list[str] = field(default_factory=list)
    light_features: list[str] = field(default_factory=list)
    metric_features: list[str] | None = None  # None=unverified; []=no supported readout
    firmware: str = ''  # Optional list metadata; never probe device properties for diagnostics.
    # 云端原始名称：用户自定义名称覆盖 name 后，恢复默认时从这里取值（与 MiHome-Windows 对齐）
    cloud_name: str = ''

    def __post_init__(self) -> None:
        self.name = humanize_device_name(self.name, self.model)


@dataclass
class PropInfo:
    """单个属性的元数据，控件工厂据此决定生成哪种控件。

    range 来自米家 spec 的 valueRange；value_list 为枚举选项，
    每项含 value/description，可能附带 desc_zh_cn 中文描述。
    """

    name: str
    desc: str
    type: str  # bool / int / uint / float / string
    readable: bool
    writable: bool
    range: tuple | None = None  # (min, max, step)
    value_list: list | None = None


@dataclass
class ActionInfo:
    name: str
    desc: str


@dataclass
class DeviceDetail:
    """点击某台设备后加载的控制面板所需全部信息。"""

    did: str
    name: str
    model: str
    props: list[PropInfo]
    actions: list[ActionInfo]


def speaker_identity(model: str, spec_type: str) -> bool:
    """按不可编辑的型号和设备类型隔离音箱，包括第三方与分路设备。"""
    return "speaker" in (model or "").lower() or "speaker" in (spec_type or "").lower()


def is_speaker(device: DeviceInfo) -> bool:
    return speaker_identity(getattr(device, "model", ""), getattr(device, "spec_type", ""))


def online_speakers(devices):
    return [d for d in devices if d.online and "wifispeaker" in (d.model or "").lower()]
