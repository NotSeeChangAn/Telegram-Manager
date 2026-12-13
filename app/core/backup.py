"""数据备份与跨电脑迁移。

备份文件是标准 zip，里面只有两个条目：
- manifest.json：格式、版本、创建时间、账号数量、KDF/加密参数（明文，可查看）
- payload.bin：AES-256-GCM 加密后的内层 zip（数据库 + Session + 可移植配置）

密钥用 Argon2id 从用户密码派生（64MB 内存、3 轮、并行 2），每次随机 salt；
Session 与数据库只会以密文落盘，日志里不会出现 Session 内容，也不会进更新包。

导入流程：校验格式 → 派生密钥 → 解密（密码错误会得到明确的提示）→ 校验
SHA-256 与 zip 完整性 → 校验 SQLite 完整性 → 先把当前数据快照到
data/backups/pre_import_<时间>/ → 再替换数据库、Session 与配置。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

try:  # Argon2id（argon2-cffi 已随包提供）
    from argon2.low_level import Type as Argon2Type
    from argon2.low_level import hash_secret_raw
    HAS_ARGON2 = True
except Exception:  # noqa: BLE001
    HAS_ARGON2 = False

from .. import config as app_config

FORMAT = "TGM-BACKUP"
SCHEMA = 1
MANIFEST_NAME = "manifest.json"
PAYLOAD_NAME = "payload.bin"

KDF_TIME_COST = 3
KDF_MEMORY_KIB = 65536
KDF_PARALLELISM = 2
KEY_LEN = 32


class BackupError(Exception):
    """备份/恢复过程中的可读错误。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


# ---------------- 密钥 ----------------
def derive_key(password: str, salt: bytes) -> bytes:
    if not HAS_ARGON2:
        # 缺 argon2 时不应静默降级到弱算法：直接拒绝，避免产生弱备份
        raise BackupError("缺少 argon2-cffi 组件，无法派生备份密钥，请重新安装软件")
    return hash_secret_raw(
        secret=password.encode("utf-8"), salt=salt,
        time_cost=KDF_TIME_COST, memory_cost=KDF_MEMORY_KIB,
        parallelism=KDF_PARALLELISM, hash_len=KEY_LEN,
        type=Argon2Type.ID,
    )


def _aad(manifest: dict) -> bytes:
    """把关键头部字段绑进 GCM 的 AAD，防止篡改 manifest 后仍能解密。"""
    return (f"{manifest.get('format')}|{manifest.get('schema')}|"
            f"{manifest.get('created_at')}|{manifest.get('cipher', {}).get('salt')}|"
            f"{manifest.get('cipher', {}).get('nonce')}").encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------- 导出 ----------------
def _snapshot_db(src: Path, dest: Path) -> None:
    """用 SQLite 官方 backup API 做一致性快照（兼容 WAL 模式）。"""
    src_conn = sqlite3.connect(str(src))
    try:
        dest_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
    finally:
        src_conn.close()


def _portable_config(data_dir_path: Path, include_proxy: bool) -> dict:
    """生成可在新电脑直接使用的配置（api_hash 为明文，外层整体加密）。"""
    cfg = app_config.load_config(data_dir_path / "config.json")
    out = {
        "api_id": cfg.get("api_id", 0),
        "api_hash": cfg.get("api_hash", ""),
        "min_interval": cfg.get("min_interval", 5.0),
        "max_interval": cfg.get("max_interval", 15.0),
        "theme": cfg.get("theme", "light"),
        "close_to_tray": cfg.get("close_to_tray", True),
        "auto_restore": cfg.get("auto_restore", True),
        "backup_auto_days": cfg.get("backup_auto_days", 7),
        "backup_keep": cfg.get("backup_keep", 5),
        "_portable": True,
    }
    if include_proxy:
        out.update({
            "proxy_enabled": cfg.get("proxy_enabled", False),
            "proxy_type": cfg.get("proxy_type", "socks5"),
            "proxy_host": cfg.get("proxy_host", "127.0.0.1"),
            "proxy_port": cfg.get("proxy_port", 10808),
            "proxy_username": cfg.get("proxy_username", ""),
            "proxy_password": cfg.get("proxy_password", ""),
        })
    return out


