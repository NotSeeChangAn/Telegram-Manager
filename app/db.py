"""SQLite 数据层：账号、群组、素材、任务、发送记录、日志。

所有方法带线程锁，可在 GUI 线程与 asyncio 后台线程中安全调用。
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .paths import db_path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    first_name TEXT NOT NULL DEFAULT '',
    tg_user_id INTEGER,
    status TEXT NOT NULL DEFAULT 'offline',
    session_file TEXT NOT NULL DEFAULT '',
    sent_total INTEGER NOT NULL DEFAULT 0,
    sent_offset INTEGER NOT NULL DEFAULT 0,
    auth_state TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    last_login TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS groups(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    gtype TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    is_member INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(account_id, group_id)
);
CREATE TABLE IF NOT EXISTS materials(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    used_by INTEGER,
    used_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS tasks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    group_row_id INTEGER NOT NULL,
    content_mode TEXT NOT NULL DEFAULT 'random',
    interval_min REAL NOT NULL DEFAULT 5,
    interval_max REAL NOT NULL DEFAULT 15,
    repeat_count INTEGER NOT NULL DEFAULT 1,
    dedup INTEGER NOT NULL DEFAULT 1,
    auto_click INTEGER NOT NULL DEFAULT 0,
    click_keywords TEXT NOT NULL DEFAULT '下一页',
    click_min INTEGER NOT NULL DEFAULT 1,
    click_max INTEGER NOT NULL DEFAULT 3,
    click_wait_reply REAL NOT NULL DEFAULT 8,
    click_gap_min REAL NOT NULL DEFAULT 1,
    click_gap_max REAL NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'draft',
    progress_done INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS task_items(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL,
    account_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    custom_content TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    last_content TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    UNIQUE(task_id, account_id)
);
CREATE TABLE IF NOT EXISTS send_records(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,
    account_id INTEGER NOT NULL,
    group_id INTEGER,
    content TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    message_id INTEGER,
    click_info TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS logs(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    level TEXT NOT NULL DEFAULT 'info',
    source TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS conversations(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    peer_id INTEGER NOT NULL,
    peer_type TEXT NOT NULL DEFAULT 'user',
    title TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    unread INTEGER NOT NULL DEFAULT 0,
    last_msg_id INTEGER NOT NULL DEFAULT 0,
    last_msg_at TEXT NOT NULL DEFAULT '',
    last_msg_text TEXT NOT NULL DEFAULT '',
    last_sender TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(account_id, peer_id)
);
CREATE TABLE IF NOT EXISTS messages(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    conv_id INTEGER,
    peer_id INTEGER NOT NULL,
    msg_id INTEGER NOT NULL,
    sender_id INTEGER,
    sender_name TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT '',
    media_name TEXT NOT NULL DEFAULT '',
    is_out INTEGER NOT NULL DEFAULT 0,
    msg_date TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(account_id, peer_id, msg_id)
);
CREATE TABLE IF NOT EXISTS connection_events(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    ts TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    state TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_records_account ON send_records(account_id, created_at);
CREATE INDEX IF NOT EXISTS idx_records_task ON send_records(task_id);
CREATE INDEX IF NOT EXISTS idx_groups_account ON groups(account_id);
CREATE INDEX IF NOT EXISTS idx_conv_account ON conversations(account_id, last_msg_at);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id, msg_id);
CREATE INDEX IF NOT EXISTS idx_msg_account ON messages(account_id, received_at);
CREATE INDEX IF NOT EXISTS idx_conn_events ON connection_events(account_id, id);
"""

_ACCOUNT_FIELDS = {
    "phone", "label", "username", "first_name", "tg_user_id", "status",
    "session_file", "sent_total", "sent_offset", "auth_state", "last_error",
    "last_login", "group_name", "last_connect_at", "last_disconnect_at",
    "client_state", "auto_reconnect",
}
_TASK_FIELDS = {
    "name", "group_row_id", "content_mode", "interval_min", "interval_max",
    "repeat_count", "dedup", "auto_click", "click_keywords", "click_min",
    "click_max", "click_wait_reply", "click_gap_min", "click_gap_max",
    "status", "progress_done", "progress_total",
    "started_at", "finished_at", "last_error",
}
_ITEM_FIELDS = {"seq", "custom_content", "status", "last_content", "last_error"}


