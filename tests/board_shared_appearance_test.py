# SPDX-License-Identifier: GPL-3.0-or-later
"""外观设置全卡片共用回归测试（离屏）。

改任意一张卡片的外观（背景/圆角/卡片尺寸/强调色/显示项/吸附/毛玻璃/
背景图），其它卡片经 BoardStoreView 读到的必须是同一个值。
"""
import os
import sys
import tempfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("MIJIADECK_DATA_DIR", tempfile.mkdtemp(prefix="mijiadeck-shared-appear-"))

from mihomehub.core import boards_store
from mihomehub.core.boards_store import BoardStoreView

# 准备两块卡片
boards_store.invalidate()
b1 = boards_store.create("卡片一", [])
b2 = boards_store.create("卡片二", [])
v1, v2 = BoardStoreView(b1["id"]), BoardStoreView(b2["id"])

# 初始：两块卡片读到相同外观（全局种子）
assert v1.get_bg() == v2.get_bg(), "初始背景不一致"
assert v1.get_radius() == v2.get_radius(), "初始圆角不一致"

# 在卡片一上改外观 → 卡片二同步
v1.set_bg("#16202e")
assert v2.get_bg() == "#16202e", "背景未共用"
v1.set_radius(20)
assert v2.get_radius() == 20, "圆角未共用"
v1.set_card_size("compact") if "compact" in __import__(
    "mihomehub.core.board_store", fromlist=["_CARD_SIZES"])._CARD_SIZES else v1.set_card_size(
    sorted(__import__("mihomehub.core.board_store", fromlist=["_CARD_SIZES"])._CARD_SIZES)[0])
assert v2.get_card_size() == v1.get_card_size(), "卡片尺寸未共用"
v1.set_accent("#ff8800")
assert v2.get_accent() == "#ff8800", "强调色未共用"
v1.set_blur(True)
assert v2.get_blur() is True, "毛玻璃未共用"
v1.set_show_metric(False)
assert v2.get_show_metric() is False, "显示项未共用"
v1.set_snap(False)
assert v2.get_snap() is False, "吸附未共用"
v1.set_bg_image("C:/tmp/bg.png")
assert v2.get_bg_image() == "C:/tmp/bg.png", "背景图未共用"

# 非法值被钳制（与旧板级行为一致：8..24），不抛异常
v1.set_radius(999)
assert v2.get_radius() == 24, "超大圆角未被钳制到 24"

# 板级设置仍各自独立：设备清单互不串
v1.save_devices(["d1"])
assert v2.load_devices() == [], "设备清单被误共用"

# 持久化：全局外观写进布局文件顶层
data = boards_store.load()
assert data.get("appearance", {}).get("bg") == "#16202e", "外观未持久化到顶层"

print("OK")
