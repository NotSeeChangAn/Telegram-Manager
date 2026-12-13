"""后台服务桥接：把 Telegram 异步核心与 Qt 界面连接起来。

- Backend 持有数据库、TelegramManager、TaskEngine 与共享配置；
- Telegram 事件（新消息、连接状态）在后台线程产生，经 Qt 信号安全地转到界面线程；
- run_bg() 把任意阻塞函数放到工作线程执行，完成后回调界面线程，
  保证所有网络操作都不阻塞界面；
- 启动时会为已登录账号排队恢复连接（错峰、限并发），避免一次性冲击 Telegram。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from ..config import load_config
from ..db import Database
from .task_engine import TaskEngine
from .tg_manager import TelegramManager, friendly_error


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Backend(QObject):
    event = Signal(str, dict)
    _bg_done = Signal(object)  # 后台工作线程 → GUI 线程的结果投递

    def __init__(self):
        super().__init__()
        self._bg_done.connect(self._deliver_bg_result)
        self.settings = load_config()
        self.db = Database()
        self.mgr = TelegramManager(notify=self._tg_event)
        self.mgr.start()
        self.mgr.set_credentials(self.settings.get("api_id", 0),
                                 self.settings.get("api_hash", ""))
        self.apply_proxy()
        self.engine = TaskEngine(self.db, self.mgr, self._emit, self.settings)
        self._restoring = False
        # 启动时把上次遗留的“运行中”状态复位，避免界面误显示
        for t in self.db.list_tasks():
            if t["status"] in ("running", "paused"):
                self.db.update_task(t["id"], status="stopped")
        # 上次异常退出后残留的“连接中/在线”先复位为已断开，再由恢复流程重新连
        for a in self.db.list_accounts():
            if a["status"] in ("online", "connecting", "reconnecting"):
                self.db.update_account(a["id"], status="disconnected",
                                       client_state="disconnected")

    # ---------------- 事件 ----------------
    def _emit(self, event_type: str, payload: dict):
        self.event.emit(event_type, dict(payload))

    def log(self, level: str, source: str, message: str):
        self.db.add_log(level, source, message)
        self._emit("log", {"level": level, "source": source, "message": message})

    def _tg_event(self, event_type: str, payload: dict):
        """Telegram 后台线程回调：先落库，再发界面事件。"""
        try:
            if event_type == "new_message":
                payload = self._store_message(dict(payload))
                self._emit("new_message", payload)
            elif event_type == "account_state":
                self._apply_account_state(dict(payload))
            elif event_type:
                self._emit(event_type, dict(payload))
        except Exception as e:  # noqa: BLE001
            try:
                self.log("error", "后台", f"事件处理异常：{e}")
            except Exception:  # noqa: BLE001
                pass

    def _store_message(self, p: dict) -> dict:
        """写入消息并更新会话未读数，返回带 conv_id/unread 的事件数据。"""
        info = self.db.ingest_message(p)
        p.update(info)
        p["received_at"] = _now()
        return p

    def _apply_account_state(self, p: dict):
        aid = int(p["account_id"])
        state = p["state"]
        detail = p.get("detail", "")
        error = p.get("error", "")
        if state == "online":
            self.db.mark_connected(aid)
            self.db.update_account(aid, auth_state="logged_in", last_error="")
        elif state == "connecting":
            self.db.update_account(aid, status="connecting",
                                   client_state="connecting", last_error="")
            self.db.add_conn_event(aid, "connecting", detail)
        elif state == "reconnecting":
            self.db.update_account(aid, status="reconnecting",
                                   client_state="reconnecting",
                                   last_error=error or detail)
            self.db.add_conn_event(aid, "reconnecting", error or detail)
        elif state == "auth_required":
            self.db.update_account(aid, status="auth_required",
                                   client_state="disconnected",
                                   auth_state="", last_error=error or detail)
            self.db.add_conn_event(aid, "auth_required", error or detail)
        elif state == "stopped":
            self.db.update_account(aid, status="stopped",
                                   client_state="disconnected")
            self.db.add_conn_event(aid, "stopped", detail)
        else:
            self.db.mark_disconnected(aid, state, detail, error)
        self._emit("account_status", {"account_id": aid, "state": state})

    def ingest_history(self, account_id: int, conv: dict, messages: list[dict]):
        """把从 Telegram 拉取的历史消息并入数据库（不重复、不增加未读）。"""
        for m in messages:
            payload = {
                "account_id": account_id,
                "peer_id": int(conv["peer_id"]),
                "peer_type": conv.get("peer_type", "user"),
                "title": conv.get("title", ""),
                "username": conv.get("username", ""),
                "msg_id": m.get("msg_id"),
                "sender_id": m.get("sender_id"),
                "sender_name": m.get("sender_name", ""),
                "text": m.get("text", ""),
                "media_type": m.get("media_type", ""),
                "media_name": m.get("media_name", ""),
                "is_out": int(m.get("is_out", 0)),
                "msg_date": m.get("msg_date", ""),
            }
            self.db.ingest_message(payload)
        self._emit("message_history", {"conv_id": conv.get("id"),
                                       "account_id": account_id})

    # ---------------- 配置 ----------------
    def apply_credentials(self):
        self.mgr.set_credentials(self.settings.get("api_id", 0),
                                 self.settings.get("api_hash", ""))

    def apply_proxy(self):
        """按设置装配代理；变更时重建已有客户端使新代理生效。"""
        s = self.settings
        proxy = None
        if s.get("proxy_enabled") and s.get("proxy_host"):
            proxy = {
                "proxy_type": s.get("proxy_type", "socks5"),
                "addr": s.get("proxy_host", "127.0.0.1"),
                "port": int(s.get("proxy_port", 10808)),
                "rdns": True,
            }
            if s.get("proxy_username"):
                proxy["username"] = s["proxy_username"]
                proxy["password"] = s.get("proxy_password", "")
        old = self.mgr.proxy
        self.mgr.set_proxy(proxy)
        if old != proxy:
            for h in list(self.mgr.handles.values()):
                h.proxy = proxy
                h._proxy_ok = False
                if h.client is not None:
                    self.mgr.submit(h.disconnect())

    # ---------------- 后台任务 ----------------
    def run_bg(self, fn, on_done=None):
        """在工作线程执行 fn()，完成后在 GUI 线程调用 on_done(result, error)。"""
        def worker():
            result, error = None, None
            try:
                result = fn()
            except Exception as e:  # noqa: BLE001
                error = e
            if on_done is not None:
                self._bg_done.emit((on_done, result, error))
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        return t

    def _deliver_bg_result(self, payload):
        on_done, result, error = payload
        try:
            on_done(result, error)
        except Exception as e:  # noqa: BLE001
            self.log("error", "界面", f"回调处理异常：{e}")

    # ---------------- 账号连接 ----------------
    def connect_account(self, account_id: int) -> bool:
        h = self.mgr.get_handle(account_id)
        ok = self.mgr.run(h.connect(), 180)
        if ok:
            h.start_watchdog()
        return ok

    def stop_account(self, account_id: int):
        h = self.mgr.handles.get(account_id)
        if h is None:
            self.db.update_account(account_id, status="stopped",
                                   client_state="disconnected")
            self.db.add_conn_event(account_id, "stopped", "未建立连接，已标记停止")
            return
        self.mgr.run(h.stop(), 60)

    def restore_connections(self):
        """启动后错峰恢复已登录账号的连接（不阻塞界面）。"""
        if self._restoring:
            return
        accounts = [a for a in self.db.list_accounts()
                    if a["auth_state"] == "logged_in" and a["auto_reconnect"]]
        if not accounts:
            return
        if not self.settings.get("api_id") or not self.settings.get("api_hash"):
            return
        self._restoring = True

        def worker():
            for idx, a in enumerate(accounts):
                if idx:
                    time.sleep(4)  # 错峰，避免 100 个账号同时发起连接
                try:
                    self.connect_account(a["id"])
                except Exception as e:  # noqa: BLE001
                    self.log("error", "后台",
                             f"恢复账号 {a['id']} 连接失败：{friendly_error(e)}")
            self._restoring = False
        threading.Thread(target=worker, daemon=True, name="restore-conn").start()

    def connect_many(self, account_ids: list[int], on_done=None):
        """批量连接：串行执行、间隔 3 秒，单个失败不影响其他账号。"""
        def worker():
            results = {}
            for idx, aid in enumerate(account_ids):
                if idx:
                    time.sleep(3)
                try:
                    results[aid] = self.connect_account(aid)
                except Exception as e:  # noqa: BLE001
                    results[aid] = False
                    self.log("error", "账号",
                             f"账号 {aid} 连接失败：{friendly_error(e)}")
            return results
        self.run_bg(worker, on_done)

    # ---------------- 健康检查 ----------------
    def health(self) -> dict:
        accounts = self.db.list_accounts()
        events = self.db.list_conn_events(limit=1)
        return {
            "loop_alive": bool(self.mgr.loop and self.mgr.loop.is_running()),
            "db_ok": True,
            "accounts": len(accounts),
            "online": sum(1 for a in accounts if a["status"] == "online"),
            "last_event_at": events[0]["ts"] if events else "",
            "checked_at": _now(),
        }

    def shutdown(self):
        # 终止所有运行中的任务
        for t in self.db.list_tasks():
            if t["status"] in ("running", "paused"):
                self.engine.stop_task(t["id"])
                self.db.update_task(t["id"], status="stopped")
        self.mgr.stop()
        self.db.close()
