# SPDX-License-Identifier: GPL-3.0-or-later
"""pytest 全局配置。

两件事：
1. 把运行数据目录指到临时目录。开发形态下 data_dir() 默认是仓库根目录，
   测试一旦构造 MainWindow / WidgetsBoard，就会把假设备写进用户真实的
   board.json、devices_cache.json，事后很难分辨哪些是测试垃圾。
2. theme_test.py 是脚本式回归（模块顶层直接跑 GUI、打印 PASS），没有
   test_* 函数；被 pytest 导入会在收集阶段把整段 GUI 流程执行一遍。它继续
   用 `python tests/theme_test.py` 手动跑，pytest 不收集。
"""
import os
import atexit
import shutil
import tempfile

collect_ignore = ["theme_test.py"]

# 必须在任何 mihomehub.* 导入之前设置：_json_store.data_dir() 每次都读环境变量
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="mijiadeck-test-")
os.environ.setdefault("MIJIADECK_DATA_DIR", _TEST_DATA_DIR)
atexit.register(lambda: shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True))
