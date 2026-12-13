"""把新版本发布到 GitHub Releases（本机维护用，不随软件分发）。

凭据存放在 %APPDATA%\\TelegramHub\\github_token.bin，用 Windows DPAPI
（CurrentUser 作用域）加密，只有当前 Windows 账户能解密。

用法：
    python tools/publish_release.py --check
    python tools/publish_release.py --version 1.1.2 --exe "包_EXE_v1.1.2.zip" ^
        [--source "包_源码_v1.1.2.zip"] [--notes-file 更新说明.md] [--no-proxy]

发布前请先在 app/__init__.py 里改好版本号，并用同一版本号命名 zip。

更新说明保持简洁：一两句话、直说改了什么（例如“素材库生成逻辑修复”）。
说明会原样显示在软件的更新弹窗里，长篇分点没人看。
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN_FILE = Path(os.environ.get("APPDATA", "")) / "TelegramHub" / "github_token.bin"
META_FILE = TOKEN_FILE.with_name("meta.json")
DEFAULT_REPO = "NotSeeChangAn/Telegram-Manager"
DEFAULT_PROXY = ("127.0.0.1", 10808)


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def read_token() -> str:
    """解密本机保存的 GitHub 令牌。"""
    if not TOKEN_FILE.exists():
        raise SystemExit(
            "没有找到已保存的凭据，需要重新走一次设备码授权。\n"
            f"（期望路径：{TOKEN_FILE}）"
        )
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    in_blob, _keep = _make_blob(TOKEN_FILE.read_bytes())
    out_blob = _Blob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    )
    if not ok:
        raise SystemExit("凭据解密失败：只有当初保存它的 Windows 账户才能读取。")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("ascii").strip()
    finally:
        kernel32.LocalFree(out_blob.pbData)


def setup_proxy(enabled: bool) -> None:
    if not enabled:
        return
    try:
        import socks  # PySocks
    except ImportError:
        return
    host, port = DEFAULT_PROXY
    try:
        with socket.create_connection((host, port), timeout=1):
            pass
    except OSError:
        return
    socks.set_default_proxy(socks.SOCKS5, host, port, rdns=True)
    socket.socket = socks.socksocket


def api(token: str, method: str, url: str, payload=None, raw: bytes | None = None,
        content_type: str = "application/json"):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tghub-publish",
    }
    if raw is not None:
        data = raw
        headers["Content-Type"] = content_type
    elif payload is not None:
        data = json.dumps(payload).encode("utf-8")
    else:
        data = None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=600) as resp:
        body = resp.read()
    return json.loads(body.decode("utf-8")) if body else {}


def load_repo() -> str:
    if META_FILE.exists():
        try:
            return json.loads(META_FILE.read_text("utf-8")).get("repo") or DEFAULT_REPO
        except Exception:
            pass
    return DEFAULT_REPO


def check(token: str, repo: str) -> None:
    me = api(token, "GET", "https://api.github.com/user")
    print(f"账号：{me.get('login')}")
    rel = api(token, "GET", f"https://api.github.com/repos/{repo}/releases/latest")
    print(f"仓库：{repo}")
    print(f"最新版本：{rel.get('tag_name')}  prerelease={rel.get('prerelease')}")
    for a in rel.get("assets", []):
        print(f"  - {a['name']}  {a['size']} B  {a.get('digest')}")


def publish(token: str, repo: str, version: str, exe: Path, source: Path | None,
            notes: str) -> None:
    tag = version if version.startswith("v") else f"v{version}"
    body = notes.strip() or f"## {tag}\n"
    rel = api(token, "POST", f"https://api.github.com/repos/{repo}/releases", {
        "tag_name": tag,
        "target_commitish": "main",
        "name": tag,
        "body": body,
        "draft": False,
        "prerelease": False,
    })
    print(f"已创建 Release：{rel['html_url']}")
    upload_url = rel["upload_url"].split("{")[0]
    files = [(exe, f"TelegramManager_EXE_{tag}.zip")]
    if source is not None:
        files.append((source, f"TelegramManager_Source_{tag}.zip"))
    for path, name in files:
        data = path.read_bytes()
        local = hashlib.sha256(data).hexdigest()
        asset = api(token, "POST", f"{upload_url}?name={urllib.parse.quote(name)}",
                    raw=data, content_type="application/zip")
        ok = asset.get("digest") == f"sha256:{local}"
        print(f"  已上传 {asset['name']}  {asset['size']} B  校验={'OK' if ok else '不一致'}")
        if not ok:
            raise SystemExit(f"哈希校验失败：remote={asset.get('digest')} local=sha256:{local}")
    print(f"完成，下载地址：{rel['html_url']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="发布新版本到 GitHub Releases")
    ap.add_argument("--check", action="store_true", help="仅核对凭据与线上最新版本")
    ap.add_argument("--version", help="版本号，如 1.1.2")
    ap.add_argument("--exe", help="EXE 包路径")
    ap.add_argument("--source", help="源码包路径（可选）")
    ap.add_argument("--notes-file", help="更新说明 Markdown 文件")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--no-proxy", action="store_true")
    args = ap.parse_args(argv)

    setup_proxy(not args.no_proxy)
    token = read_token()
    repo = args.repo or load_repo()

    if args.check or not args.version:
        check(token, repo)
        return 0

    if not args.exe:
        raise SystemExit("发布需要 --exe 指定 EXE 压缩包")
    exe = Path(args.exe)
    if not exe.exists():
        raise SystemExit(f"找不到文件：{exe}")
    source = Path(args.source) if args.source else None
    if source is not None and not source.exists():
        raise SystemExit(f"找不到文件：{source}")
    notes = Path(args.notes_file).read_text("utf-8") if args.notes_file else ""
    publish(token, repo, args.version, exe, source, notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())


