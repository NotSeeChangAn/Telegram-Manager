"""首页：账号总数、在线数、未读消息、异常账号与最近消息/动态。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget,
)

from . import theme
from .widgets import PEER_TYPE_TEXT, short_time


class StatCard(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("statCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(6)
        self.title = QLabel(title)
        self.title.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        self.value = QLabel("0")
        self.value.setStyleSheet(f"color:{theme.TEXT};font-size:28px;font-weight:700;")
        lay.addWidget(self.title)
        lay.addWidget(self.value)
        theme.add_shadow(self, blur=24, dy=4, alpha=18)


def section_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(theme.CARD_TITLE_QSS)
    return label


class HomePage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("首页")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("账号连接、未读消息与最近动态总览")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch(1)
        self.btn_refresh = QPushButton("刷新统计")
        self.btn_refresh.clicked.connect(self.refresh)
        head.addWidget(self.btn_refresh)
        root.addLayout(head)

        cards = QHBoxLayout()
        cards.setSpacing(14)
        self.card_total = StatCard("账号总数")
        self.card_online = StatCard("在线账号")
        self.card_unread = StatCard("未读消息")
        self.card_abnormal = StatCard("异常 / 掉线账号")
        for c in (self.card_total, self.card_online, self.card_unread, self.card_abnormal):
            cards.addWidget(c)
        root.addLayout(cards)

        tip = QLabel(
            "使用流程：设置页填写 API 凭据 → 账号管理添加并登录账号（验证码或二维码）→ "
            "消息中心查看与回复消息 → 数据管理导出加密备份。关闭界面后账号仍在后台运行。")
        tip.setWordWrap(True)
        tip.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        root.addWidget(tip)

        root.addWidget(section_label("最近消息"))
        self.msg_list = QListWidget()
        self.msg_list.setWordWrap(True)
        self.msg_list.setMaximumHeight(190)
        root.addWidget(self.msg_list)

        root.addWidget(section_label("最近动态"))
        self.log_list = QListWidget()
        root.addWidget(self.log_list, 1)

        self.refresh()

    def refresh(self):
        db = self.backend.db
        accounts = db.list_accounts()
        online = sum(1 for a in accounts if a["status"] == "online")
        unread = sum(db.unread_total(a["id"]) for a in accounts)
        abnormal = sum(1 for a in accounts
                       if a["auth_state"] == "logged_in" and a["status"] != "online"
                       and a["status"] != "stopped")
        self.card_total.value.setText(str(len(accounts)))
        self.card_online.value.setText(str(online))
        self.card_unread.value.setText(str(unread))
        self.card_abnormal.value.setText(str(abnormal))

        self.msg_list.clear()
        convs = db.list_conversations(limit=10)
        for c in convs:
            acc = db.get_account(c["account_id"]) or {}
            name = acc.get("label") or acc.get("nickname") or f"账号{c['account_id']}"
            ptype = PEER_TYPE_TEXT.get(c["peer_type"], c["peer_type"])
            unread_text = f" [{c['unread']} 未读]" if c["unread"] else ""
            item_text = (f"{c['title'] or '（无标题）'}　{ptype}　{name}{unread_text}\n"
                         f"{short_time(c['last_msg_at'])}  {(c['last_msg_text'] or '')[:90]}")
            from PySide6.QtCore import QSize
            from PySide6.QtWidgets import QListWidgetItem
            item = QListWidgetItem(item_text)
            item.setSizeHint(QSize(0, 54))
            self.msg_list.addItem(item)
        if not convs:
            self.msg_list.addItem("暂无消息；账号连上后收到的私聊/群组/频道消息会显示在这里。")

        self.log_list.clear()
        for lg in db.list_logs(limit=30):
            self.log_list.addItem(f"[{lg['ts']}] [{lg['level']}] {lg['source']}：{lg['message']}")

    def on_event(self, event_type: str, payload: dict):
        if event_type in ("log", "task_progress", "account_status", "new_message"):
            self.refresh()
