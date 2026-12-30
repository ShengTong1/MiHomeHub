# MiHomeHub for Windows · v1.1.2

[ShengTong1/MiHomeHub](https://github.com/ShengTong1/MiHomeHub) is an unofficial Chinese-language Mi Home client for Windows 10 1903+ and Windows 11 x64. It derives from [huanyuejue/MiHome-Windows](https://github.com/huanyuejue/MiHome-Windows). © 2026 ShengTong1 and MiHome-Windows contributors. See [GPL-3.0-or-later](../../LICENSE) and [third-party notices](../../THIRD_PARTY_NOTICES.md).

## Start and use

If you have a portable build, compare its SHA-256 with the sidecar, extract the entire ZIP and run `MiHomeHub\MiHomeHub.exe`. Keep `_internal`. Exit via the tray before upgrading. If no binary is available, follow the source instructions below. Scan the QR code with the Mi Home mobile app.

- Browse rooms, online status, readings and supported controls. Run existing manual scenes, edit tray cards and group desktop widgets across multiple boards.
- Add a local power schedule for one occurrence, daily, weekdays or selected days. Toggle inline, right-click to edit or delete, or use the arrow keys and Enter. The focused row has no selection highlight. Keep the PC awake and the app running, signed in and connected. Missed minutes are skipped.
- Adjust accent and background colors, card density and scaling. Restart for scaling. Use account switching and review device diagnostics before sharing.
- Experimental camera preview requires a compatible model and optional relay. Availability depends on firmware, permissions and network access.

## XiaoAI and privacy

In Settings → App features (应用功能), enable 语音控制悬浮按钮 for both the floating button and tray input. Choose an online XiaoAI speaker under 默认音箱. Auto mode and offline preferences fall back to the first online speaker. Input is disabled when none are online. Check the target, type a precise Chinese command and press Enter.

The physical speaker receives `execute-text-directive` for Xiaomi cloud interpretation. This can operate real devices. Check results and avoid sensitive input. The PC never registers as a speaker. Tests mock speaker calls. Local assistant mode, separate light/dark selection, maximum cards per row, icon sizing, frosted glass and the hide-uncontrollable filter have been removed. Update checking is temporarily hidden.

Protect `%LOCALAPPDATA%\MiHomeHub`, source-mode data in the repository root and `%USERPROFILE%\.config\mijia-api`. Never publish credentials, QR codes, device IDs, household data or camera images.

## Source, tests and portable builds

Install Git and Python 3.12 x64. Double-click `start.bat` or run these PowerShell commands from the project root. Close the app before testing.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e . pytest PySide6==6.8.3 pyinstaller==6.16.0
.\.venv\Scripts\python.exe -X utf8 run.py
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -X utf8 -m pytest -q --tb=short
.\.venv\Scripts\python.exe tools/build_portable.py
.\.venv\Scripts\python.exe tools/test_portable.py
```

The offline suite has 397+ tests. Output includes `dist/portable/MiHomeHub-v1.1.2-windows-x64.zip` and its `.sha256`. For local camera testing use JDK 21, run `tools/install_camera_backend.py --jdk "$env:JAVA_HOME"` with the same interpreter, then `tools/build_portable.py --with-camera`. Redistribution rights for micam remain unconfirmed. Do not distribute the relay build without permission.
