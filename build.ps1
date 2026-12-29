# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MiHome-Windows contributors
<#
.SYNOPSIS
    MiHomeHub 一键构建脚本
.DESCRIPTION
    自动完成：venv 创建 → 依赖安装 → Nuitka 编译
    需要：Python 3.10+, VS Build Tools 2022
.EXAMPLE
    .\build.ps1
    .\build.ps1 -Clean
#>

param([switch]$Clean)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

# ============================================================
# 1. 自动创建 venv 并安装依赖
# ============================================================
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$PythonExists = Test-Path $Python
$PipOk = $false
if ($PythonExists) {
    $pipCmd = ""$Python" -m pip --version >nul 2>&1"
    cmd /c $pipCmd
    $PipOk = $LASTEXITCODE -eq 0
}
if (-not $PythonExists) {
    Write-Host "[1/3] Creating virtual environment..." -ForegroundColor Cyan

    # 尝试 py launcher，失败则用 python
    $PyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($PyCmd) {
        & py -3 -m venv (Join-Path $Root ".venv")
    } else {
        & python -m venv (Join-Path $Root ".venv")
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 创建 venv 失败，请确认 Python 3 已安装并加入 PATH" -ForegroundColor Red
        exit 1
    }
    & $Python -m pip install -e $Root
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 安装依赖失败" -ForegroundColor Red
        exit 1
    }
    Write-Host "[3/3] 初始化完成`n" -ForegroundColor Green
} elseif (-not $PipOk) {
    # venv 存在但缺 pip 入口（如 --without-pip 创建后仅 ensurepip 补装）：
    # 以 python -m pip 为准，先补装 pip 再继续
    Write-Host "[1/3] venv ready but pip missing; running ensurepip..." -ForegroundColor Cyan
    & $Python -m ensurepip --upgrade
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 补装 pip 失败" -ForegroundColor Red
        exit 1
    }
    Write-Host "[2/3] Installing dependencies..." -ForegroundColor Cyan
    & $Python -m pip install -e $Root
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 安装依赖失败" -ForegroundColor Red
        exit 1
    }
    Write-Host "[3/3] 初始化完成`n" -ForegroundColor Green
} else {
    Write-Host "[OK] Virtual environment ready" -ForegroundColor Green
}

# ============================================================
# 2. 编译工具链：优先 MSVC（VS Build Tools 2022），缺失时自动
#    回退 Nuitka --mingw64（首次构建自动下载 MinGW64 工具链）
# ============================================================
$VcvarsCandidates = @(
    "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
    "C:\Program Files\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
    "C:\Program Files (x86)\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
    "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
    "D:\MSVC\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
)
# 用 vswhere 动态发现任意安装位置的 Build Tools（本机装在 D:\MSVC\BuildTools）
$vswhere = "C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe"
if (Test-Path $vswhere) {
    foreach ($vsRoot in (& $vswhere -all -products * -property installationPath)) {
        if ($vsRoot) { $VcvarsCandidates += (Join-Path $vsRoot "VC\Auxiliary\Build\vcvars64.bat") }
    }
}
$Vcvars = $VcvarsCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
$UseMingw64 = -not $Vcvars

if ($UseMingw64) {
    Write-Host "MSVC not found; using LLVM clang toolchain (Nuitka --clang, clang-cl + lld-link)" -ForegroundColor Yellow
} else {
    Write-Host "Activating MSVC environment..." -ForegroundColor Cyan

    $MsvcEnv = cmd /c "`"$Vcvars`" >nul 2>&1 && set"
    foreach ($Line in $MsvcEnv) {
        if ($Line -match '^([^=]+)=(.*)$') {
            [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], "Process")
        }
    }
    # vcvars 在部分机器上不导出该变量，缺失时兜底；已有值则尊重本机 SDK
    if (-not $Env:WindowsSDKVersion -or $Env:WindowsSDKVersion -eq "0.0.0.0") {
        $Env:WindowsSDKVersion = "10.0.26100.0"
    }
    Write-Host "MSVC ready" -ForegroundColor Green
}

# ============================================================
# 3. 前置检查（Nuitka 缺失即补装，兼容先跑过 start.bat 的旧 venv）
# ============================================================
# 注意：探测必须经 cmd /c 在 cmd 层丢弃 stderr。脚本开头
# $ErrorActionPreference = "Stop" 时，PowerShell 会把带 2>$null 的
# 原生命令 stderr 转成终止性错误——全新 venv 没装 Nuitka，探测
# 必然失败，脚本会在「Installing Nuitka」分支之前直接死掉。

function Get-NuitkaVersion {
    $code = "from nuitka.Version import getNuitkaVersion; print(getNuitkaVersion())"
    $out = cmd /c "`"$Python`" -c `"$code`" 2>nul"
    if ($LASTEXITCODE -ne 0) {
        return $null
    }
    return ($out | Out-String).Trim()
}

