# SPDX-License-Identifier: GPL-3.0-or-later
# MiHome-Windows: 米家设备的 Windows 桌面控制端
# Copyright (C) 2026 MiHome-Windows contributors
"""MIoT 属性/动作名 → 中文兜底表。

上游 5.x 起中文描述取自 miot-spec.org 的 comment 字段，部分品类
（音箱、温湿度计等）官方数据缺该字段，界面会退化成纯英文。这里按
属性/动作短名兜底补全：表的属性部分来自 4.x 时代 home.miot-spec.com
已验证的中文翻译（当时按型号抓取时逐条提取），动作部分是标准 SI
动作的直译。匹配与设备型号无关，同名标准属性在所有设备上共用翻译。

匹配两级：先精确匹配（如 on-2 是"按键"，与 on"开关"语义不同，
必须分开），未命中再去掉尾部数字后缀重试（如 on-10 → on）。
"""

import re

# 属性短名 -> 中文；键含数字后缀的是历史去重名，语义可能与基名不同
PROPERTY_ZH: dict[str, str] = {
    "volume": "音量",
    "mute-2": "静音",
    "mute-4": "静音",
    "playing-state": "播放状态",
    "text-content": "文本内容",
    "silent-execution": "指令静默执行",
    "sleep-mode": "睡眠模式",
    "audio-id": "音频ID",
    "download-speed": "下载速度",
    "upload-speed": "上传速度",
    "connected-device-number": "连接设备数",
    "network-connection-type": "上网方式",
    "ip-address": "IP地址",
    "status": "工作状态",
    "fault": "故障",
    "ppp-username": "拨号上网用户名",
    "ppp-encrypted-password": "拨号上网加密密码",
    "static-ip-address": "静态IP上网IP地址",
    "subnet-mask": "子网掩码",
    "gateway-ip-address": "网关IP地址",
    "dns-ip-address": "DNS服务地址",
    "dns-auto-mode": "DNS自动配置",
    "access-mode": "接入方式",
    "rssi": "信号强度",
    "wifi-band-combine": "WiFi双频合一",
    "online-time": "在线时长",
    "wifi-ssid-3": "WiFi网络名称",
    "wifi-encrypted-password-3": "WiFi网络加密密码",
    "on-3": "开关",
    "wifi-ssid-hidden": "隐藏WiFi",
    "encrypted-strength-3": "加密强度",
    "signal-strength-3": "发射信号强度",
    "wifi-channel-3": "WiFi网络信道",
    "wifi-bandwidth-3": "WiFi信道带宽",
    "on-4": "开关",
    "wifi-ssid-4": "WiFi网络名称",
    "wifi-encrypted-password-4": "WiFi网络加密密码",
    "encrypted-strength-4": "加密强度",
    "signal-strength-4": "发射信号强度",
    "wifi-channel-4": "WiFi网络信道",
    "wifi-bandwidth-4": "WiFi信道带宽",
    "speed-control": "限速控制",
    "max-upload-speed": "最大上传速度",
    "max-download-speed": "最大下载速度",
    "on-5": "开关",
    "mode": "模式",
    "brightness": "亮度",
    "color": "颜色",
    "color-temperature": "色温",
    "flow": "流光功能",
    "saturability": "饱和度",
    "on": "开关",
    "switch": "开关",
    "plug": "插座",
    "light": "灯光",
    "default-power-on-state": "默认上电状态",
    "save-state": "恢复断电前灯光",
    "delay-time": "延时时间",
    "delay-off-countdown": "延时关灯倒计时",
    "delay-off-enable": "延时关灯功能开关",
    "kid-mode": "儿童模式控制开关",
    "double-click-enable": "自定义双击功能开关",
    "double-click": "定义双击触发的功能",
    "scene-mode": "切换灯上的模式",
    "pomodoro-enable": "专注模式开关",
    "work-minutes": "专注模式的工作时间",
    "break-minutes": "专注模式休息时间",
    "work-countdown-sec": "工作结束倒计时",
    "break-countdown-sec": "休息时间倒计时",
    "mode-one-bright": "模式1的亮度",
    "mode-one-ct": "模式1的色温",
    "mode-two-bright": "模式2亮度",
    "mode-two-ct": "模式2的色温",
    "mode-three-bright": "模式3的亮度",
    "mode-three-ct": "模式3的色温",
    "mode-four-bright": "模式4的亮度",
    "mode-four-ct": "模式4的色温",
    "double-click-mode": "双击启动的模式",
    "eco": "背光开关",
    "off-delay": "点动功能",
    "toggle": "切换",
    "temperature": "温度",
    "air-quality": "空气质量",
    "pm2.5-density": "PM2.5",
    "pm10-density": "PM10 浓度",
    "pm1": "PM1 浓度",
    "pm25-density": "PM2.5",
    "co2-density": "二氧化碳",
    "tvoc-density": "TVOC",
    "illumination": "光照度",
    "filter-life-level": "滤芯剩余",
    "filter-used-time": "滤芯已用时长",
    "filter-max-time": "滤芯总时长",
    "favorite-speed": "收藏风速",
    "fan-level": "风速档位",
    "aqi": "AQI",
    "hcho-density": "甲醛",
    "formaldehyde": "甲醛",
    "battery-level": "电量",
    "relative-humidity": "湿度",
    "humidity": "湿度",
    "on-2": "按键",
    "on-10": "开关",
    "version": "设备版本号",
    "mode-2": "模式",
    "anti-flicker": "防闪烁模式",
    "wiring-method": "接线方式",
    "mode-3": "模式",
    "mode-4": "模式",
    "mode-5": "模式",
    "power-consumption": "功耗参数",
    "electric-power": "电功率",
    "power-consumption-accumulation-way": "耗电量使用累加形式",
    "on-7": "开关",
}

