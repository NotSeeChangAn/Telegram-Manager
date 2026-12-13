@echo off
rem Telegram 多账号管理工具 - 一键安装依赖（创建项目内虚拟环境）
chcp 65001 >nul
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 py 启动器，请先安装 Python 3.10 及以上版本（勾选 Add to PATH）。
    pause
    exit /b 1
)

if not exist .venv (
    echo [1/2] 创建虚拟环境 .venv ...
    py -3 -m venv .venv
    if errorlevel 1 (
        echo [错误] 虚拟环境创建失败。
        pause
        exit /b 1
    )
)

echo [2/2] 安装依赖（PySide6 核心组件 / Telethon / PyInstaller）...
.venv\Scripts\python.exe -m pip install --upgrade pip --disable-pip-version-check
.venv\Scripts\python.exe -m pip install -r requirements.txt --disable-pip-version-check
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络后重试。
    pause
    exit /b 1
)

echo.
echo 安装完成！双击 run.bat 启动程序。
pause