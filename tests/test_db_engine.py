"""数据层与任务引擎测试（不依赖真实 Telegram 网络）。

运行：.venv/Scripts/python.exe tests/test_db_engine.py
任务引擎用 Fake 句柄替换真实客户端，验证调度/暂停/终止/去重/上限等逻辑；
真实登录与发送由 Telethon 直连官方 API，不做任何模拟。
"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import decode_secret, encode_secret, load_config, save_config
from app.core.task_engine import TaskEngine
from app.db import Database


class FakeManager:
    """提供真实事件循环与可替换句柄的测试管理器。"""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        import threading
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.handles = {}
        self.api_id = 1
        self.api_hash = "x"

    def get_handle(self, aid):
        return self.handles[aid]

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


class FakeHandle:
    def __init__(self, fail=False, flood=False):
        self.authorized = True
        self.sent = []
        self.fail = fail
        self.flood = flood

    async def refresh_auth(self):
        return self.authorized

    async def send_message(self, gid, text):
        if self.flood:
            from app.core.tg_manager import AccountFloodError
            raise AccountFloodError(60)
        if self.fail:
            raise ConnectionError("网络中断")
        self.sent.append((gid, text))
        return len(self.sent)


class DBTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_account_crud(self):
        aid = self.db.add_account("+8613800000000", "测试")
        self.assertEqual(self.db.get_account(aid)["phone"], "+8613800000000")
        self.db.update_account(aid, status="online", daily_limit=10)
        self.assertEqual(self.db.get_account(aid)["status"], "online")
        self.db.delete_account(aid)
        self.assertIsNone(self.db.get_account(aid))

    def test_group_upsert(self):
        aid = self.db.add_account("+8613800000000")
        rid1 = self.db.upsert_group(aid, -100123, "群A", "group")
        rid2 = self.db.upsert_group(aid, -100123, "群A改", "group")
        self.assertEqual(rid1, rid2)
        self.assertEqual(self.db.get_group(rid1)["title"], "群A改")
        self.db.set_group_member(rid1, 0)
        self.assertEqual(self.db.get_group(rid1)["is_member"], 0)

    def test_daily_limit_and_history(self):
        aid = self.db.add_account("+8613800000000")
        self.db.add_send_record(None, aid, -100, "内容1", "success")
        self.db.add_send_record(None, aid, -100, "内容2", "success")
        self.db.add_send_record(None, aid, -100, "内容3", "failed")
        self.assertEqual(self.db.count_sent_today(aid), 2)
        self.assertEqual(self.db.recent_contents(aid, -100, 10), ["内容2", "内容1"])

    def test_task_items_order(self):
        aid1 = self.db.add_account("+861")
        aid2 = self.db.add_account("+862")
        gid = self.db.upsert_group(aid1, -100, "群", "group")
        tid = self.db.create_task("任务", gid)
        self.db.add_task_item(tid, aid2, 0)
        self.db.add_task_item(tid, aid1, 1)
        items = self.db.list_task_items(tid)
        self.assertEqual([i["account_id"] for i in items], [aid2, aid1])
        self.db.clear_task_items(tid)
        self.assertEqual(self.db.list_task_items(tid), [])


class ConfigTests(unittest.TestCase):
    def test_secret_roundtrip(self):
        s = "abc123哈希值"
        self.assertEqual(decode_secret(encode_secret(s)), s)

    def test_config_file(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "c.json"
            cfg = dict(api_id=123, api_hash="secret", min_interval=3,
                       max_interval=9, daily_limit_default=20, dedup_history=50)
            save_config(cfg, p)
            loaded = load_config(p)
            self.assertEqual(loaded["api_hash"], "secret")
            self.assertEqual(loaded["api_id"], 123)
            raw = p.read_text("utf-8")
            self.assertNotIn("secret", raw)  # 明文不落盘


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "t.db")
        self.mgr = FakeManager()
        self.events = []
        self.engine = TaskEngine(self.db, self.mgr,
                                 lambda t, p: self.events.append((t, p)),
                                 {"dedup_history": 200})
        self.a1 = self.db.add_account("+861", "甲")
        self.a2 = self.db.add_account("+862", "乙")
        self.db.update_account(self.a1, status="online", daily_limit=50)
        self.db.update_account(self.a2, status="online", daily_limit=50)
        self.gid_row = self.db.upsert_group(self.a1, -1001, "目标群", "group")
        self.db.upsert_group(self.a2, -1001, "目标群", "group")
        for c in ("你好A", "你好B", "你好C", "你好D"):
            self.db.add_material(c)

    def tearDown(self):
        self.mgr.stop()
        self.db.close()
        self.tmp.cleanup()

    def _make_task(self, mode="random", dedup=1, repeat=1, accounts=None):
        tid = self.db.create_task("测试任务", self.gid_row, content_mode=mode,
                                  interval_min=0, interval_max=0.05,
                                  repeat_count=repeat, dedup=dedup)
        for seq, aid in enumerate(accounts or [self.a1, self.a2]):
            self.db.add_task_item(tid, aid, seq)
        return tid

    def _wait_done(self, tid, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if not self.engine.is_running(tid):
                return self.db.get_task(tid)
            time.sleep(0.05)
        self.fail("任务超时未结束")

    def test_random_distinct_content(self):
        h1, h2 = FakeHandle(), FakeHandle()
        self.mgr.handles = {self.a1: h1, self.a2: h2}
        tid = self._make_task()
        self.engine.start_task(tid)
        task = self._wait_done(tid)
        self.assertEqual(task["status"], "finished")
        self.assertEqual(len(h1.sent), 1)
        self.assertEqual(len(h2.sent), 1)
        self.assertNotEqual(h1.sent[0][1], h2.sent[0][1])
        records = self.db.list_send_records(task_id=tid)
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r["status"] == "success" for r in records))

    def test_custom_mode(self):
        h1, h2 = FakeHandle(), FakeHandle()
        self.mgr.handles = {self.a1: h1, self.a2: h2}
        tid = self.db.create_task("自定义", self.gid_row, content_mode="custom",
                                  interval_min=0, interval_max=0)
        self.db.add_task_item(tid, self.a1, 0, "甲的内容")
        self.db.add_task_item(tid, self.a2, 1, "乙的内容")
        self.engine.start_task(tid)
        task = self._wait_done(tid)
        self.assertEqual(task["status"], "finished")
        self.assertEqual(h1.sent[0][1], "甲的内容")
        self.assertEqual(h2.sent[0][1], "乙的内容")

    def test_dedup_skip_when_exhausted(self):
        h1 = FakeHandle()
        self.mgr.handles = {self.a1: h1}
        # 只留 1 条素材，重复 2 轮 → 第二轮应因去重跳过
        for m in self.db.list_materials()[1:]:
            self.db.delete_material(m["id"])
        tid = self._make_task(accounts=[self.a1], repeat=2)
        self.engine.start_task(tid)
        task = self._wait_done(tid)
        self.assertEqual(task["status"], "finished")
        statuses = [r["status"] for r in self.db.list_send_records(task_id=tid)]
        self.assertEqual(statuses.count("success"), 1)
        self.assertEqual(statuses.count("skipped"), 1)

    def test_daily_limit(self):
        self.db.update_account(self.a1, daily_limit=1)
        h1 = FakeHandle()
        self.mgr.handles = {self.a1: h1}
        tid = self._make_task(accounts=[self.a1], repeat=2)
        self.engine.start_task(tid)
        self._wait_done(tid)
        self.assertEqual(len(h1.sent), 1)
        records = self.db.list_send_records(task_id=tid)
        self.assertTrue(any("每日发送上限" in r["error"] for r in records))

    def test_not_member_skip(self):
        self.db.set_group_member(self.gid_row, 0)
        self.mgr.handles = {self.a1: FakeHandle(), self.a2: FakeHandle()}
        tid = self._make_task()
        self.engine.start_task(tid)
        self._wait_done(tid)
        records = self.db.list_send_records(task_id=tid)
        self.assertTrue(all(r["status"] == "skipped" for r in records))

    def test_failure_and_floodwait(self):
        self.mgr.handles = {self.a1: FakeHandle(fail=True),
                            self.a2: FakeHandle(flood=True)}
        tid = self._make_task()
        self.engine.start_task(tid)
        task = self._wait_done(tid)
        self.assertEqual(task["status"], "finished")  # 单项失败不终止整个任务
        records = self.db.list_send_records(task_id=tid)
        self.assertTrue(all(r["status"] == "failed" for r in records))
        self.assertTrue(any("FloodWait" in r["error"] for r in records))
        self.assertTrue(any("网络" in r["error"] for r in records))

    def test_pause_resume_stop(self):
        h1, h2 = FakeHandle(), FakeHandle()
        self.mgr.handles = {self.a1: h1, self.a2: h2}
        tid = self.db.create_task("控制", self.gid_row, interval_min=0.4,
                                  interval_max=0.4, repeat_count=5)
        self.db.add_task_item(tid, self.a1, 0)
        self.db.add_task_item(tid, self.a2, 1)
        self.engine.start_task(tid)
        time.sleep(0.2)
        self.assertTrue(self.engine.pause_task(tid))
        self.assertEqual(self.db.get_task(tid)["status"], "paused")
        time.sleep(0.5)
        sent_while_paused = len(h1.sent) + len(h2.sent)
        time.sleep(0.5)
        self.assertEqual(len(h1.sent) + len(h2.sent), sent_while_paused)
        self.assertTrue(self.engine.resume_task(tid))
        time.sleep(0.3)
        self.assertTrue(self.engine.stop_task(tid))
        task = self._wait_done(tid)
        self.assertEqual(task["status"], "stopped")


if __name__ == "__main__":
    unittest.main(verbosity=2)