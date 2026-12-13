"""Telegram 账号管理核心（基于 Telethon，真实 API，无任何模拟）。

架构：
- 独立后台线程运行一个 asyncio 事件循环，所有 Telegram 网络操作都在该循环中执行；
- GUI 线程通过 run()/submit() 把协程投递到后台循环，避免界面卡顿；
- 每个账号一个 AccountHandle，持有独立的 TelegramClient 与独立 Session 文件；
- Telethon 自带断线重连，另加看门狗协程周期性检测连接状态并上报。

合规说明：
- flood_sleep_threshold=0：遇到 FloodWait 不自动 sleep 重试，直接抛错交由上层
  记录并跳过，绝不绕过 Telegram 的限流与反垃圾机制。
"""
from __future__ import annotations

import asyncio
import logging
import re
import socket
import threading
import time
from datetime import datetime
from typing import Callable

from telethon import TelegramClient, events, functions, types, utils
from telethon.errors import (
    AuthKeyUnregisteredError,
    FloodWaitError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    RPCError,
    SessionPasswordNeededError,
    UserDeactivatedBanError,
)

from ..paths import session_path

log = logging.getLogger(__name__)


class NeedPasswordError(Exception):
    """账号开启了两步验证，需要密码。"""


class AccountBannedError(Exception):
    """账号被 Telegram 封禁/停用。"""


class NotLoggedInError(Exception):
    """账号未登录或凭据失效。"""


class AccountFloodError(Exception):
    """账号仍处于 FloodWait 冷却期。"""

    def __init__(self, seconds: int):
        self.seconds = seconds
        super().__init__(f"FloodWait 冷却中，剩余 {seconds} 秒")


def _fmt_dt(dt) -> str:
    """把 Telethon 的 aware datetime 转成本地时间字符串。"""
    if dt is None:
        return ""
    try:
        if getattr(dt, "tzinfo", None) is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:  # noqa: BLE001
        return ""


def _media_info(msg) -> tuple[str, str]:
    """识别消息媒体类型，返回 (类型, 文件名)。"""
    media = getattr(msg, "media", None)
    if media is None:
        return "", ""
    if isinstance(media, types.MessageMediaPhoto):
        return "photo", "图片"
    if isinstance(media, types.MessageMediaDocument):
        doc = getattr(media, "document", None)
        name = ""
        mime = ""
        if doc is not None:
            mime = getattr(doc, "mime_type", "") or ""
            for attr in getattr(doc, "attributes", []) or []:
                fname = getattr(attr, "file_name", None)
                if fname:
                    name = fname
                    break
        if getattr(msg, "voice", None):
            return "voice", name or "语音"
        if getattr(msg, "video", None) or mime.startswith("video"):
            return "video", name or "视频"
        if getattr(msg, "audio", None) or mime.startswith("audio"):
            return "audio", name or "音频"
        if getattr(msg, "sticker", None):
            return "sticker", name or "贴纸"
        return "file", name or "文件"
    if isinstance(media, types.MessageMediaGeo):
        return "geo", "位置"
    if isinstance(media, types.MessageMediaContact):
        return "contact", "联系人"
    if isinstance(media, types.MessageMediaPoll):
        return "poll", "投票"
    return "", ""


def _media_placeholder(media_type: str, media_name: str) -> str:
    """无文字消息在列表里的占位文案。"""
    table = {
        "photo": "[图片]",
        "video": "[视频]",
        "voice": "[语音]",
        "audio": "[音频]",
        "sticker": "[贴纸]",
        "file": "[文件]",
        "geo": "[位置]",
        "contact": "[联系人]",
        "poll": "[投票]",
    }
    base = table.get(media_type, "[媒体]")
    if media_type in ("file", "video", "audio") and media_name and media_name not in base:
        return f"{base} {media_name}"
    return base


