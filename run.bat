@echo off
rem Telegram 多账号管理工具 - 启动
chcp 65001 >nul
cd /d "%~dp0"

if exist .venv\Scripts\python.exe (
    start "" .venv\Scripts\pythonw.exe main.py
    exit /b 0
)

where py >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 Python，请先运行 install.bat。
    pause
    exit /b 1
)
start "" py -3 main.py