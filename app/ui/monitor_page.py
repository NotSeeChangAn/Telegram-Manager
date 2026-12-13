"""连接监控：账号连接状态、时间线、未读数、异常原因与后台健康检查。"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QListWidget,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import theme
from .widgets import (
    AUTH_STATE_TEXT, CONNECT_STATE_TEXT, STATUS_TEXT, account_label,
    mask_phone, short_time,
)


class MonitorPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.account_ids: list[int] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("连接监控")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("客户端连接、登录状态与 Telegram 在线情况分开显示，掉线自动重连并留痕")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch(1)
        self.btn_refresh = QPushButton("立即刷新")
        self.btn_health = QPushButton("后台健康检查")
        head.addWidget(self.btn_refresh)
        head.addWidget(self.btn_health)
        root.addLayout(head)

        self.health_label = QLabel("")
        self.health_label.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(self.health_label)

        self.table = QTableWidget(0, 12)
        self.table.setHorizontalHeaderLabels([
            "账号", "备注", "手机号", "运行状态", "客户端连接", "登录状态",
            "最近连接", "最近断开", "未读", "最新消息", "自动重连", "异常原因"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        for col, width in ((0, 38), (1, 82), (2, 118), (3, 84), (4, 84), (5, 76),
                           (6, 104), (7, 104), (8, 40), (10, 62), (11, 120)):
            self.table.setColumnWidth(col, width)
        root.addWidget(self.table, 3)

        root.addWidget(QLabel("连接历史（选中账号）"))
        self.history = QListWidget()
        self.history.setMaximumHeight(180)
        root.addWidget(self.history, 1)

        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_health.clicked.connect(self.check_health)
        self.table.itemSelectionChanged.connect(self.load_history)

        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def refresh(self):
        db = self.backend.db
        accounts = db.list_accounts()
        self.account_ids = [a["id"] for a in accounts]
        self.table.blockSignals(True)
        self.table.setRowCount(len(accounts))
        for r, a in enumerate(accounts):
            latest = db.latest_message(a["id"])
            latest_text = ""
            if latest:
                latest_text = f"{latest['sender_name']}：{(latest['text'] or '')[:28]}"
            values = [
                str(a["id"]), a["label"], mask_phone(a["phone"]),
                STATUS_TEXT.get(a["status"], a["status"]),
                CONNECT_STATE_TEXT.get(a["client_state"] or "", "未连接"),
                AUTH_STATE_TEXT.get(a["auth_state"], a["auth_state"]),
                short_time(a["last_connect_at"]), short_time(a["last_disconnect_at"]),
                str(db.unread_total(a["id"])), latest_text,
                "开启" if a["auto_reconnect"] else "关闭",
                (a["last_error"] or "")[:90],
            ]
            for c, text in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(str(text)))
            status = a["status"]
            if status == "online":
                self.table.item(r, 3).setForeground(theme.qcolor(theme.SUCCESS))
            elif status in ("disconnected", "auth_required", "stopped", "banned"):
                self.table.item(r, 3).setForeground(theme.qcolor(theme.DANGER))
        self.table.blockSignals(False)

    def load_history(self):
        rows = self.table.selectionModel().selectedRows()
        self.history.clear()
        if not rows:
            return
        r = rows[0].row()
        if r >= len(self.account_ids):
            return
        aid = self.account_ids[r]
        acc = self.backend.db.get_account(aid)
        events = self.backend.db.list_conn_events(aid, limit=60)
        self.history.addItem(f"{account_label(acc)} 的连接历史（最近 {len(events)} 条）")
        for e in events:
            state_text = STATUS_TEXT.get(e["state"], e["state"])
            self.history.addItem(f"{e['ts']}　{state_text}　{e['detail']}")

    def check_health(self):
        health = self.backend.health()
        ok = health["loop_alive"]
        self.health_label.setText(
            f"后台事件循环：{'运行中' if ok else '未运行'}　数据库：{'正常' if health['db_ok'] else '异常'}　"
            f"账号：{health['accounts']}（在线 {health['online']}）　"
            f"最近事件：{short_time(health['last_event_at']) or '—'}　检查时间：{health['checked_at']}")
        self.health_label.setStyleSheet(
            f"color:{theme.SUCCESS if ok else theme.DANGER};font-size:12px;")

    def on_event(self, event_type: str, payload: dict):
        if event_type in ("account_status", "new_message"):
            self.refresh()
            if event_type == "account_status":
                self.load_history()