def friendly_error(exc: BaseException) -> str:
    """把异常翻译成用户可读的中文说明。"""
    if isinstance(exc, FloodWaitError):
        return f"触发 Telegram 限流（FloodWait），需等待 {exc.seconds} 秒"
    if isinstance(exc, AccountFloodError):
        return f"账号限流冷却中，剩余 {exc.seconds} 秒"
    if isinstance(exc, PhoneCodeInvalidError):
        return "验证码错误"
    if isinstance(exc, PhoneCodeExpiredError):
        return "验证码已过期，请重新发送"
    if isinstance(exc, SessionPasswordNeededError):
        return "该账号开启了两步验证，需要输入密码"
    if isinstance(exc, UserDeactivatedBanError):
        return "账号已被 Telegram 封禁"
    if isinstance(exc, AuthKeyUnregisteredError):
        return "登录凭据已失效，请重新登录"
    if isinstance(exc, (ConnectionError, OSError, asyncio.TimeoutError)):
        detail = str(exc).strip()
        base = "网络连接失败，请检查网络或代理设置"
        if detail:
            base += f"（{detail}）"
        return base
    return str(exc) or exc.__class__.__name__


async def preflight_proxy(proxy: dict, timeout: float = 10.0):
    """经代理实测连接 Telegram 数据中心；失败抛出带明确原因的 OSError。"""
    addr = proxy.get("addr", "127.0.0.1")
    port = int(proxy.get("port", 0))
    ptype = str(proxy.get("proxy_type", "socks5")).lower()
    if ptype in ("socks5", "socks4"):
        from python_socks.async_.asyncio import Proxy
        url = f"{ptype}://{addr}:{port}"
        if proxy.get("username"):
            url = (f"{ptype}://{proxy['username']}:{proxy.get('password', '')}"
                   f"@{addr}:{port}")
        p = Proxy.from_url(url)
        try:
            sock = await asyncio.wait_for(
                p.connect(dest_host="149.154.167.50", dest_port=443),
                timeout=timeout)
            sock.close()
        except asyncio.TimeoutError as e:
            raise OSError(
                f"代理 {addr}:{port} 响应超时，请确认代理软件已开启且节点可用") from e
        except Exception as e:  # noqa: BLE001
            raise OSError(
                f"无法通过代理 {addr}:{port} 连接 Telegram：{e}。"
                "请确认代理软件正在运行、端口与类型填写正确") from e
    else:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(addr, port), timeout=timeout)
            writer.write(b"CONNECT 149.154.167.50:443 HTTP/1.1\r\n"
                         b"Host: 149.154.167.50:443\r\n\r\n")
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout=timeout)
            writer.close()
            if b"200" not in line:
                raise OSError(f"HTTP 代理 {addr}:{port} 拒绝转发：{line!r}")
        except asyncio.TimeoutError as e:
            raise OSError(f"代理 {addr}:{port} 响应超时") from e
        except OSError:
            raise
        except Exception as e:  # noqa: BLE001
            raise OSError(
                f"无法连接代理 {addr}:{port}：{e}。"
                "请确认代理软件正在运行、端口填写正确") from e


