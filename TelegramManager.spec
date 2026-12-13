# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置：onedir 模式（比 onefile 启动更快、杀毒误报更少）
from PyInstaller.utils.hooks import collect_all

telethon_datas, telethon_binaries, telethon_hiddenimports = collect_all("telethon")
socks_datas, socks_binaries, socks_hiddenimports = collect_all("python_socks")
crypto_datas, crypto_binaries, crypto_hiddenimports = collect_all("cryptography")
argon_datas, argon_binaries, argon_hiddenimports = collect_all("argon2")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=telethon_binaries + socks_binaries + crypto_binaries + argon_binaries,
    datas=telethon_datas + socks_datas + crypto_datas + argon_datas,
    hiddenimports=(telethon_hiddenimports + socks_hiddenimports
                   + crypto_hiddenimports + argon_hiddenimports + [
        "app", "app.core", "app.ui",
        "app.core.backup", "app.core.autostart", "qrcode",
        "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets",
    ]),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.QtPdf", "tkinter", "matplotlib", "numpy"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Telegram_Manager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Telegram_Manager",
)
