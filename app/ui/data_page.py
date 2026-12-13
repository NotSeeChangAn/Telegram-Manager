"""数据管理：加密导出、密码校验导入、导入前自动备份、迁移与本地快照。"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QMessageBox, QProgressBar, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from .. import __version__
from ..config import save_config
from ..core import backup as bk
from ..paths import app_dir, data_dir, set_custom_data_dir
from . import theme
from .widgets import human_size


class PasswordDialog(QDialog):
    def __init__(self, parent, title: str, need_confirm: bool = True,
                 show_proxy: bool = False, default_proxy: bool = True):
        super().__init__(parent)
        self.setWindowTitle(title)
        lay = QFormLayout(self)
        self.pwd = QLineEdit()
        self.pwd.setEchoMode(QLineEdit.Password)
        self.pwd.setPlaceholderText("至少 8 位，用于加密/解密备份")
        lay.addRow("备份密码：", self.pwd)
        self.pwd2 = None
        if need_confirm:
            self.pwd2 = QLineEdit()
            self.pwd2.setEchoMode(QLineEdit.Password)
            lay.addRow("再次输入：", self.pwd2)
        self.proxy_check = None
        if show_proxy:
            self.proxy_check = QCheckBox("包含代理配置（迁移到同样网络环境时勾选）")
            self.proxy_check.setChecked(default_proxy)
            lay.addRow("", self.proxy_check)
        note = QLabel("备份文件用 AES-256-GCM 加密，密钥由 Argon2id 从密码派生；"
                      "密码错误将无法恢复，请自行记牢。")
        note.setWordWrap(True)
        note.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        lay.addRow(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        lay.addRow(buttons)

    def _check(self):
        text = self.pwd.text()
        if len(text) < 8:
            QMessageBox.warning(self, "提示", "密码至少 8 位。")
            return
        if self.pwd2 is not None and text != self.pwd2.text():
            QMessageBox.warning(self, "提示", "两次输入的密码不一致。")
            return
        self.accept()


class ProgressDialog(QDialog):
    """不确定进度提示：后台线程只更新文本属性，界面定时读取。"""

    def __init__(self, parent, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._text = "准备中…"
        lay = QVBoxLayout(self)
        self.label = QLabel(self._text)
        self.label.setWordWrap(True)
        lay.addWidget(self.label)
        bar = QProgressBar()
        bar.setRange(0, 0)
        lay.addWidget(bar)
        self.setMinimumWidth(360)
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(lambda: self.label.setText(self._text))
        self.timer.start()

    def set_text(self, text: str):
        self._text = text

    def closeEvent(self, event):
        event.ignore()  # 由主流程关闭，避免中途误关


class DataPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("数据管理")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("加密备份账号与 Session、跨电脑迁移、导入保护与本地快照")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        # 导出
        card = QWidget()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        row1 = QHBoxLayout()
        self.btn_export = QPushButton("导出加密备份")
        theme.set_variant(self.btn_export, "primary")
        self.btn_import = QPushButton("从备份恢复")
        self.btn_open = QPushButton("打开数据目录")
        row1.addWidget(self.btn_export)
        row1.addWidget(self.btn_import)
        row1.addWidget(self.btn_open)
        row1.addStretch(1)
        lay.addLayout(row1)
        self.path_label = QLabel("")
        self.path_label.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        lay.addWidget(self.path_label)
        root.addWidget(card)

        # 本地快照
        snaps = QWidget()
        snap_lay = QVBoxLayout(snaps)
        snap_lay.setContentsMargins(0, 0, 0, 0)
        snap_lay.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(QLabel("本地自动快照（导入前保护 / 定期快照）"))
        head.addStretch(1)
        self.spin_days = QSpinBox()
        self.spin_days.setRange(0, 90)
        self.spin_days.setSuffix(" 天")
        self.spin_days.setToolTip("自动快照间隔，0 表示关闭")
        self.spin_keep = QSpinBox()
        self.spin_keep.setRange(1, 30)
        self.spin_keep.setSuffix(" 份")
        self.btn_snapshot = QPushButton("立即创建快照")
        self.btn_save_snap = QPushButton("保存设置")
        head.addWidget(QLabel("间隔"))
        head.addWidget(self.spin_days)
        head.addWidget(QLabel("保留"))
        head.addWidget(self.spin_keep)
        head.addWidget(self.btn_snapshot)
        head.addWidget(self.btn_save_snap)
        snap_lay.addLayout(head)
        self.snap_list = QListWidget()
        self.snap_list.setMaximumHeight(150)
        snap_lay.addWidget(self.snap_list)
        root.addWidget(snaps)

        # 数据目录
        dir_row = QHBoxLayout()
        self.dir_label = QLabel("")
        self.dir_label.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        self.btn_change_dir = QPushButton("更改数据目录")
        dir_row.addWidget(self.dir_label, 1)
        dir_row.addWidget(self.btn_change_dir)
        root.addLayout(dir_row)

        tip = QLabel(
            "迁移到另一台电脑：旧电脑导出加密备份 → 新电脑安装软件 → 数据管理页导入 → 输入密码 → "
            "程序自动备份现有数据并恢复账号；恢复后会重启并通过各账号真实连接检查状态。"
            "备份文件请自行保管，不要提交到 GitHub 或公开分享。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(tip)
        root.addStretch(1)

        self.btn_export.clicked.connect(self.export_backup)
        self.btn_import.clicked.connect(self.import_backup)
        self.btn_open.clicked.connect(self.open_data_dir)
        self.btn_snapshot.clicked.connect(self.make_snapshot)
        self.btn_save_snap.clicked.connect(self.save_snapshot_settings)
        self.btn_change_dir.clicked.connect(self.change_data_dir)
        self.load()
        self._maybe_auto_snapshot()

    # ---------------- 展示 ----------------
    def load(self):
        self.path_label.setText(f"当前数据目录：{data_dir()}")
        self.dir_label.setText(f"数据目录：{data_dir()}")
        self.spin_days.setValue(int(self.backend.settings.get("backup_auto_days", 7)))
        self.spin_keep.setValue(int(self.backend.settings.get("backup_keep", 5)))
        self.refresh_snapshots()

    def refresh_snapshots(self):
        self.snap_list.clear()
        items = bk.list_local_backups(data_dir())
        for it in items:
            self.snap_list.addItem(f"{it['name']}　{human_size(it['size'])}　{it['path']}")
        if not items:
            self.snap_list.addItem("暂无本地快照")

    # ---------------- 导出 ----------------
    def export_backup(self):
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        default = str(Path.home() / "Desktop" / f"TelegramManager_备份_{stamp}.tmbak")
        path, _ = QFileDialog.getSaveFileName(
            self, "导出加密备份", default, "加密备份 (*.tmbak *.zip);;所有文件 (*)")
        if not path:
            return
        dlg = PasswordDialog(self, "设置备份密码", need_confirm=True, show_proxy=True,
                             default_proxy=bool(self.backend.settings.get("backup_include_proxy", True)))
        if dlg.exec() != QDialog.Accepted:
            return
        pwd = dlg.pwd.text()
        include_proxy = bool(dlg.proxy_check.isChecked()) if dlg.proxy_check else True
        prog = ProgressDialog(self, "正在导出备份")
        result_box = {}

        def work():
            return bk.create_backup(Path(path), pwd, data_dir(),
                                    include_proxy=include_proxy,
                                    app_version=__version__,
                                    progress=prog.set_text)

        def done(result, error):
            prog.accept()
            prog.deleteLater()
            if error is not None:
                QMessageBox.warning(self, "导出失败", str(error))
                return
            self.backend.log("info", "数据", f"已导出加密备份：{result['path']}")
            QMessageBox.information(
                self, "导出完成",
                f"备份已保存：\n{result['path']}\n\n"
                f"大小：{human_size(result['size'])}\n账号：{result['counts'].get('accounts', 0)} 个\n"
                f"Session：{result['sessions']} 个\n\n"
                "迁移到新电脑时用“从备份恢复”导入，并输入同一个密码。")

        self.backend.run_bg(work, done)
        prog.exec()

    # ---------------- 导入 ----------------
    def import_backup(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择备份文件", str(Path.home() / "Desktop"),
            "加密备份 (*.tmbak *.zip);;所有文件 (*)")
        if not path:
            return
        try:
            info = bk.inspect_backup(Path(path))
        except bk.BackupError as e:
            QMessageBox.warning(self, "无法识别备份", str(e))
            return
        counts = info.get("counts") or {}
        ret = QMessageBox.question(
            self, "确认导入",
            f"备份信息：\n"
            f"创建时间：{info.get('created_at', '—')}\n"
            f"软件版本：v{info.get('app_version', '—')}\n"
            f"账号：{counts.get('accounts', 0)} 个　Session：{info.get('sessions', 0)} 个\n"
            f"消息：{counts.get('messages', 0)} 条\n\n"
            "导入会覆盖当前数据库、Session 与配置；当前数据会先自动快照到 backups 目录。\n"
            "确定继续吗？")
        if ret != QMessageBox.Yes:
            return
        dlg = PasswordDialog(self, "输入备份密码", need_confirm=False)
        if dlg.exec() != QDialog.Accepted:
            return
        pwd = dlg.pwd.text()
        if QMessageBox.question(self, "最后确认", "即将停止所有账号连接并恢复数据，完成后软件会自动重启。继续吗？") != QMessageBox.Yes:
            return

        self.backend.shutdown()
        prog = ProgressDialog(self, "正在恢复备份")
        result_box = {}

        def work():
            try:
                return bk.restore_backup(Path(path), pwd, data_dir(),
                                         progress=prog.set_text)
            finally:
                pass

        import threading
        error_box = {}

        def runner():
            try:
                result_box["result"] = work()
            except Exception as e:  # noqa: BLE001
                error_box["error"] = e

        t = threading.Thread(target=runner, daemon=True)
        t.start()

        def watch():
            if t.is_alive():
                return
            timer.stop()
            prog.accept()
            if "error" in error_box:
                QMessageBox.critical(self, "恢复失败", f"{error_box['error']}")
            else:
                r = result_box.get("result", {})
                QMessageBox.information(
                    self, "恢复完成",
                    f"账号：{r.get('accounts', 0)} 个　Session：{r.get('sessions', 0)} 个\n"
                    f"导入前备份：{r.get('safety_backup', '—')}\n\n"
                    "软件将重启，并在启动后自动重新连接已登录账号、检查真实连接状态。")
            self.restart_app()

        timer = QTimer(self)
        timer.setInterval(400)
        timer.timeout.connect(watch)
        timer.start()
        prog.exec()

    # ---------------- 快照 ----------------
    def make_snapshot(self):
        try:
            path = bk.auto_snapshot(data_dir(), keep=self.spin_keep.value())
        except bk.BackupError as e:
            QMessageBox.warning(self, "快照失败", str(e))
            return
        if path is None:
            QMessageBox.information(self, "提示", "还没有可备份的数据。")
            return
        self.backend.log("info", "数据", f"已创建本地快照：{path.name}")
        self.refresh_snapshots()
        QMessageBox.information(self, "快照完成", f"已保存到：\n{path}")

    def save_snapshot_settings(self):
        s = self.backend.settings
        s["backup_auto_days"] = self.spin_days.value()
        s["backup_keep"] = self.spin_keep.value()
        save_config(s)
        self.backend.log("info", "数据", "自动快照设置已保存")
        QMessageBox.information(self, "已保存", "自动快照设置已保存，下次启动按新设置执行。")

    def _maybe_auto_snapshot(self):
        """启动时检查距上次自动快照的天数，到期就静默创建一份。"""
        days = int(self.backend.settings.get("backup_auto_days", 7) or 0)
        if days <= 0:
            return
        folder = data_dir() / "backups"
        snaps = sorted([p for p in folder.iterdir() if p.is_dir() and p.name.startswith("auto_")]
                       ) if folder.is_dir() else []
        if snaps:
            try:
                last = datetime.strptime(snaps[-1].name.split("_", 1)[1], "%Y%m%d_%H%M%S")
                if (datetime.now() - last).days < days:
                    return
            except Exception:  # noqa: BLE001
                pass
        try:
            bk.auto_snapshot(data_dir(), keep=int(self.backend.settings.get("backup_keep", 5)))
            self.backend.log("info", "数据", "已按计划创建本地自动快照")
            self.refresh_snapshots()
        except Exception as e:  # noqa: BLE001
            self.backend.log("error", "数据", f"自动快照失败：{e}")

    # ---------------- 目录 ----------------
    def open_data_dir(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir())))

    def change_data_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择数据目录", str(app_dir()))
        if not path:
            return
        ret = QMessageBox.question(
            self, "更改数据目录",
            f"新的数据目录：\n{path}\n\n"
            "更改后需重启软件生效；现有数据不会自动搬过去，"
            "需要迁移请先用“导出加密备份”，再在新目录里恢复。继续吗？")
        if ret != QMessageBox.Yes:
            return
        set_custom_data_dir(path)
        self.backend.log("info", "数据", f"数据目录已设置为 {path}（重启生效）")
        QMessageBox.information(self, "已设置", "数据目录已更改，重启软件后生效。")

    def restart_app(self):
        """延迟重启：先让当前进程退出并释放单实例锁，再由独立进程拉起新窗口。"""
        try:
            if getattr(sys, "frozen", False):
                exe = sys.executable
                args = ""
            else:
                root = Path(__file__).resolve().parents[2]
                exe = sys.executable
                args = f' "{root / "main.py"}"'
            cmd = (f"Start-Sleep -Seconds 2; "
                   f"Start-Process -FilePath '{exe}' -ArgumentList '{args.strip()}' "
                   f"-WorkingDirectory '{app_dir()}'")
            subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except Exception:  # noqa: BLE001
            pass
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    def on_event(self, event_type: str, payload: dict):
        pass