class AccountHandle:
    """单个 Telegram 账号的客户端封装（仅在后台事件循环中调用其协程）。"""

    def __init__(self, account_id: int, api_id: int, api_hash: str, loop,
                 proxy=None, notify: Callable[[str, dict], None] | None = None):
        self.account_id = account_id
        self.api_id = api_id
        self.api_hash = api_hash
        self.loop = loop
        self.proxy = proxy
        self.notify = notify
        self.client: TelegramClient | None = None
        self.authorized = False
        self.me: dict | None = None
        self.phone_code_hash = ""
        self.pending_phone = ""
        self.flood_until = 0.0
        self.last_error = ""
        self._proxy_ok = False
        self._watchdog_task: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._qr = None
        self._handler_registered = False
        self._state = ""

    # ---------- 连接 ----------
    def _new_client(self) -> TelegramClient:
        return TelegramClient(
            str(session_path(self.account_id)),
            self.api_id,
            self.api_hash,
            loop=self.loop,
            proxy=self.proxy,
            connection_retries=2,
            retry_delay=1,
            request_retries=2,
            timeout=15,
            flood_sleep_threshold=0,
            device_model="TGMultiHub",
            system_version="Windows",
            app_version="1.0",
        )

    async def ensure_client(self) -> TelegramClient:
        if self.client is None:
            self.client = self._new_client()
        if not self.client.is_connected():
            if self.proxy is not None and not self._proxy_ok:
                await preflight_proxy(self.proxy)
                self._proxy_ok = True
            await self.client.connect()
        return self.client

    async def refresh_auth(self) -> bool:
        await self.ensure_client()
        self.authorized = await self.client.is_user_authorized()
        if self.authorized:
            await self._load_me()
            await self.ensure_handler()
        return self.authorized

    def _set_state(self, state: str, detail: str = "", error: str = ""):
        """上报账号状态（在后台线程调用，由 Backend 转成界面事件并落库）。"""
        self._state = state
        if state in ("disconnected", "auth_required", "reconnecting", "error"):
            self.last_error = error or detail
        if self.notify is not None:
            try:
                self.notify("account_state", {
                    "account_id": self.account_id, "state": state,
                    "detail": detail, "error": error or detail,
                })
            except Exception:  # noqa: BLE001
                log.exception("上报账号状态失败")

    async def connect(self) -> bool:
        """建立连接并校验登录态；状态变化通过 notify 上报。"""
        self._set_state("connecting", "正在连接 Telegram")
        try:
            await self.ensure_client()
            await self.ensure_handler()
            self.authorized = await self.client.is_user_authorized()
        except Exception as e:  # noqa: BLE001
            self._set_state("disconnected", "连接失败", friendly_error(e))
            raise
        if not self.authorized:
            self._set_state("auth_required", "登录凭据失效，需要重新登录")
            return False
        await self._load_me()
        self._set_state("online", "已连接")
        return True

    async def stop(self):
        """主动停止该账号的客户端连接（不注销登录）。"""
        await self.disconnect()
        self._set_state("stopped", "已手动停止")

    async def ensure_handler(self):
        """注册新消息事件（每账号只注册一次）。"""
        if self._handler_registered or self.client is None:
            return
        self.client.add_event_handler(self._on_new_message, events.NewMessage())
        self._handler_registered = True

    async def _on_new_message(self, event):
        """收到新消息：整理成统一结构交给上层（真实事件，不做任何伪造）。"""
        try:
            msg = event.message
            if msg is None or event.chat_id is None:
                return
            chat = event.chat
            if event.is_private:
                peer_type = "user"
            elif event.is_channel:
                peer_type = "channel"
            elif event.is_group:
                peer_type = "group"
            else:
                peer_type = "user"
            title = ""
            username = ""
            if chat is not None:
                title = (getattr(chat, "title", "") or
                         " ".join(filter(None, [getattr(chat, "first_name", ""),
                                                getattr(chat, "last_name", "")])) or
                         getattr(chat, "username", "") or "")
                username = getattr(chat, "username", "") or ""
            sender = event.sender
            sender_name = ""
            if sender is not None:
                sender_name = (getattr(sender, "first_name", "") or "") + \
                              (getattr(sender, "last_name", "") or "") or \
                              getattr(sender, "title", "") or ""
                if not sender_name.strip() and getattr(sender, "username", ""):
                    sender_name = "@" + sender.username
            if not sender_name:
                sender_name = "我" if msg.out else (title or "未知发送者")
            media_type, media_name = _media_info(msg)
            text = msg.message or ""
            if not text and media_type:
                text = _media_placeholder(media_type, media_name)
            payload = {
                "account_id": self.account_id,
                "peer_id": int(event.chat_id),
                "peer_type": peer_type,
                "title": title,
                "username": username,
                "msg_id": int(msg.id),
                "sender_id": int(sender.id) if sender is not None else None,
                "sender_name": sender_name.strip(),
                "text": text,
                "media_type": media_type,
                "media_name": media_name,
                "is_out": 1 if msg.out else 0,
                "msg_date": _fmt_dt(getattr(msg, "date", None)),
            }
            if self.notify is not None:
                self.notify("new_message", payload)
        except Exception as e:  # noqa: BLE001
            log.warning("处理新消息事件失败：%s", e)

    # ---------- 二维码登录 ----------
    async def qr_start(self) -> str:
        """请求二维码登录令牌，返回 tg://login?token=... 字符串。"""
        await self.ensure_client()
        if await self.client.is_user_authorized():
            self.authorized = True
            await self._load_me()
            await self.ensure_handler()
            return ""
        self._qr = await self.client.qr_login()
        return self._qr.url

    async def qr_recreate(self) -> str:
        if self._qr is None:
            return await self.qr_start()
        await self._qr.recreate()
        return self._qr.url

    async def qr_wait(self, timeout: float = 180) -> str:
        """等待扫码结果：ok / password（需要两步验证）/ expired。"""
        if self._qr is None:
            raise ValueError("二维码登录尚未开始")
        try:
            await asyncio.wait_for(self._qr.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            return "expired"
        except SessionPasswordNeededError:
            return "password"
        self.authorized = True
        await self._load_me()
        await self.ensure_handler()
        return "ok"

    async def qr_password(self, password: str) -> str:
        await self.ensure_client()
        await self.client.sign_in(password=password)
        self.authorized = True
        await self._load_me()
        await self.ensure_handler()
        return "ok"

    # ---------- 会话与消息 ----------
    async def sync_conversations(self, limit: int = 120) -> list[dict]:
        """同步会话列表（真实 dialog 数据：未读数、最近一条消息）。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            raise NotLoggedInError("账号未登录")
        out: list[dict] = []
        async for d in self.client.iter_dialogs(limit=limit):
            if d.is_user:
                peer_type = "user"
            elif d.is_channel:
                peer_type = "channel"
            else:
                peer_type = "group"
            entity = d.entity
            title = d.title or d.name or str(d.id)
            username = getattr(entity, "username", "") or ""
            msg = d.message
            text = ""
            media_type = ""
            sender = ""
            if msg is not None:
                text = msg.message or ""
                media_type, media_name = _media_info(msg)
                if not text and media_type:
                    text = _media_placeholder(media_type, media_name)
                sender = "我" if msg.out else title
            out.append({
                "peer_id": int(d.id),
                "peer_type": peer_type,
                "title": title,
                "username": username,
                "unread": int(d.unread_count or 0),
                "last_msg_id": int(msg.id) if msg is not None else 0,
                "last_msg_at": _fmt_dt(msg.date) if msg is not None else "",
                "last_msg_text": text,
                "last_sender": sender,
            })
        return out

    async def fetch_messages(self, peer_id: int, limit: int = 60,
                             before_id: int | None = None) -> list[dict]:
        """拉取某个会话的历史消息（真实 API）。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            raise NotLoggedInError("账号未登录")
        entity = await self.client.get_entity(peer_id)
        kwargs: dict = {"limit": limit}
        if before_id:
            kwargs["offset_id"] = int(before_id)
        out: list[dict] = []
        async for m in self.client.iter_messages(entity, **kwargs):
            media_type, media_name = _media_info(m)
            text = m.message or ""
            if not text and media_type:
                text = _media_placeholder(media_type, media_name)
            sender = m.sender
            sender_name = ""
            if sender is not None:
                sender_name = (" ".join(filter(None, [
                    getattr(sender, "first_name", ""),
                    getattr(sender, "last_name", "")])) or
                    getattr(sender, "title", "") or "")
                if not sender_name and getattr(sender, "username", ""):
                    sender_name = "@" + sender.username
            if not sender_name:
                sender_name = "我" if m.out else ""
            out.append({
                "msg_id": int(m.id),
                "sender_id": int(sender.id) if sender is not None else None,
                "sender_name": sender_name,
                "text": text,
                "media_type": media_type,
                "media_name": media_name,
                "is_out": 1 if m.out else 0,
                "msg_date": _fmt_dt(getattr(m, "date", None)),
            })
        return out

    async def send_text(self, peer_id: int, text: str) -> int:
        """向指定会话发送文本（真实发送），返回消息 ID。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            self.authorized = False
            raise NotLoggedInError("账号未登录或凭据失效")
        entity = await self.client.get_entity(peer_id)
        msg = await self.client.send_message(entity, text)
        return int(msg.id)

    async def mark_read(self, peer_id: int) -> None:
        """把某个会话标记为已读（调用官方 read acknowledge）。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            raise NotLoggedInError("账号未登录")
        entity = await self.client.get_entity(peer_id)
        await self.client.send_read_acknowledge(entity)

    async def download_media(self, peer_id: int, msg_id: int, dest: str) -> str:
        """下载消息中的媒体到本地文件，返回实际保存路径。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            raise NotLoggedInError("账号未登录")
        entity = await self.client.get_entity(peer_id)
        msg = await self.client.get_messages(entity, ids=int(msg_id))
        if msg is None or msg.media is None:
            raise ValueError("该消息没有可下载的媒体")
        path = await self.client.download_media(msg, file=dest)
        if not path:
            raise ValueError("媒体下载失败（Telegram 未返回文件）")
        return str(path)

    # ---------- 看门狗（自动重连状态上报） ----------
    def start_watchdog(self, on_lost: Callable[[int], None] | None = None,
                       on_back: Callable[[int], None] | None = None):
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = self.loop.create_task(
                self._watchdog(on_lost, on_back))

    async def _watchdog(self, on_lost, on_back):
        was_online = bool(self.client and self.client.is_connected())
        while True:
            await asyncio.sleep(20)
            if self.client is None:
                return
            ok = bool(self.client.is_connected())
            if not ok:
                self._set_state("reconnecting", "连接已断开，正在自动重连")
                try:
                    await self.client.connect()
                    ok = bool(self.client.is_connected())
                except Exception as e:  # noqa: BLE001
                    ok = False
                    self._set_state("disconnected", "自动重连失败", friendly_error(e))
            if ok and not was_online:
                if self.notify is not None:
                    self._set_state("online", "重连成功")
                elif on_back is not None:
                    on_back(self.account_id)
            elif not ok and was_online:
                if self.notify is None and on_lost is not None:
                    on_lost(self.account_id)
            was_online = ok

    async def _load_me(self):
        try:
            me = await self.client.get_me()
            self.me = {
                "id": me.id,
                "username": me.username or "",
                "first_name": me.first_name or "",
            }
        except Exception as e:  # noqa: BLE001
            log.warning("获取账号信息失败: %s", e)

    async def disconnect(self):
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            self._watchdog_task = None
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.client = None
        self.authorized = False

    # ---------- 登录 ----------
    async def login_send_code(self, phone: str) -> str:
        """发送验证码。返回 'already'（已登录）或 'code'（等待验证码）。"""
        await self.ensure_client()
        if await self.client.is_user_authorized():
            self.authorized = True
            await self._load_me()
            return "already"
        sent = await self.client.send_code_request(phone)
        self.phone_code_hash = sent.phone_code_hash
        self.pending_phone = phone
        return "code"

    async def login_submit_code(self, phone: str, code: str) -> str:
        """提交验证码。返回 'ok' 或 'password'（需要两步验证密码）。"""
        await self.ensure_client()
        try:
            await self.client.sign_in(
                phone=phone, code=code, phone_code_hash=self.phone_code_hash)
        except SessionPasswordNeededError:
            return "password"
        self.authorized = True
        await self._load_me()
        return "ok"

    async def login_submit_password(self, password: str) -> str:
        await self.ensure_client()
        await self.client.sign_in(password=password)
        self.authorized = True
        await self._load_me()
        return "ok"

    async def logout(self):
        """退出登录：调用官方 LogOut 使服务端凭据失效，然后断开。"""
        if self.client is None:
            return
        try:
            if self.client.is_connected() and await self.client.is_user_authorized():
                await self.client.log_out()
        finally:
            self.authorized = False
            self.me = None
            await self.disconnect()

    # ---------- 群组 ----------
    async def list_dialogs(self) -> list[dict]:
        """列出该账号已加入的群组/频道（真实 API）。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            raise NotLoggedInError("账号未登录")
        result = []
        async for d in self.client.iter_dialogs():
            e = d.entity
            if isinstance(e, (types.Chat, types.ChatForbidden,
                              types.Channel, types.ChannelForbidden)):
                is_channel = isinstance(e, (types.Channel, types.ChannelForbidden))
                forbidden = isinstance(e, (types.ChatForbidden, types.ChannelForbidden))
                result.append({
                    "group_id": d.id,
                    "title": d.title or d.name or str(d.id),
                    "gtype": "channel" if is_channel else "group",
                    "username": getattr(e, "username", "") or "",
                    "is_member": 0 if forbidden else 1,
                })
        return result

    async def check_membership(self, group_id: int) -> bool:
        """检查账号当前是否仍在目标群组中。"""
        await self.ensure_client()
        try:
            entity = await self.client.get_input_entity(group_id)
        except Exception:  # noqa: BLE001
            return False
        try:
            if isinstance(entity, types.InputPeerChannel):
                await self.client(functions.channels.GetParticipantRequest(
                    entity, types.InputPeerSelf()))
            else:
                await self.client(functions.messages.GetFullChatRequest(entity.chat_id))
            return True
        except RPCError:
            return False

    async def join_group(self, link: str) -> dict:
        """通过邀请链接或公开用户名加入群组（真实 API）。"""
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            raise NotLoggedInError("账号未登录")
        link = link.strip()
        if link.startswith("@"):
            entity = await self.client.get_entity(link)
            if isinstance(entity, types.Channel):
                await self.client(functions.channels.JoinChannelRequest(entity))
                return {"group_id": utils.get_peer_id(entity),
                        "title": getattr(entity, "title", ""), "already": False}
            raise ValueError("普通群组无法通过用户名加入，请使用邀请链接")
        if "joinchat/" in link:
            h = link.split("joinchat/")[-1]
        elif "/+" in link:
            h = link.split("/+")[-1]
        elif link.startswith("+"):
            h = link[1:]
        else:
            raise ValueError("无法识别的邀请链接，支持 https://t.me/+xxx、https://t.me/joinchat/xxx 或 @用户名")
        h = re.split(r"[/?\s]", h.strip())[0]
        check = await self.client(functions.messages.CheckChatInviteRequest(h))
        if isinstance(check, types.ChatInviteAlready):
            chat = check.chat
            return {"group_id": utils.get_peer_id(chat),
                    "title": getattr(chat, "title", ""), "already": True}
        updates = await self.client(functions.messages.ImportChatInviteRequest(h))
        if not getattr(updates, "chats", None):
            raise ValueError("邀请链接未返回群组信息，可能已失效或为频道私有链接")
        chat = updates.chats[0]
        return {"group_id": utils.get_peer_id(chat),
                "title": getattr(chat, "title", ""), "already": False}

    # ---------- 发送 ----------
    async def send_message(self, group_id: int, text: str) -> int:
        """真实发送消息，返回消息 ID。FloodWait 时记录冷却并抛错，不绕过限制。"""
        if time.time() < self.flood_until:
            raise AccountFloodError(int(self.flood_until - time.time()))
        async with self._send_lock:
            await self.ensure_client()
            if not await self.client.is_user_authorized():
                self.authorized = False
                raise NotLoggedInError("账号未登录或凭据失效")
            try:
                msg = await self.client.send_message(group_id, text)
                return msg.id
            except FloodWaitError as e:
                self.flood_until = time.time() + e.seconds
                raise
            except UserDeactivatedBanError as e:
                self.authorized = False
                raise AccountBannedError("账号已被 Telegram 封禁") from e

    # ---------- 内联按钮（机器人回复的“下一页”等） ----------
    async def find_inline_button(self, group_id: int, keywords: list[str],
                                  after_id: int | None = None):
        """在 after_id 之后的最新消息中，查找文字包含任一关键词的回调按钮。

        返回 (message, button)；找不到返回 None。只处理 callback 按钮，
        URL 等没有 data 的按钮跳过，避免误点跳转链接。
        每次调用都重新拉取消息，因为翻页后机器人通常会编辑原消息或发新消息。
        """
        await self.ensure_client()
        if not await self.client.is_user_authorized():
            self.authorized = False
            raise NotLoggedInError("账号未登录或凭据失效")
        words = [k.strip().lower() for k in keywords if k and k.strip()]
        if not words:
            return None
        kwargs = {"limit": 10}
        if after_id is not None:
            kwargs["min_id"] = after_id
        async for msg in self.client.iter_messages(group_id, **kwargs):
            buttons = getattr(msg, "buttons", None)
            if not buttons:
                continue
            for row in buttons:
                for btn in row:
                    if getattr(btn, "data", None) is None:
                        continue
                    text = (getattr(btn, "text", "") or "").lower()
                    if any(word in text for word in words):
                        return msg, btn
        return None

    async def click_inline_button(self, message, button):
        """点击内联回调按钮，返回机器人的回调提示（可能为 None）。"""
        return await button.click()


class TelegramManager:
    """管理后台事件循环与所有账号句柄。"""

    def __init__(self, notify=None):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.thread: threading.Thread | None = None
        self.handles: dict[int, AccountHandle] = {}
        self.api_id = 0
        self.api_hash = ""
        self.proxy = None
        self.notify = notify
        self._ready = threading.Event()

    def set_notify(self, notify):
        """设置事件回调（account_state / new_message）。"""
        self.notify = notify
        for h in self.handles.values():
            h.notify = notify

    def start(self):
        self.thread = threading.Thread(
            target=self._run_loop, name="tg-asyncio", daemon=True)
        self.thread.start()
        if not self._ready.wait(10):
            raise RuntimeError("后台事件循环启动失败")

    def _run_loop(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()

    def set_credentials(self, api_id: int, api_hash: str):
        self.api_id = int(api_id or 0)
        self.api_hash = api_hash or ""

    def set_proxy(self, proxy):
        self.proxy = proxy

    def run(self, coro, timeout: float = 180):
        """在后台循环中执行协程并阻塞等待结果（供工作线程调用）。"""
        if self.loop is None:
            raise RuntimeError("后台事件循环未启动")
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout)

    def submit(self, coro):
        """投递协程到后台循环，立即返回 concurrent.futures.Future。"""
        if self.loop is None:
            raise RuntimeError("后台事件循环未启动")
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def get_handle(self, account_id: int) -> AccountHandle:
        h = self.handles.get(account_id)
        if h is None:
            if not self.api_id or not self.api_hash:
                raise ValueError("尚未配置 API 凭据，请先在“设置”页填写 api_id / api_hash")
            h = AccountHandle(account_id, self.api_id, self.api_hash, self.loop,
                              proxy=self.proxy, notify=self.notify)
            self.handles[account_id] = h
        return h

    def drop_handle(self, account_id: int):
        h = self.handles.pop(account_id, None)
        if h is not None:
            self.submit(h.disconnect())

    async def _shutdown(self):
        for h in list(self.handles.values()):
            try:
                await h.disconnect()
            except Exception:  # noqa: BLE001
                pass

    def stop(self):
        if self.loop is not None and self.loop.is_running():
            try:
                fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)
                fut.result(15)
            except Exception:  # noqa: BLE001
                pass
            self.loop.call_soon_threadsafe(self.loop.stop)