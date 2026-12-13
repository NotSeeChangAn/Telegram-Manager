"""日志中心：实时运行日志，按级别筛选，可清空。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from . import theme
from .widgets import fill_table, make_table

LEVEL_TEXT = {"info": "信息", "warning": "警告", "error": "错误"}


class LogsPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("日志中心")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("运行日志按级别筛选，便于排查失败原因")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("级别："))
        self.level_combo = QComboBox()
        self.level_combo.addItem("全部", None)
        self.level_combo.addItem("信息", "info")
        self.level_combo.addItem("警告", "warning")
        self.level_combo.addItem("错误", "error")
        bar.addWidget(self.level_combo)
        self.btn_refresh = QPushButton("刷新")
        theme.set_variant(self.btn_refresh, "primary")
        self.btn_clear = QPushButton("清空日志")
        theme.set_variant(self.btn_clear, "danger")
        bar.addWidget(self.btn_refresh)
        bar.addWidget(self.btn_clear)
        bar.addStretch(1)
        root.addLayout(bar)

        self.table = make_table(["时间", "级别", "来源", "内容"])
        root.addWidget(self.table, 1)

        self.level_combo.currentIndexChanged.connect(self.refresh)
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_clear.clicked.connect(self.clear_logs)
        self.refresh()

    def refresh(self):
        logs = self.backend.db.list_logs(limit=1000,
                                         level=self.level_combo.currentData())
        rows = [[lg["ts"], LEVEL_TEXT.get(lg["level"], lg["level"]),
                 lg["source"], lg["message"]] for lg in logs]
        fill_table(self.table, rows)

    def clear_logs(self):
        ret = QMessageBox.question(self, "清空日志", "确定清空全部日志记录？")
        if ret == QMessageBox.Yes:
            self.backend.db.clear_logs()
            self.refresh()

    def on_event(self, event_type: str, payload: dict):
        if event_type == "log":
            level_filter = self.level_combo.currentData()
            if level_filter is None or payload.get("level") == level_filter:
                self.table.insertRow(0)
                from PySide6.QtWidgets import QTableWidgetItem
                from datetime import datetime
                values = [datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                          LEVEL_TEXT.get(payload.get("level", ""), payload.get("level", "")),
                          payload.get("source", ""), payload.get("message", "")]
                for c, v in enumerate(values):
                    self.table.setItem(0, c, QTableWidgetItem(str(v)))
                if self.table.rowCount() > 1000:
                    self.table.removeRow(self.table.rowCount() - 1)