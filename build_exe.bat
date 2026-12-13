@echo off
rem Telegram 多账号管理工具 - 打包为独立 EXE（onedir 模式，启动更快、兼容性更好）
chcp 65001 >nul
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
    echo [错误] 请先运行 install.bat 安装依赖。
    pause
    exit /b 1
)

.venv\Scripts\python.exe -m PyInstaller --noconfirm TelegramManager.spec
if errorlevel 1 (
    echo [错误] 打包失败，请查看上方日志。
    pause
    exit /b 1
)

echo.
echo 打包完成：dist\Telegram_Manager\Telegram_Manager.exe
echo 可将整个 dist\Telegram_Manager 文件夹复制到任意 Windows 10/11 电脑运行。
pause

