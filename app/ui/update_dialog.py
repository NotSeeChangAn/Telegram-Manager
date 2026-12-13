"""更新对话框：展示版本说明、下载进度，并触发替换重启。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressDialog, QPushButton, QVBoxLayout,
)

from .. import __version__
from ..core import updater
from . import theme


class _PrepareThread(QThread):
    """后台完成下载、校验、解压，避免界面卡死。"""

    progressed = Signal(int, int)
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, info: updater.UpdateInfo, parent=None):
        super().__init__(parent)
        self.info = info

    def run(self):
        try:
            src = updater.prepare_update(
                self.info, lambda done, total: self.progressed.emit(done, total))
            self.succeeded.emit(str(src))
        except updater.UpdateError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"更新失败：{e}")


class UpdateDialog(QDialog):
    def __init__(self, parent, backend, info: updater.UpdateInfo):
        super().__init__(parent)
        self.backend = backend
        self.info = info
        self._thread: _PrepareThread | None = None
        self._progress: QProgressDialog | None = None

        self.setWindowTitle("发现新版本")
        self.setMinimumWidth(560)
        theme.apply(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(10)

        head = QLabel(f"v{__version__}  →  {info.version}")
        head.setStyleSheet(f"font-size:18px;font-weight:700;color:{theme.TEXT};")
        lay.addWidget(head)

        meta = f"安装包：{info.asset_name}"
        if info.asset_size:
            meta += f"（{info.asset_size / 1024 / 1024:.1f} MB）"
        if info.published_at:
            meta += f"    发布时间：{info.published_at[:10]}"
        meta_label = QLabel(meta)
        meta_label.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        lay.addWidget(meta_label)

        if updater.LAST_SSL_NOTE:
            ssl_note = QLabel(updater.LAST_SSL_NOTE)
            ssl_note.setWordWrap(True)
            ssl_note.setStyleSheet(f"color:#b45309;font-size:12px;")
            lay.addWidget(ssl_note)

        lay.addWidget(QLabel("更新说明："))
        notes = QPlainTextEdit(info.notes or "（该版本没有填写说明）")
        notes.setReadOnly(True)
        notes.setMinimumHeight(160)
        lay.addWidget(notes)

        tip = QLabel(
            "更新时会自动下载并校验安装包，程序退出后覆盖程序文件并重新启动；"
            "data 目录（账号、群组、素材、数据库、Session）不会被改动。"
            if updater.is_frozen() else
            "当前是源码运行模式，不会自动替换文件；可打开 Release 页面手动下载。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        lay.addWidget(tip)

        bar = QHBoxLayout()
        bar.addStretch(1)
        btn_page = QPushButton("打开下载页")
        btn_later = QPushButton("稍后")
        self.btn_update = QPushButton("立即更新")
        theme.set_variant(self.btn_update, "primary")
        bar.addWidget(btn_page)
        bar.addWidget(btn_later)
        bar.addWidget(self.btn_update)
        lay.addLayout(bar)

        btn_page.clicked.connect(self._open_page)
        btn_later.clicked.connect(self.reject)
        self.btn_update.clicked.connect(self._start)

    # ---------- 动作 ----------
    def _open_page(self):
        if self.info.page_url:
            QDesktopServices.openUrl(QUrl(self.info.page_url))

    def _start(self):
        if not updater.is_frozen():
            self._open_page()
            QMessageBox.information(
                self, "源码运行",
                "当前不是打包后的 EXE，无法自动替换。已为你打开 Release 下载页，"
                "可手动下载最新安装包。")
            return
        try:
            updater.ensure_writable(updater.target_dir())
        except updater.UpdateError as e:
            QMessageBox.warning(self, "无法更新", str(e))
            return

        self.btn_update.setEnabled(False)
        self._progress = QProgressDialog(self)
        self._progress.setWindowTitle("正在更新")
        self._progress.setLabelText("正在下载安装包…")
        self._progress.setRange(0, 0)  # 未知总大小时显示忙碌状态
        self._progress.setCancelButton(None)
        self._progress.setWindowModality(Qt.WindowModal)
        self._progress.setMinimumDuration(0)
        self._progress.show()

        self._thread = _PrepareThread(self.info, self)
        self._thread.progressed.connect(self._on_progress)
        self._thread.succeeded.connect(self._on_ready)
        self._thread.failed.connect(self._on_failed)
        self._thread.start()

    def _on_progress(self, done: int, total: int):
        if self._progress is None:
            return
        if total > 0:
            pct = min(100, int(done * 100 / total))
            self._progress.setRange(0, 100)
            self._progress.setValue(pct)
            self._progress.setLabelText(
                f"正在下载安装包… {done / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MB")
        else:
            self._progress.setLabelText(f"正在下载安装包… {done / 1024 / 1024:.1f} MB")

    def _on_ready(self, source: str):
        if self._thread is not None:
            self._thread.wait(2000)  # 确保下载线程已退出再关窗
        self._close_progress()
        install_dir = updater.target_dir()
        exe_name = Path(sys.executable).name
        try:
            updater.launch_replacement(install_dir, Path(source), exe_name, os.getpid())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(
                self, "更新失败",
                f"无法启动替换程序：{e}\n安装包已下载到：\n{source}")
            return
        self.backend.log("info", "更新", f"已准备更新到 {self.info.version}，程序即将重启")
        QMessageBox.information(
            self, "更新就绪",
            "安装包已下载并校验完成。点击“确定”后程序将退出，"
            "自动完成文件替换并重新启动，通常需要数秒，请不要手动结束进程。")
        self.accept()
        win = self.window()
        if win is not None:
            win.close()

    def _on_failed(self, message: str):
        if self._thread is not None:
            self._thread.wait(2000)
        self._close_progress()
        self.btn_update.setEnabled(True)
        self.backend.log("error", "更新", message)
        QMessageBox.warning(self, "更新失败", message)

    def _close_progress(self):
        if self._progress is not None:
            self._progress.close()
            self._progress.deleteLater()
            self._progress = None


def run_update_check(parent, backend, silent: bool = False, on_result=None):
    """供启动流程与设置页复用；silent=True 时只在发现新版本时弹窗。

    更新仓库内置在程序中（updater.BUILTIN_REPO），不再需要用户填写。
    on_result(result, error)：无论结果如何都会回调，供设置页展示检查状态。
    """
    repo = updater.builtin_repo()
    if not repo:
        if not silent:
            QMessageBox.information(
                parent, "未配置更新源",
                "内置更新仓库地址无效，请检查程序版本或联系发布者。")
        if on_result is not None:
            on_result(None, updater.UpdateError("内置更新仓库地址无效"))
        return
    existing = getattr(parent, "_update_dialog", None)
    if existing is not None and existing.isVisible():
        return

    def work():
        return updater.check_update(repo, __version__)

    def done(result, error):
        if on_result is not None:
            try:
                on_result(result, error)
            except Exception:  # noqa: BLE001
                pass
        if error is not None:
            message = str(error)
            backend.log("warning", "更新", f"检查更新失败：{message}")
            if not silent:
                QMessageBox.warning(parent, "检查更新失败", message)
            return
        if result is None:
            backend.log("info", "更新", f"当前已是最新版本 v{__version__}")
            if not silent:
                QMessageBox.information(
                    parent, "已是最新版本", f"当前版本 v{__version__} 已是最新。")
            return
        backend.log("info", "更新", f"发现新版本 {result.version}")
        dlg = UpdateDialog(parent, backend, result)
        parent._update_dialog = dlg
        dlg.exec()

    backend.run_bg(work, done)
