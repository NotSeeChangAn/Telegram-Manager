"""消息中心：统一查看各账号会话、实时接收、搜索、查看上下文与回复。

数据全部来自 Telethon 真实事件与真实 API：
- 新消息由后台事件处理器写入数据库，页面通过事件刷新；
- 打开会话时按需向 Telegram 拉取历史（不依赖本地缓存猜测）；
- 回复调用官方 send_message，失败原因如实显示。
"""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter, QTextEdit,
    QVBoxLayout, QWidget,
)

from ..paths import media_dir
from . import theme
from .widgets import (
    PEER_TYPE_TEXT, account_label, human_size, mask_phone, short_time,
)


class MessagesCenterPage(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.convs: list[dict] = []
        self.msgs: list[dict] = []
        self.current_conv: dict | None = None
        self._loading_history = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("消息中心")
        title.setStyleSheet(theme.PAGE_TITLE_QSS)
        subtitle = QLabel("所有账号的私聊、群组、频道消息统一查看与回复（实时接收）")
        subtitle.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        root.addLayout(titles)

        # 筛选栏
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.combo_account = QComboBox()
        self.combo_account.setMinimumWidth(160)
        self.combo_account.addItem("全部账号", None)
        self.combo_type = QComboBox()
        self.combo_type.addItem("全部类型", None)
        for key, label in PEER_TYPE_TEXT.items():
            self.combo_type.addItem(label, key)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索会话标题或消息内容…")
        self.search.setClearButtonEnabled(True)
        self.btn_sync = QPushButton("同步会话")
        self.btn_refresh = QPushButton("刷新")
        for w in (self.combo_account, self.combo_type, self.search,
                  self.btn_sync, self.btn_refresh):
            bar.addWidget(w)
        bar.setStretch(2, 1)
        root.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)

        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(6)
        self.conv_list = QListWidget()
        self.conv_list.setWordWrap(True)
        left_lay.addWidget(self.conv_list, 1)
        self.conv_hint = QLabel("")
        self.conv_hint.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        left_lay.addWidget(self.conv_hint)
        split.addWidget(left)

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(8)
        self.chat_title = QLabel("请选择左侧会话")
        self.chat_title.setStyleSheet(theme.CARD_TITLE_QSS + "font-size:14px;")
        right_lay.addWidget(self.chat_title)
        self.chat_meta = QLabel("消息来自 Telegram 真实会话，未读数随新消息自动更新")
        self.chat_meta.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        right_lay.addWidget(self.chat_meta)

        self.msg_list = QListWidget()
        self.msg_list.setWordWrap(True)
        self.msg_list.setSelectionMode(QAbstractItemView.SingleSelection)
        right_lay.addWidget(self.msg_list, 1)

        msg_bar = QHBoxLayout()
        msg_bar.setSpacing(8)
        self.btn_earlier = QPushButton("加载更早")
        self.btn_mark_read = QPushButton("标记已读")
        self.btn_download = QPushButton("下载附件")
        for b in (self.btn_earlier, self.btn_mark_read, self.btn_download):
            msg_bar.addWidget(b)
        msg_bar.addStretch(1)
        self.msg_hint = QLabel("")
        self.msg_hint.setStyleSheet(theme.MUTED_QSS + "font-size:12px;")
        msg_bar.addWidget(self.msg_hint)
        right_lay.addLayout(msg_bar)

        reply_row = QHBoxLayout()
        reply_row.setSpacing(8)
        self.reply = QTextEdit()
        self.reply.setPlaceholderText("输入回复内容…（Enter 换行，Ctrl+Enter 发送）")
        self.reply.setMaximumHeight(96)
        self.btn_send = QPushButton("发送")
        theme.set_variant(self.btn_send, "primary")
        self.btn_send.setFixedHeight(36)
        reply_row.addWidget(self.reply, 1)
        reply_row.addWidget(self.btn_send)
        right_lay.addLayout(reply_row)

        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        root.addWidget(split, 1)

        self.combo_account.currentIndexChanged.connect(self.refresh)
        self.combo_type.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_sync.clicked.connect(self.sync_all)
        self.conv_list.currentRowChanged.connect(self.open_conversation)
        self.btn_earlier.clicked.connect(lambda: self.load_history(earlier=True))
        self.btn_mark_read.clicked.connect(self.mark_read)
        self.btn_download.clicked.connect(self.download_media)
        self.btn_send.clicked.connect(self.send_reply)
        self.reply.installEventFilter(self)

        self.refresh_accounts()
        self.refresh()

    # ---------------- 基础 ----------------
    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.reply and event.type() == QEvent.KeyPress:
            ctrl = bool(event.modifiers() & Qt.ControlModifier)
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and ctrl:
                self.send_reply()
                return True
        return super().eventFilter(obj, event)

    def refresh_accounts(self):
        current = self.combo_account.currentData()
        self.combo_account.blockSignals(True)
        self.combo_account.clear()
        self.combo_account.addItem("全部账号", None)
        for a in self.backend.db.list_accounts():
            self.combo_account.addItem(
                f"{account_label(a)}（{mask_phone(a['phone'])}）", a["id"])
        idx = self.combo_account.findData(current)
        self.combo_account.setCurrentIndex(max(0, idx))
        self.combo_account.blockSignals(False)

    def refresh(self):
        db = self.backend.db
        aid = self.combo_account.currentData()
        ptype = self.combo_type.currentData()
        keyword = self.search.text().strip()
        convs = db.list_conversations(account_id=aid, peer_type=ptype,
                                     keyword="", limit=400)
        if keyword:
            matched = {m["conv_id"] for m in db.search_messages(
                keyword, account_id=aid, limit=500)}
            for c in convs:
                if c["id"] in matched:
                    c["_hit"] = True
            convs = [c for c in convs
                     if c["id"] in matched or keyword.lower() in
                     (c["title"] or "").lower()]
        self.convs = convs
        accounts = {a["id"]: a for a in db.list_accounts()}
        self.conv_list.blockSignals(True)
        self.conv_list.clear()
        for c in convs:
            acc = accounts.get(c["account_id"])
            name = account_label(acc) if acc else f"账号{c['account_id']}"
            unread = int(c["unread"] or 0)
            prefix = f"[{unread}] " if unread else ""
            head = f"{prefix}{c['title'] or c['peer_id']}"
            kind = PEER_TYPE_TEXT.get(c["peer_type"], c["peer_type"])
            time_text = short_time(c["last_msg_at"])
            summary = (c["last_msg_text"] or "").replace("\n", " ")
            if len(summary) > 46:
                summary = summary[:46] + "…"
            item = QListWidgetItem(
                f"{head}　{kind}　{time_text}\n{name}：{summary}")
            item.setData(Qt.UserRole, c["id"])
            self.conv_list.addItem(item)
        self.conv_list.blockSignals(False)
        self.conv_hint.setText(
            f"共 {len(convs)} 个会话" + ("（含消息命中）" if keyword else ""))
        if self.current_conv is not None:
            self.select_conv_by_id(self.current_conv["id"])

    def select_conv_by_id(self, conv_id: int):
        for i in range(self.conv_list.count()):
            if self.conv_list.item(i).data(Qt.UserRole) == conv_id:
                self.conv_list.setCurrentRow(i)
                return

    # ---------------- 会话 ----------------
    def open_conversation(self, row: int):
        if row < 0 or row >= len(self.convs):
            return
        conv = self.convs[row]
        self.current_conv = conv
        accounts = {a["id"]: a for a in self.backend.db.list_accounts()}
        acc = accounts.get(conv["account_id"])
        kind = PEER_TYPE_TEXT.get(conv["peer_type"], conv["peer_type"])
        self.chat_title.setText(f"{conv['title']}　（{kind}）")
        self.chat_meta.setText(
            f"账号：{account_label(acc)}　未读：{conv['unread']}　"
            f"最近消息：{conv['last_msg_at'] or '—'}")
        self.load_local_messages()
        if not self.msgs:
            self.load_history()

    def load_local_messages(self):
        if self.current_conv is None:
            return
        self.msgs = list(reversed(self.backend.db.list_messages(
            self.current_conv["id"], limit=120)))
        self.render_messages()

    def render_messages(self):
        self.msg_list.clear()
        for m in self.msgs:
            when = m["msg_date"] or m["received_at"]
            who = m["sender_name"] or ("我" if m["is_out"] else "")
            prefix = "我" if m["is_out"] else who
            text = (m["text"] or "").replace("\n", " ⏎ ")
            media = ""
            if m["media_type"]:
                media = f"　[{m['media_type']}"
                if m["media_name"]:
                    media += f" {m['media_name']}"
                media += "]"
            item = QListWidgetItem(f"{prefix}　{when}{media}\n{text}")
            item.setData(Qt.UserRole, m["id"])
            if m["is_out"]:
                item.setForeground(Qt.darkBlue)
            self.msg_list.addItem(item)
        if self.msgs:
            self.msg_list.scrollToBottom()
        self.msg_hint.setText(f"{len(self.msgs)} 条消息")

    def load_history(self, earlier: bool = False):
        """从 Telegram 拉取历史消息（真实 API）。"""
        conv = self.current_conv
        if conv is None or self._loading_history:
            return
        before = self.msgs[0]["msg_id"] if (earlier and self.msgs) else None
        limit = 40 if earlier else 30
        acc = self.backend.db.get_account(conv["account_id"])
        if acc is None or acc["status"] not in ("online", "connecting", "reconnecting"):
            self.msg_hint.setText("账号未连接，暂不拉取历史（可先连接账号）")
            return
        mgr = self.backend.mgr
        aid = conv["account_id"]
        peer = conv["peer_id"]
        self._loading_history = True
        self.msg_hint.setText("正在从 Telegram 拉取消息…")

        def work():
            h = mgr.get_handle(aid)
            return mgr.run(h.fetch_messages(peer, limit=limit, before_id=before), 90)

        def done(result, error):
            self._loading_history = False
            if error is not None:
                self.msg_hint.setText(f"拉取失败：{error}")
                return
            self.backend.ingest_history(aid, conv, result or [])
            if self.current_conv and self.current_conv["id"] == conv["id"]:
                self.load_local_messages()
            self.msg_hint.setText(f"已同步 {len(result or [])} 条消息")

        self.backend.run_bg(work, done)

    def sync_all(self):
        """同步所选范围内已连接账号的会话列表与未读数。"""
        db = self.backend.db
        aid = self.combo_account.currentData()
        accounts = db.list_accounts()
        targets = [a for a in accounts
                   if (aid is None or a["id"] == aid) and a["status"] == "online"]
        if not targets:
            QMessageBox.information(self, "提示", "当前没有已连接的账号可同步。")
            return
        mgr = self.backend.mgr
        self.btn_sync.setEnabled(False)
        self.btn_sync.setText("同步中…")

        def work():
            total = 0
            for a in targets:
                try:
                    convs = mgr.run(mgr.get_handle(a["id"]).sync_conversations(120), 180)
                except Exception as e:  # noqa: BLE001
                    self.backend.log("error", "消息", f"账号 {a['id']} 同步会话失败：{e}")
                    continue
                for c in convs:
                    db.upsert_conversation(
                        a["id"], c["peer_id"], c["peer_type"], c["title"],
                        c["username"], c["unread"], c["last_msg_id"],
                        c["last_msg_at"], c["last_msg_text"], c["last_sender"])
                total += len(convs)
            return total

        def done(result, error):
            self.btn_sync.setEnabled(True)
            self.btn_sync.setText("同步会话")
            if error is not None:
                QMessageBox.warning(self, "同步失败", str(error))
            else:
                self.backend.log("info", "消息", f"同步 {len(targets)} 个账号会话，共 {result} 个")
            self.refresh()

        self.backend.run_bg(work, done)

    def mark_read(self):
        conv = self.current_conv
        if conv is None:
            return
        mgr = self.backend.mgr
        aid, peer = conv["account_id"], conv["peer_id"]
        self.backend.db.set_conversation_unread(conv["id"], 0)
        self.conv_hint.setText("已标记为已读")

        def work():
            h = mgr.get_handle(aid)
            mgr.run(h.mark_read(peer), 60)
            return True

        def done(result, error):
            if error is not None:
                self.backend.log("error", "消息", f"标记已读失败：{error}")
            self.refresh()

        self.backend.run_bg(work, done)

    def send_reply(self):
        conv = self.current_conv
        if conv is None:
            QMessageBox.information(self, "提示", "请先选择会话。")
            return
        text = self.reply.toPlainText().strip()
        if not text:
            return
        acc = self.backend.db.get_account(conv["account_id"])
        if acc is None:
            return
        if acc["status"] not in ("online", "connecting", "reconnecting"):
            QMessageBox.warning(self, "提示", "该账号当前未连接，请先在账号管理页连接。")
            return
        mgr = self.backend.mgr
        aid, peer = conv["account_id"], conv["peer_id"]
        self.btn_send.setEnabled(False)
        self.btn_send.setText("发送中…")

        def work():
            h = mgr.get_handle(aid)
            return mgr.run(h.send_text(peer, text), 90)

        def done(result, error):
            self.btn_send.setEnabled(True)
            self.btn_send.setText("发送")
            if error is not None:
                self.backend.log("error", "消息", f"回复失败：{error}")
                QMessageBox.warning(self, "发送失败", f"{error}")
                return
            self.backend.db.ingest_message({
                "account_id": aid, "peer_id": peer,
                "peer_type": conv["peer_type"], "title": conv["title"],
                "username": conv.get("username", ""),
                "msg_id": int(result), "sender_id": None,
                "sender_name": "我", "text": text,
                "media_type": "", "media_name": "",
                "is_out": 1,
                "msg_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            self.reply.clear()
            self.backend.log("info", "消息", f"账号 {aid} 已回复 {conv['title']}")
            self.load_local_messages()
            self.refresh()

        self.backend.run_bg(work, done)

    def download_media(self):
        conv = self.current_conv
        row = self.msg_list.currentRow()
        if conv is None or row < 0 or row >= len(self.msgs):
            QMessageBox.information(self, "提示", "请先选择一条带附件的消息。")
            return
        msg = self.msgs[row]
        if not msg["media_type"]:
            QMessageBox.information(self, "提示", "这条消息没有附件。")
            return
        default = str(media_dir() / (msg["media_name"] or f"msg_{msg['msg_id']}"))
        path, _ = QFileDialog.getSaveFileName(self, "保存附件", default)
        if not path:
            return
        mgr = self.backend.mgr
        aid, peer, mid = conv["account_id"], conv["peer_id"], msg["msg_id"]
        self.btn_download.setEnabled(False)

        def work():
            h = mgr.get_handle(aid)
            return mgr.run(h.download_media(peer, mid, path), 180)

        def done(result, error):
            self.btn_download.setEnabled(True)
            if error is not None:
                QMessageBox.warning(self, "下载失败", str(error))
            else:
                QMessageBox.information(
                    self, "下载完成", f"已保存到：\n{result}\n（{human_size(os.path.getsize(result))}）")

        self.backend.run_bg(work, done)

    # ---------------- 事件 ----------------
    def on_event(self, event_type: str, payload: dict):
        if event_type == "new_message":
            self.refresh()
            conv = self.current_conv
            if conv and conv["id"] == payload.get("conv_id"):
                self.load_local_messages()
                self.chat_meta.setText(
                    f"账号：{account_label(self.backend.db.get_account(conv['account_id']))}　"
                    f"未读：{payload.get('unread', conv['unread'])}　"
                    f"最近消息：{payload.get('msg_date', '')}")
        elif event_type in ("account_status", "message_history"):
            if event_type == "account_status":
                self.refresh_accounts()