# 动作短名 -> 中文
ACTION_ZH: dict[str, str] = {
    "play": "播放",
    "pause": "暂停",
    "next": "下一首",
    "previous": "上一首",
    "play-text": "朗读文本",
    "play-music": "播放音乐",
    "play-radio": "播放电台",
    "execute-text-directive": "执行文本指令",
    "stop-alarm": "停止闹钟",
    "wake-up": "唤醒",
    "toggle": "切换",
    "turn-on": "开启",
    "turn-off": "关闭",
    "reboot": "重启",
    "set-default": "恢复默认",
    "apply-scene": "应用场景",
    "bright-circle": "亮度循环",
    "bright-increase": "调高亮度",
    "bright-decrease": "调低亮度",
    "bright-on-circle": "亮度循环开关",
    "ct-circle": "色温循环",
    "ct-increase": "调高色温",
    "ct-decrease": "调低色温",
    "ct-on-circle": "色温循环开关",
    "delay-off": "延时关灯",
    "fan-speed-up": "风速调高",
    "fan-speed-down": "风速调低",
    "temperature-up": "温度调高",
    "temperature-down": "温度调低",
}



# ---------------------------------------------------------------------------
# 枚举值中文：米家规格里的 value-list description 大量是纯英文（电视画报、
# 音箱模式、净化器故障等），逐条落到这里，界面任何位置都不会再露英文。
VALUE_ZH: dict[str, str] = {
    # 空气质量 / 故障 / 状态
    "Excellent": "优", "Good": "良", "Moderate": "中", "Poor": "差",
    "Hazardous": "严重污染", "Heavy Pollution": "重度污染",
    "Abnormal": "异常", "Normal": "正常", "Busy": "忙碌", "Idle": "空闲",
    "No Faults": "无故障", "Motor Error": "电机故障", "PM Error": "颗粒物传感器故障",
    "HCHO Error": "甲醛传感器故障", "Temp-Hum Error": "温湿度传感器故障",
    "Ignore": "忽略",
    # 播放状态
    "PLAYING": "播放中", "PAUSE": "暂停", "STOP": "停止", "IDLE": "空闲",
    "BUFFERING": "缓冲中", "PREPARED": "就绪", "COMPLETION": "播放完成",
    "START": "开始", "AD-PLAY": "广告播放", "AD-END-PLAY": "广告结束",
    "PLAY-SPEED-CHANGED": "倍速变化", "RESOLUTION-CHANGED": "分辨率变化",
    "SEEK-COMPLETED": "跳转完成",
    "Playing": "播放中", "Pause": "暂停", "Stop": "停止",
    # 信号源
    "ATV": "模拟电视", "DTV": "数字电视", "AV": "AV 输入",
    "HDMI 1": "HDMI 1", "HDMI 2": "HDMI 2", "HDMI 3": "HDMI 3", "HDMI 4": "HDMI 4",
    # 模式
    "Auto": "自动", "Computer": "电脑", "Dot": "点阵", "Favorite": "收藏",
    "None": "无", "Leisure": "休闲", "Office": "办公", "Warmth": "暖光",
    "Sleep": "睡眠", "Custom-Mode": "自定义",
    "Wired And Wireless": "有线+无线", "Wireless": "无线",
    "Default": "默认", "On": "开", "Off": "关",
    "Follow": "跟随", "Opposite": "相反",
    "Dim": "暗",
    # 屏幕显示 / 息屏
    "Displayed": "显示", "Displayed AOD": "显示（息屏）",
    "Not Displayed": "不显示", "Not Displayed AOD": "不显示（息屏）",
    # 按键 / 双击
    "Button": "按键", "Button Up": "按键抬起",
    "Mode1": "模式1", "Mode2": "模式2", "Mode3": "模式3", "Mode4": "模式4",
    "Set-Mode": "设置模式", "Start-Delay": "启动延时", "Start-Focus": "启动专注",
    # 自检项
    "All": "全部", "CU": "控制单元", "Door-Hall": "门厅",
    "HCHO-Sensor": "甲醛传感器", "Key-Curve": "按键曲线", "Key-Info": "按键信息",
    "Key-Led": "按键灯", "Key-Mode": "按键模式", "Key-Power": "按键电源",
    "Motor": "电机", "Particle-Sens": "颗粒物传感器", "Temp-Sensor": "温度传感器",
    "Wan1 DnsDelay": "有线1 DNS 延迟", "Wan1 NegSpeed": "有线1 协商速率",
    "Wan2 DnsDelay": "有线2 DNS 延迟", "Wan2 NegSpeed": "有线2 协商速率",
    # 重启原因
    "External-pin": "外部引脚", "IWDG": "看门狗", "Power": "断电",
    "Software": "软件", "Unknown": "未知",
    # 风速挡位
    "Level1": "1 挡", "Level2": "2 挡", "Level3": "3 挡",
    "Single Cycle": "单曲循环",
    # 电视画报 / 屏保主题
    "AI Painting": "AI 绘画", "Art Frame": "艺术画框", "Beach": "海滩",
    "Cityscape": "城市夜景", "Classic Landscape": "经典风景",
    "Classic Vinyl": "经典黑胶", "Color CD": "彩色光盘", "Color Record": "彩色唱片",
    "Coral Reef": "珊瑚礁", "Digital Clock": "数字时钟", "Dundun": "墩墩",
    "Eastern Aesthetics": "东方美学", "Flip Clock": "翻页时钟", "Glacier": "冰川",
    "Graphic-Bounce": "图形弹跳", "Graphic-Cross": "图形交叉",
    "Graphic-Tumbler": "图形翻滚", "Green": "绿意", "Huajuan": "画卷",
    "Liguang Ci Yun": "流光词韵", "Literary Lyrics": "文艺歌词",
    "Morning Peak": "早高峰", "Natural World": "自然世界",
    "Nature Frame": "自然画框", "Neon Harbor": "霓虹港湾", "Night Hill": "夜山",
    "Polaroid": "拍立得", "Prismatic Time": "棱镜时光",
    "Red Dragonfish": "红龙鱼", "Rubik Cube Lyrics": "魔方歌词",
    "Sand Dunes": "沙丘", "Simple Clock-Black": "简约时钟·黑",
    "Simple Clock-White": "简约时钟·白", "Simple Frame": "简约画框",
    "Simple Lyrics": "简约歌词", "Snowfield": "雪原", "Starry": "星空",
    "Time Leisurely": "时光悠然", "Travelogue": "游记",
    "Underwater Forest": "水下森林", "World Clock": "世界时钟", "Yingying": "盈盈",
}

