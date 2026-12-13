"""应用配置与敏感凭据的本机加密存储。

API Hash 等敏感字段优先使用 Windows DPAPI（CryptProtectData）加密，
密钥由当前 Windows 用户账户派生，其他用户/其他机器无法解密。
非 Windows 平台回退为 Base64 编码（仅防肉眼直读，非强加密）。
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from .paths import data_dir

DEFAULTS = {
    "api_id": 0,
    "api_hash": "",
    "min_interval": 5.0,
    "max_interval": 15.0,
    "proxy_enabled": False,
    "proxy_type": "socks5",
    "proxy_host": "127.0.0.1",
    "proxy_port": 10808,
    "proxy_username": "",
    "proxy_password": "",
    # 后台与界面
    "theme": "light",            # light / dark
    "close_to_tray": True,       # 关闭窗口时最小化到托盘，后台继续运行
    "auto_restore": True,        # 启动后自动恢复已登录账号的连接
    "autostart": False,          # 开机启动（写入 HKCU Run）
    "start_minimized": False,    # 开机启动时只驻留托盘
    # 数据管理
    "backup_auto_days": 7,       # 自动本地快照间隔（天），0 表示关闭
    "backup_keep": 5,            # 保留最近几份自动快照
    "backup_include_proxy": True,  # 导出备份时是否包含代理配置
}


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import ctypes
    import ctypes.wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), buf)
    blob_out = DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def encode_secret(text: str) -> str:
    """加密敏感字符串，返回带前缀的可存储文本。"""
    if not text:
        return ""
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
        except Exception:
            pass
    return "b64:" + base64.b64encode(raw).decode("ascii")


def decode_secret(stored: str) -> str:
    """解密 encode_secret 产生的文本；兼容历史明文。"""
    if not stored:
        return ""
    if stored.startswith("dpapi:"):
        return _dpapi(base64.b64decode(stored[6:]), False).decode("utf-8")
    if stored.startswith("b64:"):
        return base64.b64decode(stored[4:]).decode("utf-8")
    return stored


def config_path() -> Path:
    return data_dir() / "config.json"


def load_config(path: Path | None = None) -> dict:
    cfg = dict(DEFAULTS)
    p = Path(path) if path else config_path()
    if p.exists():
        try:
            raw = json.loads(p.read_text("utf-8"))
            for k in DEFAULTS:
                if k in raw:
                    cfg[k] = raw[k]
            if raw.get("api_hash_enc"):
                cfg["api_hash"] = decode_secret(raw["api_hash_enc"])
            elif raw.get("api_hash"):
                # 备份恢复时的可移植配置里是明文 api_hash（整个备份已加密）
                cfg["api_hash"] = str(raw["api_hash"])
            if raw.get("proxy_password_enc"):
                cfg["proxy_password"] = decode_secret(raw["proxy_password_enc"])
            elif raw.get("proxy_password"):
                cfg["proxy_password"] = str(raw["proxy_password"])
        except Exception:
            # 配置损坏时回退默认值，不阻断程序启动
            pass
    return cfg


def save_config(cfg: dict, path: Path | None = None) -> None:
    p = Path(path) if path else config_path()
    raw = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS
           if k not in ("api_hash", "proxy_password")}
    raw["api_hash_enc"] = encode_secret(cfg.get("api_hash", ""))
    raw["proxy_password_enc"] = encode_secret(cfg.get("proxy_password", ""))
    p.write_text(json.dumps(raw, ensure_ascii=False, indent=2), "utf-8")