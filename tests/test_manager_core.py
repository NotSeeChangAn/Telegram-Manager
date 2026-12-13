"""新增能力测试：消息中心数据、连接事件、加密备份/恢复、版本比较。

全部在本机临时目录运行，不连接 Telegram、不读写用户真实数据。
"""
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.config import DEFAULTS, load_config, save_config
from app.core import backup
from app.core.updater import is_newer, normalize_repo, parse_version
from app.db import Database


class MessageCenterTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data = Path(self.td.name)
        (self.data / "sessions").mkdir()
        self.db = Database(self.data / "app.db")

    def tearDown(self):
        self.db.close()
        self.td.cleanup()

    def test_group_and_conn_events(self):
        aid = self.db.add_account("+8613800000001", "工作号")
        self.db.set_account_group(aid, "主力")
        self.assertEqual(self.db.list_accounts()[0]["group_name"], "主力")
        self.assertIn("主力", self.db.account_groups())
        self.db.mark_connected(aid)
        self.db.mark_disconnected(aid, "reconnecting", "网络中断")
        events = self.db.list_conn_events(aid)
        self.assertGreaterEqual(len(events), 2)
        self.assertTrue(self.db.get_account(aid)["last_disconnect_at"])

    def test_ingest_dedup_unread(self):
        aid = self.db.add_account("+8613800000002")
        p = dict(account_id=aid, peer_id=1001, peer_type="user", title="张三",
                 username="zs", msg_id=11, sender_id=1001, sender_name="张三",
                 text="报价单发我", msg_date="2026-12-13 10:00:00", is_out=0)
        first = self.db.ingest_message(p)
        self.assertTrue(first["is_new"])
        self.assertEqual(first["unread"], 1)
        again = self.db.ingest_message(dict(p))
        self.assertFalse(again["is_new"])
        self.assertEqual(again["unread"], 1, "重复事件不应增加未读")
        self.db.ingest_message(dict(p, msg_id=12, text="好的", is_out=1))
        self.assertEqual(self.db.unread_total(aid), 1)
        conv = self.db.list_conversations(aid)[0]
        self.assertEqual(len(self.db.list_messages(conv["id"])), 2)
        self.assertEqual(len(self.db.search_messages("报价")), 1)
        self.db.set_conversation_unread(conv["id"], 0)
        self.assertEqual(self.db.unread_total(aid), 0)

    def test_delete_account_cleans_messages(self):
        aid = self.db.add_account("+8613800000003")
        self.db.ingest_message(dict(account_id=aid, peer_id=7, peer_type="group",
                                    title="群", msg_id=1, text="hi"))
        self.db.delete_account(aid)
        self.assertIsNone(self.db.get_account(aid))
        self.assertEqual(self.db.list_conversations(aid), [])


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.data = Path(self.td.name) / "data"
        (self.data / "sessions").mkdir(parents=True)
        self.db = Database(self.data / "app.db")
        aid = self.db.add_account("+8613800000004", "备份号")
        self.db.ingest_message(dict(account_id=aid, peer_id=5, peer_type="user",
                                    title="李四", msg_id=1, text="hello"))
        self.db.close()
        save_config({"api_id": 123, "api_hash": "secret-hash", "theme": "dark"},
                    self.data / "config.json")
        (self.data / "sessions" / "account_1.session").write_text("session-data", "utf-8")
        self.bak = Path(self.td.name) / "out" / "b.zip"

    def tearDown(self):
        self.td.cleanup()

    def test_manifest_has_no_secret(self):
        backup.create_backup(self.bak, "Passw0rd!123", self.data, app_version="1.0.0")
        manifest = backup.read_manifest(self.bak)
        self.assertEqual(manifest["format"], "TGM-BACKUP")
        self.assertEqual(manifest["counts"]["accounts"], 1)
        raw = zipfile.ZipFile(self.bak).read("manifest.json").decode("utf-8")
        self.assertNotIn("secret-hash", raw)
        self.assertNotIn("session-data", raw)

    def test_wrong_password_and_corruption(self):
        backup.create_backup(self.bak, "Passw0rd!123", self.data)
        target = Path(self.td.name) / "t1"
        target.mkdir()
        with self.assertRaises(backup.BackupError) as ctx:
            backup.restore_backup(self.bak, "bad-password", target)
        self.assertIn("密码错误", str(ctx.exception))
        bad = Path(self.td.name) / "bad.zip"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(backup.BackupError):
            backup.read_manifest(bad)

    def test_restore_roundtrip_and_snapshot(self):
        backup.create_backup(self.bak, "Passw0rd!123", self.data)
        target = Path(self.td.name) / "t2"
        (target / "sessions").mkdir(parents=True)
        res = backup.restore_backup(self.bak, "Passw0rd!123", target)
        self.assertTrue(res["need_restart"])
        self.assertEqual(res["sessions"], 1)
        self.assertEqual((target / "sessions" / "account_1.session").read_text("utf-8"),
                         "session-data")
        cfg = load_config(target / "config.json")
        self.assertEqual(cfg["api_id"], 123)
        self.assertEqual(cfg["api_hash"], "secret-hash")
        db = Database(target / "app.db")
        try:
            self.assertEqual(len(db.list_accounts()), 1)
        finally:
            db.close()
        before = len(backup.list_local_backups(target))
        backup.restore_backup(self.bak, "Passw0rd!123", target)
        self.assertGreaterEqual(len(backup.list_local_backups(target)), before + 1)

    def test_auto_snapshot(self):
        snap = backup.auto_snapshot(self.data, keep=2)
        self.assertIsNotNone(snap)
        self.assertTrue((snap / "app.db").exists())


class VersionTests(unittest.TestCase):
    def test_version_compare(self):
        self.assertTrue(is_newer("v1.0.1", "1.0.0"))
        self.assertFalse(is_newer("1.0.0", "1.0.0"))
        self.assertTrue(is_newer("1.2", "1.1.9"))
        self.assertEqual(parse_version("v2.0.0-beta"), (2, 0, 0))
        self.assertEqual(normalize_repo("https://github.com/a/b.git"), "a/b")


if __name__ == "__main__":
    unittest.main()
