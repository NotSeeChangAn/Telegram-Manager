"""主窗口：左侧导航 + 页面堆栈；托盘后台运行与事件分发。"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QListWidget, QMainWindow, QMenu,
    QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .. import __version__
from . import theme
from .accounts_page import LoginPage
from .data_page import DataPage
from .groups_page import GroupsPage
from .home_page import HomePage
from .logs_page import LogsPage
from .messages_center_page import MessagesCenterPage
from .messages_page import MessagesPage
from .monitor_page import MonitorPage
from .settings_page import SettingsPage
from .tasks_page import TasksPage


def _app_icon() -> QIcon:
    """生成一个简洁的应用图标（深蓝底 + T），避免依赖外部图片文件。"""
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(theme.PRIMARY))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", 30, QFont.Bold)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignCenter, "T")
    painter.end()
    return QIcon(pix)


class MainWindow(QMainWindow):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self._quitting = False
        self.setWindowTitle(f"Telegram Manager v{__version__}")
        self.setWindowIcon(_app_icon())
        self.resize(1280, 810)
        theme.apply(self)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(208)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(0, 20, 0, 14)
        side_lay.setSpacing(0)

        brand = QLabel("Telegram Manager")
        brand.setObjectName("brand")
        brand.setContentsMargins(22, 0, 0, 0)
        side_lay.addWidget(brand)
        brand_sub = QLabel("多账号管理工具")
        brand_sub.setObjectName("brandSub")
        brand_sub.setContentsMargins(22, 2, 0, 0)
        side_lay.addWidget(brand_sub)
        side_lay.addSpacing(16)

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.addItems(["首页", "账号管理", "消息中心", "连接监控", "群组管理",
                           "素材库", "任务管理", "数据管理", "日志中心", "设置"])
        side_lay.addWidget(self.nav, 1)

        version = QLabel(f"v{__version__}")
        version.setObjectName("version")
        version.setContentsMargins(22, 0, 0, 0)
        side_lay.addWidget(version)
        layout.addWidget(sidebar)

        right = QWidget()
        right.setObjectName("content")
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(26, 20, 26, 18)
        self.stack = QStackedWidget()
        right_lay.addWidget(self.stack)
        layout.addWidget(right, 1)

        self.pages = [
            HomePage(backend),
            LoginPage(backend),
            MessagesCenterPage(backend),
            MonitorPage(backend),
            GroupsPage(backend),
            MessagesPage(backend),
            TasksPage(backend),
            DataPage(backend),
            LogsPage(backend),
            SettingsPage(backend),
        ]
        for p in self.pages:
            self.stack.addWidget(p)

        self.nav.currentRowChanged.connect(self.switch_page)
        self.nav.setCurrentRow(0)
        backend.event.connect(self._dispatch)

        # 托盘：关闭窗口后继续在后台运行
        self.tray = QSystemTrayIcon(_app_icon(), self)
        self.tray.setToolTip(f"Telegram Manager v{__version__}")
        menu = QMenu()
        self.act_show = QAction("显示主界面", self)
        self.act_quit = QAction("退出（停止后台连接）", self)
        menu.addAction(self.act_show)
        menu.addSeparator()
        menu.addAction(self.act_quit)
        self.tray.setContextMenu(menu)
        self.act_show.triggered.connect(self.show_from_tray)
        self.act_quit.triggered.connect(self.quit_app)
        self.tray.activated.connect(
            lambda reason: self.show_from_tray()
            if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()

        # 每次启动都检查内置更新源：只在发现新版本时弹窗，失败只记日志
        QTimer.singleShot(3000, self._auto_check_updates)
        # 稍后恢复已登录账号的连接（错峰，不阻塞界面）
        if backend.settings.get("auto_restore", True):
            QTimer.singleShot(2000, backend.restore_connections)

    # ---------------- 页面切换 ----------------
    def switch_page(self, index: int):
        """切换页面时主动刷新，避免显示切换前的旧数据。"""
        if index < 0 or index >= self.stack.count():
            return
        self.stack.setCurrentIndex(index)
        page = self.stack.widget(index)
        for name in ("refresh", "on_show"):
            fn = getattr(page, name, None)
            if callable(fn):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass

    # ---------------- 托盘 ----------------
    def show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._quitting = True
        try:
            self.backend.shutdown()
        except Exception:  # noqa: BLE001
            pass
        self.tray.hide()
        QApplication.quit()

    def _auto_check_updates(self):
        from .update_dialog import run_update_check
        run_update_check(self, self.backend, silent=True)

    def _dispatch(self, event_type: str, payload: dict):
        for p in self.pages:
            try:
                p.on_event(event_type, payload)
            except Exception:  # noqa: BLE001
                pass
        if event_type == "new_message" and not self.isVisible():
            sender = payload.get("sender_name") or payload.get("title") or "新消息"
            text = (payload.get("text") or "")[:60]
            if self.tray.isSystemTrayAvailable():
                self.tray.showMessage(
                    f"{payload.get('title') or '新消息'}",
                    f"{sender}：{text}", QSystemTrayIcon.Information, 4000)

    def closeEvent(self, event):
        if not self._quitting and self.backend.settings.get("close_to_tray", True):
            event.ignore()
            self.hide()
            if self.tray.isSystemTrayAvailable():
                self.tray.showMessage(
                    "已最小化到托盘",
                    "账号仍在后台连接；双击托盘图标可重新打开主界面。",
                    QSystemTrayIcon.Information, 3000)
            return
        try:
            self.backend.shutdown()
        except Exception:  # noqa: BLE001
            pass
        self.tray.hide()
        event.accept()