# 英文词根兜底：规格里没收录的陌生属性，也能拼出可读中文，不露英文
EN_WORD_ZH: dict[str, str] = {
    "switch": "开关", "status": "状态", "state": "状态", "fault": "故障",
    "level": "等级", "mode": "模式", "speed": "速度", "time": "时间",
    "life": "寿命", "left": "剩余", "used": "已用", "filter": "滤芯",
    "temperature": "温度", "humidity": "湿度", "brightness": "亮度",
    "color": "颜色", "colour": "颜色", "control": "控制", "delay": "延迟",
    "sensor": "传感器", "check": "检测", "result": "结果", "results": "结果",
    "items": "项目", "item": "项目", "tag": "标签", "type": "类型",
    "code": "编码", "fan": "风机", "screen": "屏幕", "display": "显示",
    "alarm": "提示音", "locked": "锁定", "manual": "手动", "density": "浓度",
    "power": "功率", "consumption": "耗电", "voltage": "电压", "current": "电流",
    "on": "开", "off": "关", "default": "默认", "target": "目标",
    "value": "值", "max": "最大", "min": "最小", "count": "次数",
    "info": "信息", "name": "名称", "version": "版本", "address": "地址",
}

_TRAILING_PUNCT = re.compile(r"[\s:：/]+$")


