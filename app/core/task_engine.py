"""多账号发送任务引擎。

- 任务在后台 asyncio 循环中以协程运行，多个任务可并行；
- 同一任务内按自定义顺序依次发送，账号之间使用固定/随机间隔；
- 支持暂停/恢复/终止；暂停期间协程保持存活，恢复后继续；
- 每次发送前检查：入群状态、素材全局去重（任何账号发过的素材不再使用）；
- FloodWait/封禁/失败均如实记录，不绕过 Telegram 限制。
"""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from datetime import datetime

from telethon.errors import FloodWaitError

from .tg_manager import (
    AccountBannedError,
    AccountFloodError,
    friendly_error,
)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class EngineStopped(Exception):
    """任务被用户终止。"""


@dataclass
class SendOutcome:
    status: str  # success / failed / skipped
    content: str = ""
    error: str = ""
    message_id: int | None = None


class TaskEngine:
    def __init__(self, db, manager, emit, settings: dict):
        """
        db: Database 实例
        manager: TelegramManager 实例
        emit(event_type, payload): 线程安全的事件回调（GUI 用信号转发）
        settings: 共享配置字典（读取去重历史条数等）
        """
        self.db = db
        self.mgr = manager
        self.emit = emit
        self.settings = settings
        self._controls: dict[int, dict] = {}
        self._running: set[int] = set()

    # ---------------- 控制 ----------------
    def is_running(self, task_id: int) -> bool:
        return task_id in self._running

    def start_task(self, task_id: int) -> bool:
        if task_id in self._running:
            return False
        task = self.db.get_task(task_id)
        if task is None:
            return False
        ctl = {"pause": asyncio.Event(), "stop": asyncio.Event()}
        self._controls[task_id] = ctl
        self._running.add(task_id)
        self.db.update_task(task_id, status="running", started_at=_now(),
                            finished_at=None, last_error="", progress_done=0)
        self.mgr.submit(self._run(task_id, ctl))
        return True

    def pause_task(self, task_id: int) -> bool:
        ctl = self._controls.get(task_id)
        if ctl is not None and task_id in self._running:
            self.mgr.loop.call_soon_threadsafe(ctl["pause"].set)
            self.db.update_task(task_id, status="paused")
            self.emit("task_progress", {"task_id": task_id, "status": "paused"})
            return True
        return False

    def resume_task(self, task_id: int) -> bool:
        ctl = self._controls.get(task_id)
        if ctl is not None and task_id in self._running:
            self.mgr.loop.call_soon_threadsafe(ctl["pause"].clear)
            self.db.update_task(task_id, status="running")
            self.emit("task_progress", {"task_id": task_id, "status": "running"})
            return True
        return False

    def stop_task(self, task_id: int) -> bool:
        ctl = self._controls.get(task_id)
        if ctl is not None:
            self.mgr.loop.call_soon_threadsafe(ctl["stop"].set)
            self.mgr.loop.call_soon_threadsafe(ctl["pause"].clear)
            return True
        self.db.update_task(task_id, status="stopped", finished_at=_now())
        self.emit("task_progress", {"task_id": task_id, "status": "stopped"})
        return False

    # ---------------- 执行 ----------------
    async def _run(self, task_id: int, ctl: dict):
        task = self.db.get_task(task_id)
        items = self.db.list_task_items(task_id)
        group_row = self.db.get_group(task["group_row_id"]) if task else None
        rounds = max(1, int(task["repeat_count"])) if task else 1
        total = len(items) * rounds
        done = 0
        self.db.update_task(task_id, progress_total=total)
        self.emit("task_progress", {"task_id": task_id, "done": 0,
                                    "total": total, "status": "running"})
        self._log("info", task_id, f"任务「{task['name']}」开始执行，共 {total} 次发送")
        try:
            if group_row is None:
                raise RuntimeError("任务绑定的目标群组不存在，请编辑任务重新选择群组")
            if not items:
                raise RuntimeError("任务没有参与账号，请编辑任务添加账号")
            for rnd in range(rounds):
                used_in_round: set[str] = set()
                for idx, item in enumerate(items):
                    await self._check_control(ctl)
                    account = self.db.get_account(item["account_id"])
                    if account is None:
                        outcome = SendOutcome("skipped", error="账号已被删除")
                    else:
                        outcome = await self._send_one(
                            task_id, task, item, account, group_row,
                            used_in_round)
                    done += 1
                    record_id = self._record(
                        task_id, item, account, group_row, outcome)
                    self.db.update_task(task_id, progress_done=done)
                    self.emit("task_progress", {
                        "task_id": task_id, "done": done, "total": total,
                        "status": "running"})
                    self.emit("send_record", {
                        "task_id": task_id,
                        "account_id": item["account_id"],
                        "status": outcome.status})
                    if rnd == rounds - 1 and idx == len(items) - 1:
                        break
                    await self._between_sends(
                        task, ctl, item, group_row, outcome, record_id)
            self.db.update_task(task_id, status="finished", finished_at=_now())
            self.emit("task_progress", {"task_id": task_id, "done": done,
                                        "total": total, "status": "finished"})
            self._log("info", task_id, f"任务「{task['name']}」执行完成")
        except EngineStopped:
            self.db.update_task(task_id, status="stopped", finished_at=_now())
            self.emit("task_progress", {"task_id": task_id, "done": done,
                                        "total": total, "status": "stopped"})
            self._log("warning", task_id, "任务已被用户终止")
        except Exception as e:  # noqa: BLE001
            err = friendly_error(e)
            self.db.update_task(task_id, status="failed", finished_at=_now(),
                                last_error=err)
            self.emit("task_progress", {"task_id": task_id, "done": done,
                                        "total": total, "status": "failed"})
            self._log("error", task_id, f"任务失败：{err}")
        finally:
            self._running.discard(task_id)
            self._controls.pop(task_id, None)

    async def _check_control(self, ctl: dict):
        if ctl["stop"].is_set():
            raise EngineStopped()
        while ctl["pause"].is_set():
            if ctl["stop"].is_set():
                raise EngineStopped()
            await asyncio.sleep(0.3)

    def _random_interval(self, task: dict) -> float:
        lo = max(0.0, float(task["interval_min"]))
        hi = max(lo, float(task["interval_max"]))
        return random.uniform(lo, hi) if hi > lo else lo

    async def _sleep_interval(self, task: dict, ctl: dict,
                               delay: float | None = None):
        if delay is None:
            delay = self._random_interval(task)
        end = time.monotonic() + delay
        while True:
            if ctl["stop"].is_set():
                raise EngineStopped()
            remain = end - time.monotonic()
            if remain <= 0:
                return
            await asyncio.sleep(min(0.3, remain))

    async def _interruptible_sleep(self, ctl: dict, seconds: float,
                                   end_ref: dict | None = None):
        """可被终止/暂停打断的等待；暂停期间冻结倒计时并顺延截止时间。"""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            if ctl["stop"].is_set():
                raise EngineStopped()
            if ctl["pause"].is_set():
                paused_at = time.monotonic()
                while ctl["pause"].is_set():
                    if ctl["stop"].is_set():
                        raise EngineStopped()
                    await asyncio.sleep(0.3)
                shifted = time.monotonic() - paused_at
                deadline += shifted
                if end_ref is not None:
                    end_ref["end"] += shifted
                continue
            remain = deadline - time.monotonic()
            if remain <= 0:
                return
            await asyncio.sleep(min(0.3, remain))

    @staticmethod
    def _parse_keywords(raw: str) -> list[str]:
        """解析逗号/顿号/分号分隔的按钮关键词。"""
        if not raw:
            return []
        normalized = (raw.replace("，", ",").replace("、", ",")
                       .replace(";", ",").replace("；", ","))
        return [k.strip() for k in normalized.split(",") if k.strip()]

    async def _between_sends(self, task: dict, ctl: dict, item: dict,
                             group_row: dict, outcome: SendOutcome,
                             record_id: int | None):
        """两次发送之间的间隔：开启自动点击时，在间隔窗口内随机翻页。"""
        delay = self._random_interval(task)
        can_click = (
            bool(task.get("auto_click"))
            and outcome.status == "success"
            and outcome.message_id is not None
        )
        if not can_click:
            await self._sleep_interval(task, ctl, delay)
            return
        try:
            handle = self.mgr.get_handle(item["account_id"])
        except Exception as e:  # noqa: BLE001
            self._log("warning", task["id"],
                      f"自动点击未执行：{friendly_error(e)}")
            await self._sleep_interval(task, ctl, delay)
            return
        summary = await self._click_in_window(
            task, ctl, handle, group_row["group_id"],
            outcome.message_id, delay)
        if summary and record_id is not None:
            self.db.update_send_record_click(record_id, summary)

    async def _click_in_window(self, task: dict, ctl: dict, handle,
                               group_id: int, sent_msg_id: int,
                               window: float) -> str:
        """在发送间隔窗口内等待机器人回复并随机点击“下一页”。

        窗口时间到或次数点完即返回；暂停期间冻结倒计时。
        返回写入发送记录的点击摘要。
        """
        task_id = task["id"]
        keywords = self._parse_keywords(task.get("click_keywords", ""))
        if not keywords:
            # 关键词为空时不点击，但仍占满本次发送间隔
            await self._interruptible_sleep(ctl, window)
            return ""
        try:
            n_min = max(0, int(task.get("click_min", 1)))
            n_max = max(n_min, int(task.get("click_max", 3)))
        except (TypeError, ValueError):
            n_min, n_max = 1, 3
        target = random.randint(n_min, n_max)
        try:
            wait_reply = max(0.0, float(task.get("click_wait_reply", 8) or 0))
        except (TypeError, ValueError):
            wait_reply = 8.0
        try:
            gap_lo = max(0.0, float(task.get("click_gap_min", 1) or 0))
            gap_hi = max(gap_lo, float(task.get("click_gap_max", 3) or 0))
        except (TypeError, ValueError):
            gap_lo, gap_hi = 1.0, 3.0

        end_ref = {"end": time.monotonic() + max(0.0, window)}
        clicked = 0
        last_error = ""

        async def wait(seconds: float):
            await self._interruptible_sleep(ctl, seconds, end_ref)

        while clicked < target:
            if end_ref["end"] - time.monotonic() <= 0:
                break
            try:
                found = await handle.find_inline_button(
                    group_id, keywords, after_id=sent_msg_id)
            except FloodWaitError as e:
                last_error = f"点击触发限流，需等待 {e.seconds} 秒，停止本次翻页"
                self._log("warning", task_id, last_error)
                break
            except Exception as e:  # noqa: BLE001
                last_error = friendly_error(e)
                self._log("warning", task_id,
                          f"查找机器人按钮失败：{last_error}")
                break

            if found is None:
                # 首次等待机器人回复；之后短轮询，等待翻页后出现新按钮
                cap = wait_reply if clicked == 0 else 1.5
                remain = end_ref["end"] - time.monotonic()
                if remain <= 0:
                    break
                await wait(min(cap, remain))
                continue

            # 查找期间窗口可能已耗尽，不再发起新的点击
            if end_ref["end"] - time.monotonic() <= 0:
                break
            msg, btn = found
            btn_text = getattr(btn, "text", "") or ""
            try:
                await handle.click_inline_button(msg, btn)
            except FloodWaitError as e:
                last_error = f"点击触发限流，需等待 {e.seconds} 秒，停止本次翻页"
                self._log("warning", task_id, last_error)
                break
            except Exception as e:  # noqa: BLE001
                last_error = friendly_error(e)
                self._log("warning", task_id,
                          f"点击「{btn_text}」失败：{last_error}")
                break

            clicked += 1
            self._log("info", task_id,
                      f"自动点击「{btn_text}」第 {clicked}/{target} 次")
            if clicked >= target:
                break
            gap = random.uniform(gap_lo, gap_hi) if gap_hi > gap_lo else gap_lo
            remain = end_ref["end"] - time.monotonic()
            if remain <= 0:
                break
            await wait(min(gap, remain))

        # 点完后把窗口剩余时间等完，保持账号间隔总时长不变
        remain = end_ref["end"] - time.monotonic()
        if remain > 0:
            await wait(remain)

        if clicked > 0:
            if clicked < target:
                return f"间隔内点击 {clicked}/{target} 次（时间不足）"
            return f"自动点击 {clicked} 次"
        if target == 0:
            return "本次随机点击次数为 0"
        if last_error:
            return f"未点击：{last_error}"
        if end_ref["end"] - time.monotonic() <= 0:
            return "间隔时间不足，未完成点击"
        return "间隔内未找到可点击的按钮"

    # ---------------- 单次发送 ----------------
    async def _send_one(self, task_id: int, task: dict, item: dict,
                        account: dict, group_row: dict,
                        used_in_round: set[str] | None = None) -> SendOutcome:
        aid = account["id"]
        if not group_row["is_member"]:
            return SendOutcome("skipped", error="该账号未加入目标群组")
        content = self._pick_content(task, item, group_row["group_id"],
                                     used_in_round)
        if content is None:
            return SendOutcome(
                "skipped", error="没有可用的不重复素材（素材不足或均已被账号使用过）")
        if used_in_round is not None:
            used_in_round.add(content)
        claimed = task["content_mode"] != "custom"

        def give_back():
            """没发出去就把占用退回，素材留给别的账号。"""
            if claimed:
                self.db.release_material(content, aid)

        try:
            handle = self.mgr.get_handle(aid)
        except ValueError as e:
            give_back()
            return SendOutcome("failed", content=content, error=str(e))
        if not handle.authorized:
            try:
                ok = await handle.refresh_auth()
            except Exception as e:  # noqa: BLE001
                give_back()
                return SendOutcome("failed", content=content,
                                   error=friendly_error(e))
            if not ok:
                give_back()
                return SendOutcome("failed", content=content,
                                   error="账号未登录，请先在账号管理中登录")
        try:
            msg_id = await handle.send_message(group_row["group_id"], content)
        except (FloodWaitError, AccountFloodError) as e:
            secs = getattr(e, "seconds", 0)
            err = f"触发限流 FloodWait，需等待 {secs} 秒，本次跳过（遵守平台限制）"
            self.db.update_task_item(item["id"], status="failed", last_error=err)
            give_back()
            return SendOutcome("failed", content=content, error=err)
        except AccountBannedError as e:
            self.db.update_account(aid, status="banned", last_error=str(e))
            self.db.update_task_item(item["id"], status="failed", last_error=str(e))
            give_back()
            return SendOutcome("failed", content=content, error=str(e))
        except Exception as e:  # noqa: BLE001
            err = friendly_error(e)
            self.db.update_task_item(item["id"], status="failed", last_error=err)
            give_back()
            return SendOutcome("failed", content=content, error=err)
        self.db.update_task_item(item["id"], status="sent",
                                 last_content=content, last_error="")
        self.db.update_account(aid, sent_total=int(account["sent_total"] or 0) + 1)
        if task["content_mode"] != "custom":
            self.db.mark_content_used(content, aid)
        return SendOutcome("success", content=content, message_id=msg_id)

    def _pick_content(self, task: dict, item: dict, group_id: int,
                      used_in_round: set[str] | None = None) -> str | None:
        """随机模式只选未被任何账号使用过的素材；同轮内互不相同。

        全局规则：任何账号成功发送过的素材，其他所有账号都不再使用。
        """
        if task["content_mode"] == "custom":
            text = (item["custom_content"] or "").strip()
            return text or None
        used = used_in_round or set()
        candidates = [m["content"].strip() for m in self.db.available_materials()
                      if m["content"].strip() and m["content"].strip() not in used]
        if not candidates:
            return None
        if task["dedup"]:
            used_global = self.db.used_contents()
            candidates = [c for c in candidates if c not in used_global]
            if not candidates:
                return None
        random.shuffle(candidates)
        # 抢占用：多个任务并行时可能同时选中同一素材，只有先占到的账号会发送
        for content in candidates:
            if self.db.claim_material(content, item["account_id"]):
                return content
        return None

    # ---------------- 记录 ----------------
    def _record(self, task_id: int, item: dict, account: dict | None,
                group_row: dict | None, outcome: SendOutcome) -> int:
        record_id = self.db.add_send_record(
            task_id, item["account_id"],
            group_row["group_id"] if group_row else None,
            outcome.content, outcome.status, outcome.error,
            outcome.message_id)
        return record_id
        label = ((account["label"] or account["phone"] or f"账号{item['account_id']}")
                 if account else f"账号{item['account_id']}")
        desc = {
            "success": "发送成功",
            "failed": f"发送失败：{outcome.error}",
            "skipped": f"跳过：{outcome.error}",
        }.get(outcome.status, outcome.status)
        level = {"success": "info", "skipped": "warning"}.get(outcome.status, "error")
        self._log(level, task_id, f"[{label}] {desc}")

    def _log(self, level: str, task_id: int, message: str):
        source = f"任务{task_id}"
        self.db.add_log(level, source, message)
        self.emit("log", {"level": level, "source": source, "message": message})