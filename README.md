# MiHomeHub · Windows 米家桌面客户端

[项目源码](https://github.com/ShengTong1/MiHomeHub) · [English guide](docs/en/README.md) · [兼容性](docs/COMPATIBILITY.md) · [设备诊断](docs/DEVICE-DIAGNOSTICS.md)

MiHomeHub v1.1.2 面向 Windows 10 1903+ 和 Windows 11 x64。用米家 APP 扫码登录，就能按家庭、房间查看设备和在线状态，把常用控制放在托盘或桌面。项目由 ShengTong1 维护，基于 [huanyuejue/MiHome-Windows](https://github.com/huanyuejue/MiHome-Windows) 二次开发，与小米、米家官方无隶属关系。

![使用虚构设备的主界面](docs/images/main-light.png)

## 快速开始

已有便携包时，先用 PowerShell 的 `Get-FileHash .\MiHomeHub-v1.1.2-windows-x64.zip` 对照随包的 `.zip.sha256`，再完整解压，运行 `MiHomeHub\MiHomeHub.exe`。保留同级 `_internal`。升级前先从托盘退出旧程序，再解压到新目录。仓库的 Source code 需要 Python 环境，若 [Releases](https://github.com/ShengTong1/MiHomeHub/releases) 暂无程序包，可按下文从源码启动。

| 入口 | 操作与限制 |
| --- | --- |
| 主窗口 | 选择家庭和房间，查看在线状态、温湿度等读数。打开设备详情工作台，按型号控制电源、分路、亮度、色温或颜色。可执行已有手动场景。 |
| 系统托盘 | 单击打开快捷面板，右键打开菜单。用「编辑卡片」添加、移除和排序，支持单列、双列和位置记忆。无可用快捷操作或读数的设备可能只在主窗口展示。 |
| 桌面挂件 | 创建多个面板，按房间组织卡片。可调整圆角、透明度、密度和显示字段。 |
| 定时任务 | 新建任务并选择设备、开关动作、时间与重复周期。行内开关可启停，右键或「⋯」可编辑和删除。上下键定位、回车编辑，当前行不高亮。 |
| 设置 | 「主题界面」可调主题色、底色、卡片密度和界面缩放，缩放重启生效。「应用功能」管理托盘、启动偏好、语音控制及默认音箱。开机启动仅支持打包版。 |
| 账号与诊断 | 可切换账号或退出登录。设备诊断报告可复制，提交 [Issue](https://github.com/ShengTong1/MiHomeHub/issues) 前请复核并遮盖私人信息。 |
| 摄像头 | 兼容型号可用可选中继实验性预览，画质、静音、全屏和云台能力取决于设备、固件、网络与权限。 |

**定时由本机执行。** 支持一次、每天、周一至周五或自定义星期。保持程序运行、电脑唤醒、账号在线且网络可用。错过指定分钟不会补发。云端自动化仍在米家 APP 管理，请勿把本机定时用于安全关键操作。

## 语音控制

1. 确认当前账号有在线小爱音箱。在「设置 → 应用功能」打开「语音控制悬浮按钮」，同时显示主窗口悬浮球与托盘输入栏。
2. 在「默认音箱」选择首选音箱。自动模式或首选离线时使用第一台在线音箱，没有在线音箱时禁用输入。多房间用户请在发送前确认实际音箱。
3. 点击悬浮球或托盘输入栏，输入明确的房间、设备和动作，按回车发送。关闭总开关会同时隐藏两个入口。

程序通过实体音箱的 `execute-text-directive` 下发文字，由小米云理解并可能执行真实动作。电脑不会注册为小爱音箱。云端可能误解同名设备，发送成功也不保证设备已执行，请核对实际状态。不要输入密码等隐私信息。自动化测试只模拟音箱，不发送真实指令。

当前已移除本地规则助手模式、独立明暗选项、单排最多设备卡片数、设备图标大小、毛玻璃及隐藏无可控制设备开关。「检测新版本」入口暂时屏蔽，请手动查看本仓库。

## 本地数据与隐私

便携版配置位于 `%LOCALAPPDATA%\MiHomeHub`，源码模式默认在仓库根目录，可用 `MIHOMEHUB_DATA_DIR` 单独指定。登录凭据默认位于 `%USERPROFILE%\.config\mijia-api`。删除程序目录不会自动清除登录信息。不要公开凭据、二维码、设备缓存、定时文件、账号配置、签名地址或真实摄像头画面。设备控制依赖小米服务，网络或接口变更可能导致状态延迟和操作失败。

## 从源码运行与测试

推荐 Python 3.12 x64，安装后可双击 `start.bat` 自动创建虚拟环境，或在仓库根目录运行以下 PowerShell 命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . pytest
.\.venv\Scripts\python.exe -X utf8 run.py
```

关闭应用后，在独立 PowerShell 会话运行离线回归（397+ 项）。测试使用临时目录和模拟设备。

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -X utf8 -m pytest -q --tb=short
```

## 构建便携版

在含 Git 的 Windows x64 环境中使用 Python 3.12。以下命令生成基础包，无需 Java。

```powershell
.\.venv\Scripts\python.exe -m pip install PySide6==6.8.3 pyinstaller==6.16.0
.\.venv\Scripts\python.exe -X utf8 tools/build_portable.py
.\.venv\Scripts\python.exe -X utf8 tools/test_portable.py
```

可选摄像头中继需要 JDK 21，设置 `JAVA_HOME` 后执行以下命令。上游 [micam](https://github.com/eugeneRover/micam) 再分发授权尚未确认，请仅在本地验证，勿公开分发含中继的二进制包。

```powershell
.\.venv\Scripts\python.exe -X utf8 tools/install_camera_backend.py --jdk "$env:JAVA_HOME"
.\.venv\Scripts\python.exe -X utf8 tools/build_portable.py --with-camera
.\.venv\Scripts\python.exe -X utf8 tools/test_portable.py
```

输出位于 `dist/portable/`，包括 `MiHomeHub/`、`MiHomeHub-v1.1.2-windows-x64.zip` 和同名 `.zip.sha256`。构建来源和依赖版本见包内 `build-info.json`。运行 `python tools/build_project_site.py` 可重新生成中英文静态介绍页，不会部署网站。

## 许可证与致谢

© 2026 ShengTong1。保留 © 2026 MiHome-Windows contributors 原版权和上游署名。代码遵循 [GPL-3.0-or-later](LICENSE)。感谢 [mijiaAPI](https://github.com/Do1e/mijia-api)、[PySide6-SiliconUI](https://github.com/H1DDENADM1N/PySide6-SiliconUI) 及各依赖项目。第三方组件适用各自许可，详见 [第三方声明](THIRD_PARTY_NOTICES.md) 和 [依赖来源](docs/DEPENDENCY_SOURCES.md)。