def _db_summary(db_path: Path) -> dict:
    counts = {"accounts": 0, "groups": 0, "materials": 0, "tasks": 0,
              "messages": 0, "conversations": 0}
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            for key, table in (("accounts", "accounts"), ("groups", "groups"),
                               ("materials", "materials"), ("tasks", "tasks"),
                               ("messages", "messages"),
                               ("conversations", "conversations")):
                try:
                    counts[key] = conn.execute(
                        f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                except sqlite3.Error:
                    counts[key] = 0
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return counts


def create_backup(dest: Path, password: str, data_dir_path: Path,
                  include_proxy: bool = True, app_version: str = "",
                  progress=None) -> dict:
    """导出一个加密备份 zip，返回摘要信息。"""
    if not password or len(password) < 8:
        raise BackupError("备份密码至少 8 位，建议使用字母、数字与符号的组合")
    data_dir_path = Path(data_dir_path)
    db_file = data_dir_path / "app.db"
    if not db_file.exists():
        raise BackupError("没有找到数据库文件，暂无可备份的数据")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    def note(text: str):
        if progress is not None:
            progress(text)

    with tempfile.TemporaryDirectory(prefix="tgm_bak_") as tmp:
        work = Path(tmp)
        inner_zip = work / "payload.zip"
        inner_root = work / "inner"
        inner_root.mkdir()

        note("正在打包数据库…")
        _snapshot_db(db_file, inner_root / "app.db")

        note("正在打包账号 Session…")
        sessions_src = data_dir_path / "sessions"
        sessions_dst = inner_root / "sessions"
        sessions_dst.mkdir()
        session_count = 0
        if sessions_src.is_dir():
            for f in sorted(sessions_src.iterdir()):
                if f.is_file() and f.name.startswith("account_"):
                    shutil.copy2(f, sessions_dst / f.name)
                    session_count += 1

        note("正在整理配置…")
        cfg = _portable_config(data_dir_path, include_proxy)
        (inner_root / "config.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")

        counts = _db_summary(inner_root / "app.db")
        meta = {
            "app": "Telegram Manager",
            "app_version": app_version,
            "created_at": _now(),
            "sessions": session_count,
            "counts": counts,
            "proxy_included": bool(include_proxy),
        }
        (inner_root / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")

        with zipfile.ZipFile(inner_zip, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(inner_root.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(inner_root).as_posix())
        payload = inner_zip.read_bytes()

        note("正在加密（Argon2id + AES-256-GCM）…")
        salt = os.urandom(16)
        nonce = os.urandom(12)
        key = derive_key(password, salt)
        manifest = {
            "format": FORMAT,
            "schema": SCHEMA,
            "app": "Telegram Manager",
            "app_version": app_version,
            "created_at": _now(),
            "sessions": session_count,
            "counts": counts,
            "proxy_included": bool(include_proxy),
            "cipher": {
                "algo": "AES-256-GCM",
                "salt": base64.b64encode(salt).decode("ascii"),
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "kdf": "argon2id",
                "kdf_time_cost": KDF_TIME_COST,
                "kdf_memory_kib": KDF_MEMORY_KIB,
                "kdf_parallelism": KDF_PARALLELISM,
            },
            "payload_sha256": _sha256_bytes(payload),
            "payload_size": len(payload),
        }
        cipher_text = AESGCM(key).encrypt(nonce, payload, _aad(manifest))

        note("正在写入备份文件…")
        tmp_out = dest.with_suffix(dest.suffix + ".tmp")
        with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
            z.writestr(PAYLOAD_NAME, cipher_text)
        os.replace(tmp_out, dest)

    return {
        "path": str(dest),
        "created_at": manifest["created_at"],
        "size": dest.stat().st_size,
        "sessions": session_count,
        "counts": counts,
    }


# ---------------- 查看 ----------------
def read_manifest(zip_path: Path) -> dict:
    zip_path = Path(zip_path)
    if not zip_path.exists():
        raise BackupError(f"备份文件不存在：{zip_path}")
    try:
        with zipfile.ZipFile(zip_path) as z:
            if MANIFEST_NAME not in z.namelist():
                raise BackupError("这不是本软件导出的备份文件（缺少 manifest.json）")
            manifest = json.loads(z.read(MANIFEST_NAME).decode("utf-8"))
    except zipfile.BadZipFile as e:
        raise BackupError("备份文件已损坏或不完整（不是有效的 zip）") from e
    except json.JSONDecodeError as e:
        raise BackupError("备份清单损坏，无法读取版本信息") from e
    if manifest.get("format") != FORMAT:
        raise BackupError("备份格式无法识别，可能来自其他软件")
    if int(manifest.get("schema", 0)) > SCHEMA:
        raise BackupError("备份版本高于当前软件支持的版本，请先升级软件")
    return manifest


def inspect_backup(zip_path: Path) -> dict:
    manifest = read_manifest(zip_path)
    info = dict(manifest)
    info["path"] = str(Path(zip_path))
    info["file_size"] = Path(zip_path).stat().st_size
    return info


# ---------------- 恢复 ----------------
def _safe_extract(zip_path: Path, target: Path) -> None:
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        if bad is not None:
            raise BackupError(f"备份内容已损坏（{bad}），请重新导出或重新下载")
        root = target.resolve()
        for info in z.infolist():
            dest = (root / info.filename).resolve()
            if dest != root and root not in dest.parents:
                raise BackupError("备份包含非法路径，已中止导入")
        z.extractall(root)


def _validate_db(db_path: Path) -> dict:
    """校验数据库完整性与必备表，返回账号/会话数量。"""
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error as e:
        raise BackupError(f"数据库无法打开：{e}") from e
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise BackupError("数据库完整性检查未通过，备份可能已损坏")
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "accounts" not in tables:
            raise BackupError("备份里的数据库缺少账号表，无法恢复")
        accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        conv = 0
        if "conversations" in tables:
            conv = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        return {"accounts": accounts, "conversations": conv}
    except sqlite3.Error as e:
        raise BackupError(f"数据库校验失败：{e}") from e
    finally:
        conn.close()


def snapshot_current(data_dir_path: Path, tag: str = "pre_import",
                     keep: int = 0) -> Path | None:
    """把当前数据目录快照到 backups/ 下（导入前保护，绝不覆盖用户数据）。"""
    data_dir_path = Path(data_dir_path)
    db_file = data_dir_path / "app.db"
    if not db_file.exists():
        return None
    dst = data_dir_path / "backups" / f"{tag}_{_stamp()}"
    dst.mkdir(parents=True, exist_ok=True)
    try:
        if db_file.exists():
            _snapshot_db(db_file, dst / "app.db")
        cfg = data_dir_path / "config.json"
        if cfg.exists():
            shutil.copy2(cfg, dst / "config.json")
        sessions = data_dir_path / "sessions"
        if sessions.is_dir():
            shutil.copytree(sessions, dst / "sessions", dirs_exist_ok=True)
    except Exception as e:  # noqa: BLE001
        raise BackupError(f"导入前备份失败，已中止导入：{e}") from e
    if keep > 0:
        _prune(dst.parent, f"{tag}_", keep)
    return dst


def _prune(folder: Path, prefix: str, keep: int):
    if keep <= 0:
        return
    items = sorted([p for p in folder.iterdir()
                    if p.is_dir() and p.name.startswith(prefix)],
                   key=lambda p: p.name)
    for p in items[:-keep]:
        shutil.rmtree(p, ignore_errors=True)


def auto_snapshot(data_dir_path: Path, keep: int = 5) -> Path | None:
    """定期本地快照（无需密码，仅存本机；用于误操作后回退）。"""
    return snapshot_current(data_dir_path, tag="auto", keep=max(1, keep))


def _discard_db_sidecars(db_file: Path, tries: int = 5) -> None:
    """删除 app.db-wal/-shm；若仍被占用则提示先退出程序（避免半覆盖的坏库）。"""
    try:
        conn = sqlite3.connect(str(db_file))
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    import time
    for suffix in ("-wal", "-shm"):
        p = db_file.with_name(db_file.name + suffix)
        for i in range(tries):
            try:
                p.unlink(missing_ok=True)
                break
            except PermissionError:
                if i == tries - 1:
                    raise BackupError(
                        "数据文件正被占用，请先完全退出软件（含托盘图标）后重试导入")
                time.sleep(0.4)


def restore_backup(backup_path: Path, password: str, data_dir_path: Path,
                   progress=None) -> dict:
    """用备份覆盖当前数据；调用方需先关闭数据库（导入后应重启软件）。"""
    data_dir_path = Path(data_dir_path)
    backup_path = Path(backup_path)
    manifest = read_manifest(backup_path)
    if not password:
        raise BackupError("请输入备份密码")

    def note(text: str):
        if progress is not None:
            progress(text)

    note("正在校验备份与密码…")
    try:
        with zipfile.ZipFile(backup_path) as z:
            cipher_text = z.read(PAYLOAD_NAME)
    except KeyError as e:
        raise BackupError("备份缺少加密数据段，文件不完整") from e
    except zipfile.BadZipFile as e:
        raise BackupError("备份文件已损坏（不是有效的 zip）") from e

    cipher = manifest.get("cipher", {})
    try:
        salt = base64.b64decode(cipher["salt"])
        nonce = base64.b64decode(cipher["nonce"])
    except Exception as e:  # noqa: BLE001
        raise BackupError("备份的加密参数损坏，无法恢复") from e
    key = derive_key(password, salt)
    try:
        payload = AESGCM(key).decrypt(nonce, cipher_text, _aad(manifest))
    except InvalidTag as e:
        raise BackupError("备份密码错误，或文件已被篡改（请确认密码后重试）") from e

    expect = manifest.get("payload_sha256", "")
    if expect and _sha256_bytes(payload) != expect:
        raise BackupError("备份内容校验失败（SHA-256 不一致），文件可能已损坏")

    with tempfile.TemporaryDirectory(prefix="tgm_restore_") as tmp:
        work = Path(tmp)
        inner_zip = work / "payload.zip"
        inner_zip.write_bytes(payload)
        staging = work / "inner"
        note("正在解包备份…")
        try:
            _safe_extract(inner_zip, staging)
        except zipfile.BadZipFile as e:
            raise BackupError("备份内容不是有效的 zip，无法恢复") from e

        db_src = staging / "app.db"
        if not db_src.exists():
            raise BackupError("备份里没有数据库文件")
        note("正在检查数据库完整性…")
        summary = _validate_db(db_src)

        note("正在保护当前数据（自动备份）…")
        safety = snapshot_current(data_dir_path, tag="pre_import")

        note("正在恢复账号与数据库…")
        data_dir_path.mkdir(parents=True, exist_ok=True)
        # 旧库可能还有 WAL 残留：先 checkpoint 再删除，仍被占用则给出明确提示
        _discard_db_sidecars(data_dir_path / "app.db")
        shutil.copy2(db_src, data_dir_path / "app.db")

        note("正在恢复账号 Session…")
        sessions_src = staging / "sessions"
        sessions_dst = data_dir_path / "sessions"
        if sessions_src.is_dir():
            sessions_dst.mkdir(parents=True, exist_ok=True)
            for f in sessions_dst.iterdir():
                if f.is_file() and f.name.startswith("account_"):
                    f.unlink(missing_ok=True)
            for f in sessions_src.iterdir():
                if f.is_file():
                    shutil.copy2(f, sessions_dst / f.name)

        note("正在恢复配置…")
        cfg_src = staging / "config.json"
        if cfg_src.exists():
            portable = json.loads(cfg_src.read_text("utf-8"))
            cfg = dict(app_config.DEFAULTS)
            for k in app_config.DEFAULTS:
                if k in portable:
                    cfg[k] = portable[k]
            # 重新按本机 Windows 账户加密 api_hash / 代理密码
            app_config.save_config(cfg, data_dir_path / "config.json")

    return {
        "accounts": summary["accounts"],
        "conversations": summary["conversations"],
        "sessions": len(list((data_dir_path / "sessions").glob("account_*")))
        if (data_dir_path / "sessions").is_dir() else 0,
        "safety_backup": str(safety) if safety else "",
        "created_at": manifest.get("created_at", ""),
        "app_version": manifest.get("app_version", ""),
        "need_restart": True,
    }


def list_local_backups(data_dir_path: Path) -> list[dict]:
    """列出本机自动快照（导入前保护、定期快照），按时间倒序。"""
    folder = Path(data_dir_path) / "backups"
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.iterdir(), key=lambda x: x.name, reverse=True):
        if p.is_dir():
            db = p / "app.db"
            out.append({
                "path": str(p),
                "name": p.name,
                "created": p.name.split("_", 2)[-1] if "_" in p.name else p.name,
                "size": db.stat().st_size if db.exists() else 0,
            })
    return out