def _rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


class Database:
    def __init__(self, path: str | Path | None = None):
        self._path = str(Path(path) if path else db_path())
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self):
        """旧版本数据库平滑升级：补列并按历史记录回填，不删除任何数据。"""
        acc_cols = {r["name"] for r in
                    self._conn.execute("PRAGMA table_info(accounts)")}
        if "sent_total" not in acc_cols:
            self._conn.execute(
                "ALTER TABLE accounts ADD COLUMN sent_total INTEGER NOT NULL DEFAULT 0")
            self._conn.execute(
                """UPDATE accounts SET sent_total =
                   (SELECT COUNT(*) FROM send_records r
                    WHERE r.account_id = accounts.id AND r.status = 'success')""")
        if "sent_offset" not in acc_cols:
            self._conn.execute(
                "ALTER TABLE accounts ADD COLUMN sent_offset INTEGER NOT NULL DEFAULT 0")
        # 账号分组、连接时间线、客户端连接状态（v1.5 新增，旧库平滑补列）
        acc_additions = [
            ("group_name", "TEXT NOT NULL DEFAULT ''"),
            ("last_connect_at", "TEXT NOT NULL DEFAULT ''"),
            ("last_disconnect_at", "TEXT NOT NULL DEFAULT ''"),
            ("client_state", "TEXT NOT NULL DEFAULT ''"),
            ("auto_reconnect", "INTEGER NOT NULL DEFAULT 1"),
        ]
        for col, decl in acc_additions:
            if col not in acc_cols:
                self._conn.execute(
                    f"ALTER TABLE accounts ADD COLUMN {col} {decl}")
        mat_cols = {r["name"] for r in
                    self._conn.execute("PRAGMA table_info(materials)")}
        if "used_by" not in mat_cols:
            self._conn.execute("ALTER TABLE materials ADD COLUMN used_by INTEGER")
            self._conn.execute("ALTER TABLE materials ADD COLUMN used_at TEXT")
        # 任务自动点击机器人按钮相关配置（旧库平滑补列）
        task_cols = {r["name"] for r in
                     self._conn.execute("PRAGMA table_info(tasks)")}
        task_additions = [
            ("auto_click", "INTEGER NOT NULL DEFAULT 0"),
            ("click_keywords", "TEXT NOT NULL DEFAULT '下一页'"),
            ("click_min", "INTEGER NOT NULL DEFAULT 1"),
            ("click_max", "INTEGER NOT NULL DEFAULT 3"),
            ("click_wait_reply", "REAL NOT NULL DEFAULT 8"),
            ("click_gap_min", "REAL NOT NULL DEFAULT 1"),
            ("click_gap_max", "REAL NOT NULL DEFAULT 3"),
        ]
        for col, decl in task_additions:
            if col not in task_cols:
                self._conn.execute(
                    f"ALTER TABLE tasks ADD COLUMN {col} {decl}")
        rec_cols = {r["name"] for r in
                    self._conn.execute("PRAGMA table_info(send_records)")}
        if "click_info" not in rec_cols:
            self._conn.execute(
                "ALTER TABLE send_records ADD COLUMN click_info "
                "TEXT NOT NULL DEFAULT ''")
        # 回填：历史上任何账号成功发过的内容，对应素材标记为已使用
        self._conn.execute(
            """UPDATE materials SET
                 used_by = (SELECT r.account_id FROM send_records r
                            WHERE r.status = 'success' AND r.content = materials.content
                            ORDER BY r.id LIMIT 1),
                 used_at = (SELECT r.created_at FROM send_records r
                            WHERE r.status = 'success' AND r.content = materials.content
                            ORDER BY r.id LIMIT 1)
               WHERE used_by IS NULL AND EXISTS
                 (SELECT 1 FROM send_records r
                  WHERE r.status = 'success' AND r.content = materials.content)""")

    def close(self):
        with self._lock:
            self._conn.close()

    def _exec(self, sql: str, params=()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _query(self, sql: str, params=()) -> list[dict]:
        with self._lock:
            return _rows(self._conn.execute(sql, params))

    def _update(self, table: str, row_id: int, fields: dict, allowed: set):
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        sql = f"UPDATE {table} SET " + ",".join(f"{k}=?" for k in sets) + " WHERE id=?"
        self._exec(sql, (*sets.values(), row_id))

    # ---------------- 账号 ----------------
    def add_account(self, phone: str, label: str = "") -> int:
        cur = self._exec(
            "INSERT INTO accounts(phone,label) VALUES(?,?)", (phone, label))
        return cur.lastrowid

    def list_accounts(self) -> list[dict]:
        return self._query("SELECT * FROM accounts ORDER BY id")

    def get_account(self, account_id: int) -> dict | None:
        rows = self._query("SELECT * FROM accounts WHERE id=?", (account_id,))
        return rows[0] if rows else None

    def update_account(self, account_id: int, **fields):
        self._update("accounts", account_id, fields, _ACCOUNT_FIELDS)

    def delete_account(self, account_id: int):
        with self._lock:
            for t in ("groups", "task_items", "send_records",
                      "messages", "conversations", "connection_events"):
                self._conn.execute(f"DELETE FROM {t} WHERE account_id=?", (account_id,))
            self._conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
            self._conn.commit()

    # ---------------- 群组 ----------------
    def upsert_group(self, account_id: int, group_id: int, title: str,
                     gtype: str, username: str = "", is_member: int = 1) -> int:
        with self._lock:
            self._conn.execute(
                """INSERT INTO groups(account_id,group_id,title,gtype,username,is_member,updated_at)
                   VALUES(?,?,?,?,?,?,datetime('now','localtime'))
                   ON CONFLICT(account_id,group_id) DO UPDATE SET
                     title=excluded.title, gtype=excluded.gtype,
                     username=excluded.username, is_member=excluded.is_member,
                     updated_at=excluded.updated_at""",
                (account_id, group_id, title, gtype, username, is_member))
            self._conn.commit()
            cur = self._conn.execute(
                "SELECT id FROM groups WHERE account_id=? AND group_id=?",
                (account_id, group_id))
            return cur.fetchone()["id"]

    def list_groups(self, account_id: int | None = None) -> list[dict]:
        if account_id is None:
            return self._query("SELECT * FROM groups ORDER BY title")
        return self._query(
            "SELECT * FROM groups WHERE account_id=? ORDER BY title", (account_id,))

    def get_group(self, row_id: int) -> dict | None:
        rows = self._query("SELECT * FROM groups WHERE id=?", (row_id,))
        return rows[0] if rows else None

    def set_group_member(self, row_id: int, is_member: int):
        self._exec("UPDATE groups SET is_member=? WHERE id=?", (is_member, row_id))

    def delete_group(self, row_id: int):
        self._exec("DELETE FROM groups WHERE id=?", (row_id,))

    # ---------------- 素材库 ----------------
    def add_material(self, content: str) -> int:
        """新增素材并分配编号：空库从 1 开始，否则接着现有最大编号 +1。

        表上是 AUTOINCREMENT，删空后 sqlite_sequence 仍会接着旧值往上跳，
        所以这里显式按“当前最大编号”取值，保证编号连续、不留空档。
        """
        cur = self._exec(
            "INSERT INTO materials(id, content) "
            "VALUES((SELECT COALESCE(MAX(id), 0) + 1 FROM materials), ?)",
            (content,))
        return cur.lastrowid

    def claim_material(self, content: str, account_id: int) -> bool:
        """原子占用一条素材：谁先占到谁发，占不到返回 False。

        多任务并行时两个账号可能同时选中同一素材，这一步保证“一个素材全局只发一次”。
        """
        cur = self._exec(
            """UPDATE materials SET used_by=?, used_at=datetime('now','localtime')
               WHERE content=? AND used_by IS NULL""", (account_id, content))
        return cur.rowcount > 0

    def release_material(self, content: str, account_id: int) -> None:
        """发送失败时把占用退回，素材可以再被别人使用。"""
        self._exec(
            """UPDATE materials SET used_by=NULL, used_at=NULL
               WHERE content=? AND used_by=?""", (content, account_id))

    def list_materials(self) -> list[dict]:
        return self._query("SELECT * FROM materials ORDER BY id")

    def update_material(self, material_id: int, content: str):
        self._exec("UPDATE materials SET content=? WHERE id=?", (content, material_id))

    def delete_material(self, material_id: int):
        self._exec("DELETE FROM materials WHERE id=?", (material_id,))

    def mark_material_used(self, material_id: int, account_id: int):
        """素材被某账号成功发送后永久标记，其他账号不再使用。"""
        self._exec(
            """UPDATE materials SET used_by=?, used_at=datetime('now','localtime')
               WHERE id=? AND used_by IS NULL""", (account_id, material_id))

    def mark_content_used(self, content: str, account_id: int):
        """按内容标记同文案的所有素材为已使用。"""
        self._exec(
            """UPDATE materials SET used_by=?, used_at=datetime('now','localtime')
               WHERE content=? AND used_by IS NULL""", (account_id, content))

    def available_materials(self) -> list[dict]:
        """尚未被任何账号使用过的素材。"""
        return self._query(
            "SELECT * FROM materials WHERE used_by IS NULL ORDER BY id")

    def clear_sent_count(self, account_id: int):
        """清零已发送次数显示值（历史记录保留，不影响素材使用状态）。"""
        rows = self._query(
            """SELECT COUNT(*) AS n FROM send_records
               WHERE account_id=? AND status='success'""", (account_id,))
        self._update("accounts", account_id,
                     {"sent_offset": rows[0]["n"]}, _ACCOUNT_FIELDS)

    # ---------------- 任务 ----------------
    def create_task(self, name: str, group_row_id: int, content_mode: str = "random",
                    interval_min: float = 5, interval_max: float = 15,
                    repeat_count: int = 1, dedup: int = 1,
                    auto_click: int = 0, click_keywords: str = "下一页",
                    click_min: int = 1, click_max: int = 3,
                    click_wait_reply: float = 8.0,
                    click_gap_min: float = 1.0, click_gap_max: float = 3.0) -> int:
        cur = self._exec(
            """INSERT INTO tasks(name,group_row_id,content_mode,interval_min,interval_max,
                                 repeat_count,dedup,auto_click,click_keywords,click_min,
                                 click_max,click_wait_reply,click_gap_min,click_gap_max)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (name, group_row_id, content_mode, interval_min, interval_max,
             repeat_count, dedup, auto_click, click_keywords, click_min,
             click_max, click_wait_reply, click_gap_min, click_gap_max))
        return cur.lastrowid

    def list_tasks(self) -> list[dict]:
        return self._query("SELECT * FROM tasks ORDER BY id DESC")

    def get_task(self, task_id: int) -> dict | None:
        rows = self._query("SELECT * FROM tasks WHERE id=?", (task_id,))
        return rows[0] if rows else None

    def update_task(self, task_id: int, **fields):
        self._update("tasks", task_id, fields, _TASK_FIELDS)

    def add_task_item(self, task_id: int, account_id: int, seq: int,
                      custom_content: str = "") -> int:
        cur = self._exec(
            """INSERT INTO task_items(task_id,account_id,seq,custom_content)
               VALUES(?,?,?,?)
               ON CONFLICT(task_id,account_id) DO UPDATE SET
                 seq=excluded.seq, custom_content=excluded.custom_content""",
            (task_id, account_id, seq, custom_content))
        return cur.lastrowid

    def list_task_items(self, task_id: int) -> list[dict]:
        return self._query(
            "SELECT * FROM task_items WHERE task_id=? ORDER BY seq,id", (task_id,))

    def get_task_item(self, item_id: int) -> dict | None:
        rows = self._query("SELECT * FROM task_items WHERE id=?", (item_id,))
        return rows[0] if rows else None

    def update_task_item(self, item_id: int, **fields):
        self._update("task_items", item_id, fields, _ITEM_FIELDS)

    def clear_task_items(self, task_id: int):
        self._exec("DELETE FROM task_items WHERE task_id=?", (task_id,))

    def delete_task(self, task_id: int):
        with self._lock:
            self._conn.execute("DELETE FROM task_items WHERE task_id=?", (task_id,))
            self._conn.execute("DELETE FROM send_records WHERE task_id=?", (task_id,))
            self._conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            self._conn.commit()

    # ---------------- 发送记录 ----------------
    def add_send_record(self, task_id: int | None, account_id: int,
                        group_id: int | None, content: str, status: str,
                        error: str = "", message_id: int | None = None,
                        click_info: str = "") -> int:
        cur = self._exec(
            """INSERT INTO send_records(task_id,account_id,group_id,content,status,
                                        error,message_id,click_info)
               VALUES(?,?,?,?,?,?,?,?)""",
            (task_id, account_id, group_id, content, status, error,
             message_id, click_info))
        return cur.lastrowid

    def update_send_record_click(self, record_id: int, click_info: str):
        """发送后在间隔窗口内完成按钮点击，回写点击摘要。"""
        self._exec("UPDATE send_records SET click_info=? WHERE id=?",
                   (click_info, record_id))

    def list_send_records(self, task_id: int | None = None,
                          account_id: int | None = None, limit: int = 500) -> list[dict]:
        sql = "SELECT * FROM send_records"
        cond, params = [], []
        if task_id is not None:
            cond.append("task_id=?")
            params.append(task_id)
        if account_id is not None:
            cond.append("account_id=?")
            params.append(account_id)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return self._query(sql, tuple(params))

    def used_contents(self) -> set[str]:
        """所有账号历史上成功发送过的内容（全局去重依据，双保险）。"""
        rows = self._query(
            "SELECT DISTINCT content FROM send_records WHERE status='success'")
        return {r["content"] for r in rows}

    # ---------------- 账号分组 / 连接状态 ----------------
    def set_account_group(self, account_id: int, group_name: str):
        self._update("accounts", account_id, {"group_name": group_name},
                     _ACCOUNT_FIELDS)

    def account_groups(self) -> list[str]:
        rows = self._query(
            "SELECT DISTINCT group_name FROM accounts WHERE group_name<>'' "
            "ORDER BY group_name")
        return [r["group_name"] for r in rows]

    def add_conn_event(self, account_id: int, state: str, detail: str = ""):
        """记录一条连接历史（连接、断开、重连、登录失效等）。"""
        self._exec("INSERT INTO connection_events(account_id,state,detail) "
                   "VALUES(?,?,?)", (account_id, state, detail))

    def list_conn_events(self, account_id: int | None = None,
                         limit: int = 200) -> list[dict]:
        if account_id is None:
            return self._query(
                "SELECT * FROM connection_events ORDER BY id DESC LIMIT ?",
                (limit,))
        return self._query(
            "SELECT * FROM connection_events WHERE account_id=? "
            "ORDER BY id DESC LIMIT ?", (account_id, limit))

    def mark_connected(self, account_id: int):
        from datetime import datetime
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._update("accounts", account_id, {
            "status": "online", "client_state": "connected",
            "last_connect_at": now, "last_error": "",
        }, _ACCOUNT_FIELDS)
        self.add_conn_event(account_id, "connected", "客户端已连接")

    def mark_disconnected(self, account_id: int, state: str = "disconnected",
                          detail: str = "", error: str = ""):
        from datetime import datetime
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        fields = {"status": state, "client_state": "disconnected",
                  "last_disconnect_at": now}
        if error:
            fields["last_error"] = error
        self._update("accounts", account_id, fields, _ACCOUNT_FIELDS)
        self.add_conn_event(account_id, state, detail or error or state)

    def set_client_state(self, account_id: int, client_state: str):
        self._update("accounts", account_id, {"client_state": client_state},
                     _ACCOUNT_FIELDS)

    # ---------------- 会话（消息中心） ----------------
    def upsert_conversation(self, account_id: int, peer_id: int, peer_type: str,
                            title: str, username: str = "", unread: int | None = None,
                            last_msg_id: int | None = None,
                            last_msg_at: str | None = None,
                            last_msg_text: str | None = None,
                            last_sender: str | None = None) -> int:
        """写入/更新一条会话；只更新本次拿到的字段，避免把已有值冲成空。"""
        with self._lock:
            self._conn.execute(
                """INSERT INTO conversations(account_id,peer_id,peer_type,title,
                                             username,unread,last_msg_id,last_msg_at,
                                             last_msg_text,last_sender,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,datetime('now','localtime'))
                   ON CONFLICT(account_id,peer_id) DO UPDATE SET
                     peer_type=excluded.peer_type,
                     title=CASE WHEN excluded.title<>'' THEN excluded.title ELSE conversations.title END,
                     username=CASE WHEN excluded.username<>'' THEN excluded.username ELSE conversations.username END,
                     unread=CASE WHEN ? IS NULL THEN conversations.unread ELSE excluded.unread END,
                     last_msg_id=CASE WHEN ? IS NULL THEN conversations.last_msg_id ELSE excluded.last_msg_id END,
                     last_msg_at=CASE WHEN ? IS NULL THEN conversations.last_msg_at ELSE excluded.last_msg_at END,
                     last_msg_text=CASE WHEN ? IS NULL THEN conversations.last_msg_text ELSE excluded.last_msg_text END,
                     last_sender=CASE WHEN ? IS NULL THEN conversations.last_sender ELSE excluded.last_sender END,
                     updated_at=excluded.updated_at""",
                (account_id, peer_id, peer_type, title, username,
                 unread or 0, last_msg_id or 0, last_msg_at or "",
                 last_msg_text or "", last_sender or "",
                 unread, last_msg_id, last_msg_at, last_msg_text, last_sender))
            self._conn.commit()
            cur = self._conn.execute(
                "SELECT id FROM conversations WHERE account_id=? AND peer_id=?",
                (account_id, peer_id))
            return cur.fetchone()["id"]

    def get_conversation(self, conv_id: int) -> dict | None:
        rows = self._query("SELECT * FROM conversations WHERE id=?", (conv_id,))
        return rows[0] if rows else None

    def list_conversations(self, account_id: int | None = None,
                           peer_type: str | None = None,
                           keyword: str = "",
                           limit: int = 300) -> list[dict]:
        sql = "SELECT * FROM conversations"
        cond, params = [], []
        if account_id is not None:
            cond.append("account_id=?")
            params.append(account_id)
        if peer_type:
            cond.append("peer_type=?")
            params.append(peer_type)
        if keyword:
            cond.append("(title LIKE ? OR username LIKE ? OR last_msg_text LIKE ?)")
            params.extend([f"%{keyword}%"] * 3)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY last_msg_at DESC, id DESC LIMIT ?"
        params.append(limit)
        return self._query(sql, tuple(params))

    def set_conversation_unread(self, conv_id: int, unread: int):
        self._exec("UPDATE conversations SET unread=? WHERE id=?", (max(0, unread), conv_id))

    def bump_conversation_unread(self, conv_id: int) -> int:
        self._exec("UPDATE conversations SET unread=unread+1 WHERE id=?", (conv_id,))
        conv = self.get_conversation(conv_id)
        return int(conv["unread"]) if conv else 0

    def unread_total(self, account_id: int) -> int:
        rows = self._query(
            "SELECT COALESCE(SUM(unread),0) AS n FROM conversations WHERE account_id=?",
            (account_id,))
        return int(rows[0]["n"]) if rows else 0

    def clear_conversations(self, account_id: int | None = None):
        if account_id is None:
            self._exec("DELETE FROM conversations")
        else:
            self._exec("DELETE FROM conversations WHERE account_id=?", (account_id,))

    # ---------------- 消息 ----------------
    def add_message(self, account_id: int, conv_id: int | None, peer_id: int,
                    msg_id: int, sender_id: int | None, sender_name: str,
                    text: str, media_type: str = "", media_name: str = "",
                    is_out: int = 0, msg_date: str = "") -> bool:
        """写入一条消息；已存在（同一 peer/msg_id）则忽略，返回是否为新消息。"""
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO messages(account_id,conv_id,peer_id,msg_id,sender_id,
                                        sender_name,text,media_type,media_name,is_out,
                                        msg_date)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(account_id,peer_id,msg_id) DO NOTHING""",
                (account_id, conv_id, peer_id, msg_id, sender_id, sender_name,
                 text, media_type, media_name, int(bool(is_out)), msg_date))
            self._conn.commit()
            return cur.rowcount > 0

    def list_messages(self, conv_id: int, limit: int = 80,
                      before_msg_id: int | None = None) -> list[dict]:
        sql = "SELECT * FROM messages WHERE conv_id=?"
        params = [conv_id]
        if before_msg_id:
            sql += " AND msg_id<?"
            params.append(before_msg_id)
        sql += " ORDER BY msg_id DESC LIMIT ?"
        params.append(limit)
        return self._query(sql, tuple(params))

    def search_messages(self, keyword: str, account_id: int | None = None,
                        conv_id: int | None = None, limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM messages WHERE text LIKE ?"
        params: list = [f"%{keyword}%"]
        if account_id is not None:
            sql += " AND account_id=?"
            params.append(account_id)
        if conv_id is not None:
            sql += " AND conv_id=?"
            params.append(conv_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return self._query(sql, tuple(params))

    def latest_message(self, account_id: int) -> dict | None:
        rows = self._query(
            "SELECT * FROM messages WHERE account_id=? ORDER BY id DESC LIMIT 1",
            (account_id,))
        return rows[0] if rows else None

    def ingest_message(self, p: dict) -> dict:
        """把一条新消息并入会话与消息表，返回 {conv_id, is_new, unread}。

        - 同一 (account_id, peer_id, msg_id) 只存一次，重复事件不会重复计数；
        - 对方发来的新消息才增加未读数，自己发出的不加；
        - 会话标题、最近一条消息与时间同步更新。
        """
        aid = int(p["account_id"])
        peer_id = int(p["peer_id"])
        conv_id = self.upsert_conversation(
            aid, peer_id, p.get("peer_type", "user"), p.get("title", ""),
            p.get("username", ""), None, int(p.get("msg_id", 0)),
            p.get("msg_date", ""), p.get("text", ""), p.get("sender_name", ""))
        is_new = self.add_message(
            aid, conv_id, peer_id, int(p.get("msg_id", 0)), p.get("sender_id"),
            p.get("sender_name", ""), p.get("text", ""),
            p.get("media_type", ""), p.get("media_name", ""),
            int(p.get("is_out", 0)), p.get("msg_date", ""))
        unread = 0
        if is_new and not int(p.get("is_out", 0)):
            unread = self.bump_conversation_unread(conv_id)
        else:
            conv = self.get_conversation(conv_id)
            unread = int(conv["unread"]) if conv else 0
        return {"conv_id": conv_id, "is_new": is_new, "unread": unread}

    def delete_account_conversations(self, account_id: int):
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE account_id=?", (account_id,))
            self._conn.execute("DELETE FROM conversations WHERE account_id=?", (account_id,))
            self._conn.commit()

    # ---------------- 日志 ----------------
    def add_log(self, level: str, source: str, message: str):
        self._exec("INSERT INTO logs(level,source,message) VALUES(?,?,?)",
                   (level, source, message))

    def list_logs(self, limit: int = 500, level: str | None = None) -> list[dict]:
        if level:
            return self._query(
                "SELECT * FROM logs WHERE level=? ORDER BY id DESC LIMIT ?",
                (level, limit))
        return self._query("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,))

    def clear_logs(self):
        self._exec("DELETE FROM logs")