def translate_value(text: str) -> str:
    """把枚举值描述翻成中文；纯数字与已含中文的原样返回。"""
    t = (text or "").strip()
    if not t or _has_cjk(t) or t.isdigit():
        return t
    if t in VALUE_ZH:
        return VALUE_ZH[t]
    low = t.lower()
    for key, val in VALUE_ZH.items():
        if key.lower() == low:
            return val
    return t


def translate_prop_desc(name: str, desc: str) -> str:
    """属性描述转中文：查表 → 取「英文 / 中文」后半 → 词根拼装。"""
    raw = (desc or "").strip()
    zh = lookup_zh(str(name or ""), PROPERTY_ZH)
    if zh:
        return zh
    if raw and "/" in raw:
        tail = raw.split("/")[-1].strip()
        if _has_cjk(tail):
            return tail
    if raw and _has_cjk(raw):
        return raw
    if not raw:
        return str(name or "")
    words = [w for w in re.split(r"\s+", raw) if w]
    mapped = [EN_WORD_ZH.get(w.lower(), w) for w in words]
    out = " ".join(mapped).strip()
    return out or raw


_NUM_SUFFIX = re.compile(r"-\d+$")


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def lookup_zh(name: str, table: dict[str, str]) -> str | None:
    """按名查中文：先精确匹配，未中再去掉尾部数字后缀重试。"""
    if name in table:
        return table[name]
    # 虚拟设备（如 bean.switch.bln31）用点号拼出内部属性名，取设备
    # 类别段做兜底，避免控制页把 bean.switch.bln31 原样显示给用户。
    parts = name.split(".")
    if len(parts) >= 2 and parts[0] == "bean":
        for part in parts[1:]:
            if part in table:
                return table[part]
    stripped = _NUM_SUFFIX.sub("", name)
    return table.get(stripped) if stripped != name else None


def backfill_description(name: str, desc: str, table: dict[str, str]) -> str:
    """补一条描述的中文；已有中文、空描述或表未覆盖时原样返回。

    描述统一为「英文 / 中文」格式，与上游数据格式保持一致，界面层
    无需感知来源。device_detail 的对象路径与 spec dict 路径共用它。
    """
    desc = desc or ""
    if _has_cjk(desc):
        return desc
    zh = lookup_zh(name, table)
    if not zh:
        return desc
    return f"{desc} / {zh}" if desc else zh


def prop_desc_zh(name: str, desc: str) -> str:
    return translate_prop_desc(name, desc)


def action_desc_zh(name: str, desc: str) -> str:
    return backfill_description(name, desc, ACTION_ZH)


# 设备类型（MIoT device 段）→ 中文名；只用于副标题，不冒充产品名
DEVICE_TYPE_ZH: dict[str, str] = {
    "light": "灯光",
    "switch": "智能开关",
    "outlet": "插座",
    "plug": "插座",
    "router": "路由器",
    "air-purifier": "空气净化器",
    "airp": "空气净化器",
    "television": "电视",
    "tv": "电视",
    "speaker": "音箱",
    "wifispeaker": "音箱",
    "sensor": "传感器",
    "temperature-humidity-sensor": "温湿度传感器",
    "camera": "摄像机",
    "air-conditioner": "空调",
    "fan": "风扇",
    "humidifier": "加湿器",
}


def friendly_model_name(model: str, spec_type: str = "") -> str:
    """把内部型号转成可展示的中文副标题，未知型号不暴露英文内部名。"""
    model = (model or "").strip()
    if _has_cjk(model):
        return model
    text = model.lower()
    if text.startswith("bean.switch"):
        return "智能开关"
    if text.startswith("bean."):
        return "米家虚拟设备"
    match = re.search(r":device:([^:]+):", spec_type or "")
    kind = match.group(1).lower() if match else ""
    if kind in DEVICE_TYPE_ZH:
        return DEVICE_TYPE_ZH[kind]
    parts = text.split(".")
    for part in parts:
        if part in DEVICE_TYPE_ZH:
            return DEVICE_TYPE_ZH[part]
    if text.startswith("xiaomi.") or text.startswith("mijia."):
        return "米家设备"
    return "智能设备"


def apply_fallback(info: dict) -> None:
    """就地补齐 spec dict 中缺中文的描述（_specs_for 内存缓存路径）。"""
    for item in info.get("properties", []):
        item["description"] = prop_desc_zh(
            str(item.get("name") or ""), str(item.get("description") or ""))
    for item in info.get("actions", []):
        item["description"] = action_desc_zh(
            str(item.get("name") or ""), str(item.get("description") or ""))
