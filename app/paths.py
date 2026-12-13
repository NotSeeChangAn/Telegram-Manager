"""路径管理：兼容源码运行与 PyInstaller 打包后的 EXE 运行。

数据目录默认在程序所在目录下的 data/：
- data/app.db          SQLite 数据库
- data/config.json     应用配置（API 凭据加密存储）
- data/sessions/       每个账号独立的 Telethon Session 文件
- data/backups/        导入前自动备份与定期本地快照
- data/media/          消息中心下载的媒体文件

支持自定义数据目录：程序目录下的 data_dir.txt 记录目标路径（一行纯文本），
修改后需重启软件生效；程序升级只覆盖程序文件，不会动数据目录。
"""
from __future__ import annotations

import sys
from pathlib import Path


def app_dir() -> Path:
    """程序根目录（打包后为 EXE 所在目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _pointer_file() -> Path:
    return app_dir() / "data_dir.txt"


def custom_data_dir() -> Path | None:
    """读取自定义数据目录；未设置或无效返回 None。"""
    ptr = _pointer_file()
    if not ptr.exists():
        return None
    try:
        text = ptr.read_text("utf-8").strip()
    except Exception:  # noqa: BLE001
        return None
    if not text:
        return None
    p = Path(text).expanduser()
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return p


def set_custom_data_dir(path: str | Path | None):
    """写入/清除自定义数据目录指针（重启后生效）。"""
    ptr = _pointer_file()
    if not path:
        ptr.unlink(missing_ok=True)
        return
    p = Path(path).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    ptr.write_text(str(p), "utf-8")


def data_dir() -> Path:
    custom = custom_data_dir()
    d = custom if custom is not None else app_dir() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def sessions_dir() -> Path:
    d = data_dir() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def backups_dir() -> Path:
    d = data_dir() / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def media_dir() -> Path:
    d = data_dir() / "media"
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "app.db"


def session_path(account_id: int) -> Path:
    """Telethon 会自动追加 .session 后缀，这里返回不含后缀的基础路径。"""
    return sessions_dir() / f"account_{account_id}"
