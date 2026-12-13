"""设置：API 凭据、发送间隔、代理、外观与后台、软件更新与关于。"""
from __future__ import annotations

import asyncio
from datetime import datetime

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSizePolicy,
    QSpinBox, QVBoxLayout, QWidget,
)

from .. import __version__
from ..config import save_config
from ..core import autostart
from ..core.updater import BUILTIN_REPO
from . import theme
from .update_dialog import run_update_check


def _card(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    """白底圆角卡片：标题 + 内容区。"""
    card = QFrame()
    card.setObjectName("card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(10)
    head = QLabel(title)
    head.setStyleSheet(theme.CARD_TITLE_QSS)
    lay.addWidget(head)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        sub.setWordWrap(True)
        lay.addWidget(sub)
    return card, lay


class SettingsPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("设置")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("API 凭据、发送间隔、网络代理、后台运行与版本更新")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)

        # 账号 / 发送
        card_api, api_lay = _card("账号与发送", "未配置 API 凭据时无法登录账号")
        form_api = QFormLayout()
        form_api.setHorizontalSpacing(14)
        form_api.setVerticalSpacing(10)
        self.api_id = QSpinBox()
        self.api_id.setRange(0, 99999999)
        form_api.addRow("api_id", self.api_id)
        self.api_hash = QLineEdit()
        self.api_hash.setEchoMode(QLineEdit.Password)
        self.api_hash.setPlaceholderText("在 my.telegram.org 申请 API development 后获得")
        form_api.addRow("api_hash", self.api_hash)
        self.min_interval = QDoubleSpinBox()
        self.min_interval.setRange(0, 3600)
        self.min_interval.setSuffix(" 秒")
        form_api.addRow("最小间隔", self.min_interval)
        self.max_interval = QDoubleSpinBox()
        self.max_interval.setRange(0, 3600)
        self.max_interval.setSuffix(" 秒")
        form_api.addRow("最大间隔", self.max_interval)
        api_lay.addLayout(form_api)
        card_api.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        grid.addWidget(card_api, 0, 0)

        # 代理
        card_proxy, proxy_lay = _card(
            "网络代理", "国内网络通常需要代理才能连接 Telegram")
        form_proxy = QFormLayout()
        form_proxy.setHorizontalSpacing(14)
        form_proxy.setVerticalSpacing(10)
        self.proxy_enabled = QCheckBox("启用代理")
        form_proxy.addRow("", self.proxy_enabled)
        self.proxy_type = QComboBox()
        self.proxy_type.addItems(["socks5", "socks4", "http"])
        form_proxy.addRow("代理类型", self.proxy_type)
        self.proxy_host = QLineEdit()
        self.proxy_host.setPlaceholderText("一般填 127.0.0.1（本机代理软件）")
        form_proxy.addRow("代理地址", self.proxy_host)
        self.proxy_port = QSpinBox()
        self.proxy_port.setRange(1, 65535)
        form_proxy.addRow("代理端口", self.proxy_port)
        self.proxy_username = QLineEdit()
        self.proxy_username.setPlaceholderText("可选，代理需要认证时填写")
        form_proxy.addRow("代理用户名", self.proxy_username)
        self.proxy_password = QLineEdit()
        self.proxy_password.setEchoMode(QLineEdit.Password)
        form_proxy.addRow("代理密码", self.proxy_password)
        proxy_lay.addLayout(form_proxy)
        card_proxy.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        grid.addWidget(card_proxy, 0, 1)

        # 外观与后台
        card_ui, ui_lay = _card("外观与后台运行", "关闭窗口后默认驻留托盘，账号连接不中断")
        form_ui = QFormLayout()
        form_ui.setHorizontalSpacing(14)
        form_ui.setVerticalSpacing(10)
        self.theme_box = QComboBox()
        self.theme_box.addItem("浅色", "light")
        self.theme_box.addItem("深色", "dark")
        form_ui.addRow("界面主题", self.theme_box)
        self.close_to_tray = QCheckBox("关闭窗口时最小化到托盘（后台继续运行）")
        form_ui.addRow("", self.close_to_tray)
        self.autostart_box = QCheckBox("开机自动启动")
        form_ui.addRow("", self.autostart_box)
        self.start_minimized = QCheckBox("开机启动时只驻留托盘，不弹出主界面")
        form_ui.addRow("", self.start_minimized)
        self.auto_restore = QCheckBox("启动后自动恢复已登录账号的连接")
        form_ui.addRow("", self.auto_restore)
        ui_lay.addLayout(form_ui)
        card_ui.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        grid.addWidget(card_ui, 1, 0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        # 软件更新
        card_upd, upd_lay = _card(
            "软件更新与关于",
            f"更新源：{BUILTIN_REPO}（内置，启动时自动检查，仅提示正式版本）")
        info_grid = QFormLayout()
        info_grid.setHorizontalSpacing(14)
        info_grid.setVerticalSpacing(8)
        self.update_version = QLabel(f"v{__version__}")
        self.update_version.setStyleSheet(f"color:{theme.TEXT};font-weight:600;")
        info_grid.addRow("当前版本", self.update_version)
        self.update_latest = QLabel("—")
        info_grid.addRow("最新版本", self.update_latest)
        self.update_time = QLabel("—")
        info_grid.addRow("检查时间", self.update_time)
        self.update_state = QLabel("尚未检查")
        self.update_state.setWordWrap(True)
        info_grid.addRow("更新状态", self.update_state)
        upd_lay.addLayout(info_grid)
        upd_row = QHBoxLayout()
        self.btn_check_update = QPushButton("检查更新")
        theme.set_variant(self.btn_check_update, "primary")
        self.btn_release_page = QPushButton("打开发布页")
        upd_row.addWidget(self.btn_check_update)
        upd_row.addWidget(self.btn_release_page)
        upd_row.addStretch(1)
        upd_lay.addLayout(upd_row)
        about = QLabel(
            "Telegram Manager 是一款本地运行的多账号管理工具：所有账号 Session、数据库与配置都在本机，"
            "不会上传到 GitHub 或任何服务器；更新包只包含程序文件，不含账号数据。"
            "登录与发送均通过 Telegram 官方接口，遇到限流如实记录，不绕过平台规则。")
        about.setWordWrap(True)
        about.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        upd_lay.addWidget(about)
        card_upd.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        grid.addWidget(card_upd, 1, 1)
        root.addLayout(grid)

        # 操作区
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.btn_save = QPushButton("保存设置")
        theme.set_variant(self.btn_save, "primary")
        self.btn_test_proxy = QPushButton("测试代理")
        self.btn_show = QPushButton("显示/隐藏 api_hash")
        bar.addWidget(self.btn_save)
        bar.addWidget(self.btn_test_proxy)
        bar.addWidget(self.btn_show)
        bar.addSpacing(8)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        bar.addWidget(self.status_label, 1)
        root.addLayout(bar)

        note = QLabel(
            "说明：api_hash 使用 Windows DPAPI 加密后保存在本机配置文件中，仅当前 Windows 用户可解密。"
            "每个账号的登录凭据保存在独立 Session 文件中。请遵守 Telegram 平台规则，"
            "本软件不会绕过任何限流或反垃圾机制；建议间隔不低于 5 秒，控制发送频率。"
            "若登录时长时间“正在处理”或提示网络失败，请在上方启用并填写本机代理："
            "v2rayN 通常为 socks5 / 127.0.0.1 / 10808，Clash 通常为 socks5 / 127.0.0.1 / 7890。")
        note.setWordWrap(True)
        note.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(note)
        root.addStretch(1)

        self.btn_save.clicked.connect(self.save)
        self.btn_test_proxy.clicked.connect(self.test_proxy)
        self.btn_show.clicked.connect(self.toggle_echo)
        self.btn_check_update.clicked.connect(self.check_updates)
        self.btn_release_page.clicked.connect(self.open_release_page)
        self.load()

    def load(self):
        s = self.backend.settings
        self.api_id.setValue(int(s.get("api_id", 0)))
        self.api_hash.setText(s.get("api_hash", ""))
        self.min_interval.setValue(float(s.get("min_interval", 5)))
        self.max_interval.setValue(float(s.get("max_interval", 15)))
        self.proxy_enabled.setChecked(bool(s.get("proxy_enabled", False)))
        idx = self.proxy_type.findText(s.get("proxy_type", "socks5"))
        self.proxy_type.setCurrentIndex(max(0, idx))
        self.proxy_host.setText(s.get("proxy_host", "127.0.0.1"))
        self.proxy_port.setValue(int(s.get("proxy_port", 10808)))
        self.proxy_username.setText(s.get("proxy_username", ""))
        self.proxy_password.setText(s.get("proxy_password", ""))
        idx = self.theme_box.findData(s.get("theme", "light"))
        self.theme_box.setCurrentIndex(max(0, idx))
        self.close_to_tray.setChecked(bool(s.get("close_to_tray", True)))
        self.autostart_box.setChecked(autostart.is_enabled() or bool(s.get("autostart", False)))
        self.start_minimized.setChecked(bool(s.get("start_minimized", False)))
        self.auto_restore.setChecked(bool(s.get("auto_restore", True)))
        self.update_version.setText(f"v{__version__}")
        last = s.get("last_update_check", "")
        self.update_time.setText(last or "—")
        latest = s.get("last_update_version", "")
        self.update_latest.setText(latest or "—")
        self._update_status()

    def _update_status(self):
        if self.backend.settings.get("api_id") and self.backend.settings.get("api_hash"):
            self.status_label.setText("当前状态：API 凭据已配置。")
            self.status_label.setStyleSheet(f"color:{theme.SUCCESS};")
        else:
            self.status_label.setText("当前状态：尚未配置 API 凭据，无法登录账号。")
            self.status_label.setStyleSheet(f"color:{theme.DANGER};")

    def toggle_echo(self):
        self.api_hash.setEchoMode(
            QLineEdit.Normal if self.api_hash.echoMode() == QLineEdit.Password
            else QLineEdit.Password)

    def save(self):
        if self.max_interval.value() < self.min_interval.value():
            QMessageBox.warning(self, "提示", "最大间隔不能小于最小间隔。")
            return
        s = self.backend.settings
        old_theme = s.get("theme", "light")
        s["api_id"] = self.api_id.value()
        s["api_hash"] = self.api_hash.text().strip()
        s["min_interval"] = self.min_interval.value()
        s["max_interval"] = self.max_interval.value()
        s["proxy_enabled"] = self.proxy_enabled.isChecked()
        s["proxy_type"] = self.proxy_type.currentText()
        s["proxy_host"] = self.proxy_host.text().strip()
        s["proxy_port"] = self.proxy_port.value()
        s["proxy_username"] = self.proxy_username.text().strip()
        s["proxy_password"] = self.proxy_password.text()
        s["theme"] = self.theme_box.currentData()
        s["close_to_tray"] = self.close_to_tray.isChecked()
        s["start_minimized"] = self.start_minimized.isChecked()
        s["auto_restore"] = self.auto_restore.isChecked()
        want_autostart = self.autostart_box.isChecked()
        ok, msg = autostart.set_enabled(want_autostart)
        s["autostart"] = want_autostart and ok
        save_config(s)
        self.backend.apply_credentials()
        self.backend.apply_proxy()
        self._update_status()
        self.backend.log("info", "设置", "设置已保存（api_hash 已加密存储）")
        theme_changed = old_theme != s["theme"]
        QMessageBox.information(
            self, "保存成功",
            "设置已保存。" + ("\n界面主题将在下次启动时生效。" if theme_changed else "")
            + ("" if ok else f"\n开机启动设置失败：{msg}"))

    def test_proxy(self):
        """按当前表单填写的代理参数，实测能否连通 Telegram 服务器。"""
        from ..core.tg_manager import preflight_proxy
        if not self.proxy_enabled.isChecked():
            QMessageBox.information(self, "提示", "请先勾选“启用代理”再测试。")
            return
        host = self.proxy_host.text().strip() or "127.0.0.1"
        proxy = {
            "proxy_type": self.proxy_type.currentText(),
            "addr": host,
            "port": self.proxy_port.value(),
            "rdns": True,
        }
        if self.proxy_username.text().strip():
            proxy["username"] = self.proxy_username.text().strip()
            proxy["password"] = self.proxy_password.text()
        self.btn_test_proxy.setEnabled(False)
        self.btn_test_proxy.setText("测试中…")

        def work():
            return asyncio.run(preflight_proxy(proxy, timeout=12))

        def done(result, error):
            self.btn_test_proxy.setEnabled(True)
            self.btn_test_proxy.setText("测试代理")
            target = f"{proxy['proxy_type']} / {host} / {proxy['port']}"
            if error is None:
                self.backend.log("info", "设置", f"代理测试成功：{target}")
                QMessageBox.information(
                    self, "代理可用",
                    f"已通过 {target} 成功连接 Telegram 服务器。\n"
                    "请点“保存设置”，然后重新添加/登录账号。")
            else:
                msg = str(error)
                self.backend.log("error", "设置", f"代理测试失败：{msg}")
                QMessageBox.warning(self, "代理不可用", msg)

        self.backend.run_bg(work, done)

    def check_updates(self):
        """立即检查内置更新源；有新版本时弹出升级对话框。"""
        self.btn_check_update.setEnabled(False)
        self.update_state.setText("正在检查…")
        self.update_state.setStyleSheet(theme.MUTED_QSS + ";font-size:12px;")

        def on_result(result, error):
            self.btn_check_update.setEnabled(True)
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            s = self.backend.settings
            s["last_update_check"] = now
            self.update_time.setText(now)
            if error is not None:
                self.update_state.setText(f"检查失败：{error}")
                self.update_state.setStyleSheet(f"color:{theme.DANGER};font-size:12px;")
                return
            if result is None:
                s["last_update_version"] = __version__
                self.update_latest.setText(f"v{__version__}（已是最新）")
                self.update_state.setText("当前已是最新正式版本")
                self.update_state.setStyleSheet(f"color:{theme.SUCCESS};font-size:12px;")
            else:
                s["last_update_version"] = result.version
                self.update_latest.setText(f"v{result.version}")
                self.update_state.setText(
                    f"发现新版本 v{result.version}（{result.asset_name}），可点击检查更新升级")
                self.update_state.setStyleSheet(f"color:{theme.PRIMARY};font-size:12px;")
            save_config(s)

        run_update_check(self, self.backend, silent=False, on_result=on_result)

    def open_release_page(self):
        QDesktopServices.openUrl(QUrl(f"https://github.com/{BUILTIN_REPO}/releases"))

    def on_event(self, event_type: str, payload: dict):
        pass
