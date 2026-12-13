"""开机启动（Windows 注册表 HKCU Run）。

只写当前用户的启动项，不需要管理员权限；源码运行时写 pythonw + main.py，
打包后写 EXE 自身路径。关闭开关会删除该值。
"""
from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "TelegramManager"


def _command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --autostart'
    root = Path(__file__).resolve().parents[2]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{exe}" "{root / "main.py"}" --autostart'


def is_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
            return bool(value)
    except OSError:
        return False


def set_enabled(enabled: bool) -> tuple[bool, str]:
    """开启/关闭开机启动，返回 (成功, 说明)。"""
    if sys.platform != "win32":
        return False, "仅 Windows 支持开机启动"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _command())
            else:
                try:
                    winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True, "已开启开机启动" if enabled else "已关闭开机启动"
    except OSError as e:
        return False, f"写入启动项失败：{e}"
