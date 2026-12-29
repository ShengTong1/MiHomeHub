# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""英文商品名 → 中文商品名。

米家云端对国际区账号下发的是英文产品名（"Mijia Smart Air Purifier 5 Pro"），
米家 APP 因为自带产品库才显示中文。桌面端没有那份产品库，这里维护一张
常见产品名词表做等价替换：

* 只替换开头命中的产品名词组，型号数字和 Pro / Max / 二代 之类的后缀原样保留；
* 词表没覆盖的名字一律原样返回，绝不逐词硬翻，避免把用户自己起的英文名翻坏；
* 品牌前缀单独处理，Mijia → 米家、Xiaomi → 小米。

词表按"长的放前面"排序，否则 "Air Purifier" 会先吃掉
"Smart Air Purifier" 的前半段。
"""

from __future__ import annotations

import re

# 品牌前缀（大小写不敏感，必须跟空格或结尾）
_BRANDS: tuple[tuple[str, str], ...] = (
    ("mijia smart", "米家智能"),
    ("mijia", "米家"),
    ("xiaomi", "小米"),
    ("redmi", "红米"),
    ("yeelight", "易来"),
    ("aqara", "绿米"),
    ("smartmi", "智米"),
    ("viomi", "云米"),
    ("roborock", "石头"),
    ("dreame", "追觅"),
    ("chunmi", "纯米"),
    ("huami", "华米"),
    ("70mai", "70迈"),
    ("mi", "小米"),
)

# 产品名词组：英文（小写） → 中文。顺序敏感，长词在前。
_PRODUCTS: tuple[tuple[str, str], ...] = (
    ("computer monitor light bar", "显示器挂灯"),
    ("monitor light bar", "显示器挂灯"),
    ("smart temperature and humidity monitor", "智能温湿度计"),
    ("temperature and humidity monitor", "温湿度计"),
    ("temperature humidity sensor", "温湿度传感器"),
    ("smart air purifier", "智能空气净化器"),
    ("air purifier", "空气净化器"),
    ("air quality monitor", "空气质量检测仪"),
    ("smart speaker", "智能音箱"),
    ("ai speaker", "智能音箱"),
    ("smart display", "智能屏"),
    ("robot vacuum", "扫地机器人"),
    ("vacuum cleaner", "吸尘器"),
    ("smart camera", "智能摄像头"),
    ("security camera", "摄像头"),
    ("video doorbell", "可视门铃"),
    ("smart door lock", "智能门锁"),
    ("door lock", "门锁"),
    ("smart curtain", "智能窗帘"),
    ("curtain motor", "窗帘电机"),
    ("smart plug", "智能插座"),
    ("power strip", "插排"),
    ("smart switch", "智能开关"),
    ("smart bulb", "智能灯泡"),
    ("light bulb", "灯泡"),
    ("ceiling light", "吸顶灯"),
    ("desk lamp", "台灯"),
    ("table lamp", "台灯"),
    ("floor lamp", "落地灯"),
    ("light bar", "挂灯"),
    ("smart kettle", "智能电水壶"),
    ("electric kettle", "电水壶"),
    ("water purifier", "净水器"),
    ("water heater", "热水器"),
    ("air conditioner", "空调"),
    ("air fryer", "空气炸锅"),
    ("rice cooker", "电饭煲"),
    ("induction cooker", "电磁炉"),
    ("smart humidifier", "智能加湿器"),
    ("humidifier", "加湿器"),
    ("dehumidifier", "除湿机"),
    ("electric fan", "电风扇"),
    ("standing fan", "落地扇"),
    ("air circulator", "循环扇"),
    ("heater", "取暖器"),
    ("washing machine", "洗衣机"),
    ("dryer", "烘干机"),
    ("dishwasher", "洗碗机"),
    ("refrigerator", "冰箱"),
    ("smart toilet", "智能马桶"),
    ("toilet seat", "马桶盖"),
    ("pet feeder", "宠物喂食器"),
    ("cat litter box", "猫砂盆"),
    ("smart band", "智能手环"),
    ("smart watch", "智能手表"),
    ("mesh system", "子母路由"),
    ("router", "路由器"),
    ("projector", "投影仪"),
    ("printer", "打印机"),
    ("massage gun", "筋膜枪"),
    ("electric toothbrush", "电动牙刷"),
    ("smart scale", "智能体重秤"),
    ("blood pressure monitor", "血压计"),
    ("television", "电视"),
    ("smart tv", "智能电视"),
)

# 型号尾巴里常见的英文代次写法
_GEN_RE = re.compile(r"\(\s*(\d+)(?:st|nd|rd|th)\s+gen(?:eration)?\s*\)", re.IGNORECASE)
_SPACE_BETWEEN_CJK_AND_DIGIT = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[0-9A-Za-z（(])")

# 云端已经把品牌写成中文、产品名还是英文的情况（"米家 Computer Monitor Light Bar 2"）
_ZH_BRANDS = ("米家", "小米", "红米", "易来", "绿米", "智米", "云米", "石头", "追觅", "纯米", "华米")


def _match_brand(text: str) -> tuple[str, str]:
    """拆出品牌前缀，返回 (中文品牌, 余下名称)。"""
    lowered = text.lower()
    for en, zh in _BRANDS:
        if lowered == en:
            return zh, ""
        if lowered.startswith(en + " "):
            return zh, text[len(en) :].strip()
    return "", text


def translate_product_name(name: str) -> str:
    """把英文商品名换成中文；认不出来就原样返回。"""
    if not name:
        return name
    stripped = name.strip()
    brand = ""
    rest = stripped
    for zh in _ZH_BRANDS:
        if stripped.startswith(zh):
            brand, rest = zh, stripped[len(zh) :].strip()
            break
    else:
        brand, rest = _match_brand(stripped)
    if not rest:
        return name
    if any("\u4e00" <= ch <= "\u9fff" for ch in rest):
        return name  # 产品名已经是中文，不动

    lowered = rest.lower()

    product_zh = ""
    tail = ""
    for en, zh in _PRODUCTS:
        if lowered == en:
            product_zh, tail = zh, ""
            break
        if lowered.startswith(en + " ") or lowered.startswith(en + "("):
            product_zh, tail = zh, rest[len(en) :].strip()
            break
    if not product_zh:
        return name

    tail = _GEN_RE.sub(lambda m: f"（第{m.group(1)}代）", tail)
    tail = tail.replace("(", "（").replace(")", "）")
    tail = _SPACE_BETWEEN_CJK_AND_DIGIT.sub("", f"{product_zh} {tail}".strip())
    return f"{brand}{tail}" if brand else tail