$NuitkaVer = Get-NuitkaVersion
if (-not $NuitkaVer) {
    Write-Host "Installing Nuitka... (downloading compiler toolchain, may take a minute)" -ForegroundColor Cyan
    & $Python -m pip install nuitka ordered-set zstandard
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] 安装 Nuitka 失败" -ForegroundColor Red
        exit 1
    }
    $NuitkaVer = Get-NuitkaVersion
    if (-not $NuitkaVer) {
        Write-Host "[ERROR] Nuitka 未安装" -ForegroundColor Red
        exit 1
    }
}
Write-Host "Nuitka $NuitkaVer" -ForegroundColor Green

# ============================================================
# 4. 清理
# ============================================================
if ($Clean -and (Test-Path "dist")) {
    Remove-Item "dist" -Recurse -Force
}

# ============================================================
# 5. 构建
# ============================================================

$NuitkaArgs = @(
    "run.py"
    "--standalone"
    "--enable-plugin=pyside6"
    "--windows-console-mode=disable"
    "--windows-icon-from-ico=mihomehub\ui\icon.ico"
    "--include-package=mihomehub.siui"
    "--include-package=qtawesome"
    "--include-package-data=qtawesome"
    "--include-data-files=mihomehub\ui\icon.png=mihomehub/ui/icon.png"
    "--include-data-files=mihomehub\ui\icon.ico=mihomehub/ui/icon.ico"
    "--include-data-dir=mihomehub\ui\icons=mihomehub/ui/icons"
    "--include-data-files=mihomehub\ui\tray_icon.png=mihomehub/ui/tray_icon.png"
    "--include-data-files=mihomehub\ui\tray_icon_light.png=mihomehub/ui/tray_icon_light.png"
    "--nofollow-import-to=tkinter,unittest,pytest"
    "--noinclude-dlls=qt6datavisualization.dll"
    "--noinclude-dlls=qt6pdf.dll"
    "--jobs=4"
    "--assume-yes-for-downloads"
    "--output-dir=dist"
    "--output-filename=MiHomeHub.exe"
    # 版本号自动从 mihomehub/__init__.py 的 __version__ 读取，单一信源
    $AppVersion = (Select-String -Path "mihomehub\__init__.py" -Pattern '^__version__\s*=\s*"(.+?)"').Matches[0].Groups[1].Value
    Write-Host "  Version: $AppVersion" -ForegroundColor Gray
    "--product-name=MiHomeHub"
    "--product-version=$AppVersion"
    "--file-version=$AppVersion"
    "--copyright=Copyright (C) 2026 MiHome-Windows contributors"
)
if ($UseMingw64) {
    # Nuitka 在 Python 3.13+ 上已移除 MinGW64 后端（FATAL: cannot use '--mingw64'
    # on Python version 3.13 or higher）。回退方案改为 LLVM clang-cl + lld-link
    # （需要 LLVM 已安装；Nuitka 会自动探测 clang-cl）。
    $NuitkaArgs += "--clang"
}

Write-Host "`nBuilding MiHomeHub..." -ForegroundColor Cyan
Write-Host "(这是最耗时的一步，通常需要几分钟；期间会输出 Nuitka 各阶段进度，请勿关闭窗口)`n" -ForegroundColor Yellow
$BuildStart = Get-Date
& $Python -m nuitka @NuitkaArgs

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] 构建失败" -ForegroundColor Red
    exit 1
}
$Elapsed = (Get-Date) - $BuildStart
Write-Host ("`n编译耗时 {0:00}:{1:00}" -f [int]$Elapsed.TotalMinutes, $Elapsed.Seconds) -ForegroundColor Gray

# ============================================================
# 6. 整理输出
# ============================================================
if (Test-Path "dist\run.dist") {
    robocopy "dist\run.dist" "dist" /move /E /NFL /NDL /NJH /NJS /NC /NS /NP | Out-Null
    Remove-Item "dist\run.build" -Recurse -Force -ErrorAction SilentlyContinue
}

$Exe = "dist\MiHomeHub.exe"
if (Test-Path $Exe) {
    $Size = [math]::Round((Get-Item $Exe).Length / 1MB, 1)
    Write-Host "`n构建成功! $Exe ($Size MB)" -ForegroundColor Green
} else {
    Write-Host "[ERROR] 找不到输出文件" -ForegroundColor Red
}

