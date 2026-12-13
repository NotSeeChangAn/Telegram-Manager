"""远程更新逻辑测试（不联网、不启动替换进程）。

运行：python tests/test_updater.py
覆盖版本比较、仓库地址归一化、资产选择、安全解压与目录定位。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import updater


class VersionTests(unittest.TestCase):
    def test_builtin_repo(self):
        self.assertEqual(updater.builtin_repo(), updater.BUILTIN_REPO)
        self.assertEqual(updater.builtin_repo(), "NotSeeChangAn/Telegram-Manager")

    def test_parse(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("1.2"), (1, 2))
        self.assertEqual(updater.parse_version("V2"), (2,))
        self.assertEqual(updater.parse_version("v1.2.3-beta.1"), (1, 2, 3))

    def test_compare(self):
        self.assertTrue(updater.is_newer("v1.1.0", "1.0.2"))
        self.assertTrue(updater.is_newer("1.0.10", "1.0.9"))
        self.assertFalse(updater.is_newer("v1.0.2", "1.0.2"))
        self.assertFalse(updater.is_newer("1.0.1", "1.0.2"))
        self.assertTrue(updater.is_newer("1.1", "1.0.9"))

    def test_normalize_repo(self):
        self.assertEqual(updater.normalize_repo(" someone/repo "), "someone/repo")
        self.assertEqual(
            updater.normalize_repo("https://github.com/someone/repo"),
            "someone/repo")
        self.assertEqual(
            updater.normalize_repo("https://github.com/someone/repo.git"),
            "someone/repo")
        self.assertEqual(updater.normalize_repo(""), "")
        self.assertEqual(updater.normalize_repo("not-a-repo"), "")


class AssetTests(unittest.TestCase):
    def test_prefers_exe_package(self):
        assets = [
            {"name": "源码.zip", "browser_download_url": "u1", "size": 10},
            {"name": "Telegram多账号管理工具_完整交付.zip",
             "browser_download_url": "u2", "size": 20},
            {"name": "Telegram多账号管理工具_EXE程序.zip",
             "browser_download_url": "u3", "size": 30},
        ]
        self.assertEqual(updater.pick_asset(assets)["name"],
                         "Telegram多账号管理工具_EXE程序.zip")

    def test_falls_back_to_largest_zip(self):
        assets = [
            {"name": "a.zip", "browser_download_url": "u1", "size": 10},
            {"name": "b.zip", "browser_download_url": "u2", "size": 50},
            {"name": "c.txt", "browser_download_url": "u3", "size": 99},
        ]
        self.assertEqual(updater.pick_asset(assets)["name"], "b.zip")

    def test_no_zip_raises(self):
        with self.assertRaises(updater.UpdateError):
            updater.pick_asset([{"name": "a.txt", "browser_download_url": "u"}])


class ExtractTests(unittest.TestCase):
    def _make_zip(self, path: Path, names: list[str]):
        with zipfile.ZipFile(path, "w") as z:
            for name in names:
                z.writestr(name, b"x")

    def test_extract_and_locate_nested_root(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pkg = tmp / "pkg.zip"
            self._make_zip(pkg, [
                "Telegram多账号管理工具/Telegram多账号管理工具.exe",
                "Telegram多账号管理工具/_internal/python3.dll",
            ])
            staging = tmp / "out"
            updater.extract_package(pkg, staging)
            root = updater.locate_app_root(staging, "Telegram多账号管理工具.exe")
            self.assertEqual(root.name, "Telegram多账号管理工具")
            self.assertTrue((root / "_internal" / "python3.dll").exists())

    def test_extract_flat_package(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pkg = tmp / "pkg.zip"
            self._make_zip(pkg, ["Telegram多账号管理工具.exe", "_internal/a.dll"])
            staging = tmp / "out"
            updater.extract_package(pkg, staging)
            root = updater.locate_app_root(staging, "Telegram多账号管理工具.exe")
            self.assertTrue((root / "Telegram多账号管理工具.exe").exists())

    def test_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pkg = tmp / "bad.zip"
            self._make_zip(pkg, ["../evil.exe"])
            with self.assertRaises(updater.UpdateError):
                updater.extract_package(pkg, tmp / "out")

    def test_missing_exe_raises(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            pkg = tmp / "pkg.zip"
            self._make_zip(pkg, ["readme.txt"])
            staging = tmp / "out"
            updater.extract_package(pkg, staging)
            with self.assertRaises(updater.UpdateError):
                updater.locate_app_root(staging, "Telegram多账号管理工具.exe")


class SslFallbackTests(unittest.TestCase):
    """证书校验失败时应降级重试，并记录提示（精简版 Windows 常见）。"""

    def setUp(self):
        updater.LAST_SSL_NOTE = ""

    def test_open_url_retries_without_verify(self):
        import ssl
        import urllib.error
        import urllib.request

        cert_err = ssl.SSLCertVerificationError(
            "unable to get local issuer certificate")
        contexts = []
        plain = urllib.request.urlopen

        def fake(req, timeout=None, context=None, **kw):
            contexts.append(context)
            if len(contexts) == 1:
                raise urllib.error.URLError(cert_err)
            return "response"

        urllib.request.urlopen = fake
        try:
            got = updater.open_url(updater._request("https://api.github.com/x"))
        finally:
            urllib.request.urlopen = plain
        self.assertEqual(got, "response")
        self.assertEqual(len(contexts), 2, "失败后应再试一次")
        self.assertTrue(updater.LAST_SSL_NOTE)

    def test_other_network_error_not_swallowed(self):
        import urllib.error
        import urllib.request

        plain = urllib.request.urlopen

        def fake(*a, **kw):
            raise urllib.error.URLError("connection refused")

        urllib.request.urlopen = fake
        try:
            with self.assertRaises(urllib.error.URLError):
                updater.open_url(updater._request("https://api.github.com/x"))
        finally:
            urllib.request.urlopen = plain

    def test_cert_error_detection(self):
        import ssl
        self.assertTrue(updater.is_cert_error(ssl.SSLCertVerificationError("x")))
        self.assertFalse(updater.is_cert_error(OSError("boom")))


class DownloadTests(unittest.TestCase):
    def test_digest_mismatch_raises_and_cleans(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "a.bin"
            src.write_bytes(b"hello")
            dest = tmp / "out.bin"
            with self.assertRaises(updater.UpdateError):
                updater.download_asset(src.as_uri(), dest,
                                       expected_digest="sha256:" + "0" * 64)
            self.assertFalse(dest.exists())

    def test_digest_match_ok(self):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "a.bin"
            src.write_bytes(b"hello")
            good = hashlib.sha256(b"hello").hexdigest()
            dest = tmp / "out.bin"
            updater.download_asset(src.as_uri(), dest, expected_digest="sha256:" + good)
            self.assertEqual(dest.read_bytes(), b"hello")


class WebFallbackTests(unittest.TestCase):
    """API 返回 403 时，应改走发布页备用通道拿到版本。"""

    @classmethod
    def setUpClass(cls):
        import http.server
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", headers=None):
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body and self.command != "HEAD":
                    self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/repos/"):
                    self._send(403, b'{"message":"rate limited"}',
                               {"X-RateLimit-Reset": str(int(__import__("time").time()) + 600)})
                elif self.path == "/owner/repo/releases/latest":
                    self._send(302, b"", {"Location": "/owner/repo/releases/tag/v9.9.9"})
                elif self.path == "/owner/repo/releases/tag/v9.9.9":
                    self._send(200, b"<html>release</html>", {"Content-Type": "text/html"})
                elif self.path.startswith("/owner/repo/releases/download/"):
                    self._send(200, b"zipbytes")
                else:
                    self._send(404)

            do_HEAD = do_GET

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        os.environ["TGHUB_UPDATE_API"] = cls.base
        os.environ["TGHUB_UPDATE_WEB"] = cls.base

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        os.environ.pop("TGHUB_UPDATE_API", None)
        os.environ.pop("TGHUB_UPDATE_WEB", None)

    def test_api_403_falls_back_to_web(self):
        info = updater.check_update("owner/repo", "1.0.0")
        self.assertIsNotNone(info)
        self.assertEqual(info.version, "9.9.9")
        self.assertEqual(info.asset_name, "TelegramManager_EXE_v9.9.9.zip")
        self.assertIn("/releases/download/v9.9.9/", info.asset_url)

    def test_web_channel_detects_no_update(self):
        self.assertIsNone(updater.check_update("owner/repo", "9.9.9"))

    def test_tag_from_url(self):
        self.assertEqual(
            updater.tag_from_url("https://github.com/o/r/releases/tag/v1.2.1"), "v1.2.1")
        self.assertEqual(updater.tag_from_url("https://github.com/o/r/releases"), "")

    def test_rate_limit_hint_mentions_reset(self):
        import time
        import urllib.error
        from email.message import Message

        headers = Message()
        headers["X-RateLimit-Reset"] = str(int(time.time()) + 300)
        err = urllib.error.HTTPError("http://x", 403, "Forbidden", headers, None)
        hint = updater.rate_limit_hint(err)
        self.assertIn("403", hint)
        self.assertIn("分钟后恢复", hint)


class LaunchTests(unittest.TestCase):
    """替换脚本的启动方式回归测试（曾经的 DETACHED_PROCESS 会让 PowerShell 直接退出）。"""

    def test_flags_not_detached(self):
        import subprocess
        self.assertTrue(updater._LAUNCH_FLAGS & subprocess.CREATE_NO_WINDOW,
                        "必须使用 CREATE_NO_WINDOW，否则会弹出控制台窗口")
        self.assertFalse(updater._LAUNCH_FLAGS & subprocess.DETACHED_PROCESS,
                         "DETACHED_PROCESS 会让 powershell 不执行脚本")

    def test_render_script_replaces_all_placeholders(self):
        target, src, log = Path("D:/安装 目录"), Path("D:/tmp/新包"), Path("D:/tmp/upd.log")
        text = updater.render_script(target, src, "app.exe", 4321, log)
        self.assertNotIn("__", text)
        self.assertIn(str(target), text)
        self.assertIn(str(src), text)
        self.assertIn("$pidToWait = 4321", text)
        self.assertIn("/XD \"$target\\data\" data", text)
        self.assertIn(str(log), text)

    def test_render_script_escapes_quotes(self):
        text = updater.render_script(Path("D:/o'neil"), Path("D:/src"), "a.exe", 1,
                                     Path("D:/l.log"))
        self.assertIn("o''neil", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)

