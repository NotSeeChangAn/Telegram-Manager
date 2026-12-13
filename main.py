"""Telegram Manager - 程序入口（Windows 桌面端）。

运行：python main.py
打包后：Telegram_Manager.exe
"""
from __future__ import annotations

import logging
import sys


def main() -> int:
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.config import load_config
    from app.paths import data_dir
    from app.core.backend import Backend
    from app.ui import theme
    from app.ui.main_window import MainWindow

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(data_dir() / "app.log", encoding="utf-8")],
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Telegram Manager")

    # 单实例：避免两个进程同时操作同一份数据库与 Session
    lock = QLockFile(str(data_dir() / "app.lock"))
    lock.setStaleLockTime(30000)  # 崩溃后 30 秒可自动接管，正常退出会删除锁
    if not lock.tryLock(100):
        QMessageBox.information(
            None, "Telegram Manager",
            "软件已经在运行中（可能已最小化到托盘）。\n"
            "请双击任务栏托盘图标打开主界面。")
        return 0

    settings = load_config()
    # 主题必须在创建页面之前应用，页面里的颜色常量是启动时读取的
    theme.set_mode(settings.get("theme", "light"))

    try:
        backend = Backend()
    except Exception as e:  # noqa: BLE001
        QMessageBox.critical(None, "启动失败", f"初始化失败：{e}")
        return 1

    window = MainWindow(backend)
    if "--autostart" in sys.argv and settings.get("start_minimized"):
        window.hide()
    else:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

