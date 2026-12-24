from __future__ import annotations

import asyncio
import base64
import copy
import html
import re
import time
import uuid
import random
from datetime import datetime, timedelta
from pathlib import Path

from ..core.constant import BANNER_PATH
from ..core.models import RenderPayload
from ..core.utils import create_qrcode, image_to_base64, is_height_valid, render_text_to_plain
from ..log import logger
from .transport import at_segment, text_segment

ACTIONS = {
    "DYNAMIC_TYPE_AV": "投稿了新视频", "DYNAMIC_TYPE_ARTICLE": "发布了新专栏",
    "DYNAMIC_TYPE_DRAW": "发布了新图文", "DYNAMIC_TYPE_WORD": "发布了新动态",
    "DYNAMIC_TYPE_FORWARD": "转发了新动态",
}
MAX_FAILED_RECORDS = 50
PENDING_STATUSES = ("retrying", "deferred", "failed", "legacy")
QUIET_TIME_FORMAT = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
RenderCache = dict[tuple[str, str, str | int, bool], str | None]


class SubscriptionEngine:
    def __init__(self, plugin):
        self.plugin = plugin
        self.store = plugin.store
        self.parser = plugin.parser
        self.transport = plugin.transport
        self.client = plugin.client
        self.lock = asyncio.Lock()
        self.silent_until = 0.0
        self.summary_cache = {}
        self._in_flight_retries: set[str] = set()
        self._retry_lock = asyncio.Lock()
        self._poll_backoff: dict[int, float] = {}
        self.due: dict[int, float] = {}
        self._risk_notified_at = -float("inf")
        self._risk_polls = 0
        self._invalid_quiet_hours: tuple[str, str] | None = None

    @property
    def config(self):
        return self.plugin.config

    def quiet_hours_end(self, now: datetime | None = None) -> datetime | None:
        push = self.config.push
        if not push.quiet_hours_enabled:
            self._invalid_quiet_hours = None
            return None
        start, end = push.quiet_hours_start, push.quiet_hours_end
        if start == end or not (QUIET_TIME_FORMAT.fullmatch(start) and QUIET_TIME_FORMAT.fullmatch(end)):
            if self._invalid_quiet_hours != (start, end):
                logger.warning("免打扰时段未生效：起止时间相同或不是有效的二十四小时制时间")
                self._invalid_quiet_hours = (start, end)
            return None
        self._invalid_quiet_hours = None
        now = datetime.now() if now is None else now
        current = now.strftime("%H:%M")
        if start < end:
            if not start <= current < end:
                return None
        elif end <= current < start:
            return None
        hour, minute = map(int, end.split(":"))
        boundary = now.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
        return boundary + timedelta(days=1) if start > end and current >= start else boundary

    def quiet_hours_status(self) -> dict:
        push = self.config.push
        return {"enabled": push.quiet_hours_enabled, "active": self.quiet_hours_end() is not None,
                "start": push.quiet_hours_start, "end": push.quiet_hours_end, "mode": push.quiet_hours_mode}

    def backoff_status(self, names: dict[int, str]) -> list[dict]:
        now = time.monotonic()
        return [
            {"uid": str(uid), "up_name": names.get(uid, ""), "retry_in_secs": int(self.due[uid] - now),
             "delay_secs": int(delay)}
            for uid, delay in sorted(self._poll_backoff.items()) if self.due.get(uid, 0) > now
        ]

    async def save_runtime(self, key: str, value):
        async with self.store._write_lock:
            self.store.data[key] = value
            await self.store.save()

    def pending(self) -> dict:
        raw = self.store.data.get("pending_deliveries", {})
        if not isinstance(raw, dict):
            return {}
        result = {}
        for key, record in raw.items():
            if not isinstance(record, dict):
                continue
            item = copy.deepcopy(record)
            item.setdefault("id", key)
            item.setdefault("status", "legacy" if "payload" not in item else "retrying")
            item.setdefault("retry_count", 0)
            item.setdefault("max_retries", int(self.config.push.retry_max_attempts))
            item.setdefault("next_retry_at", 0)
            item.setdefault("last_error", "")
            result[key] = item
        return result

    @staticmethod
    def key(stream_id: str, uid: int) -> str:
        return f"{stream_id}/{uid}"

    @staticmethod
    def _compact_payload(payload: RenderPayload, category: str) -> dict:
        data = payload.to_dict()
        # Strip deterministic/large base64 assets before persisting; restored before retry.
        data["banner"] = ""
        data["qrcode"] = ""
        if category == "live" and str(data.get("avatar") or "").startswith("data:"):
            data["avatar"] = ""
        return data

    def _restore_payload(self, data: dict, category: str) -> RenderPayload:
        payload = RenderPayload.from_dict(data)
        if not payload.banner:
            payload.banner = image_to_base64(BANNER_PATH)
        if payload.url and not payload.qrcode:
            payload.qrcode = create_qrcode(payload.url)
        if category == "live" and not payload.avatar:
            payload.avatar = image_to_base64(self.plugin.logo.get_active_path())
        return payload

    @staticmethod
    def _format_error(exc: Exception) -> str:
        detail = str(exc).strip()
        return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__

    @staticmethod
    def _prune_failed(pending: dict) -> dict:
        failed_keys = [
            key for key, record in pending.items()
            if isinstance(record, dict) and record.get("status") == "failed"
        ]
        if len(failed_keys) > MAX_FAILED_RECORDS:
            failed_keys.sort(key=lambda k: (pending[k].get("last_attempt_at", 0), pending[k].get("time", 0)))
            for key in failed_keys[:-MAX_FAILED_RECORDS]:
                pending.pop(key, None)
        return pending

    async def mark_pending(self, stream_id: str, uid: int, **details):
        now = int(time.time())
        task_id = str(details.pop("id", "") or self.key(stream_id, uid))
        async with self.store._write_lock:
            pending = copy.deepcopy(self.store.data.get("pending_deliveries", {}))
            if not isinstance(pending, dict):
                pending = {}
            pending[task_id] = {
                "id": task_id,
                "stream_id": stream_id,
                "uid": int(uid),
                "time": now,
                "last_attempt_at": now,
                **details,
            }
            self.store.data["pending_deliveries"] = self._prune_failed(pending)
            await self.store.save()
        return task_id

    async def _enqueue_retry(
        self,
        stream_id: str,
        uid: int,
        payload: RenderPayload,
        category: str,
        offline: bool,
        error_text: str,
        *,
        defer_until: float | None = None,
        **state,
    ) -> dict:
        now = time.time()
        now_int = int(now)
        max_retries = int(self.config.push.retry_max_attempts)
        interval = int(self.config.push.retry_interval_secs)
        token = str(state.get("dyn_id") or state.get("live_start") or now_int)
        task_id = f"{stream_id}/{int(uid)}/{category}/{token}/{uuid.uuid4().hex[:8]}"
        exhausted = max_retries <= 0
        record = {
            "id": task_id,
            "stream_id": stream_id,
            "uid": int(uid),
            "category": category,
            "offline": bool(offline),
            "status": "deferred" if defer_until is not None else ("failed" if exhausted else "retrying"),
            "retry_count": 0,
            "max_retries": max_retries,
            "time": now_int,
            "last_attempt_at": 0 if defer_until is not None else now_int,
            "next_retry_at": defer_until if defer_until is not None else (0 if exhausted else now + interval),
            "last_error": error_text,
            "notified_admin": False,
            "up_name": str(payload.name or ""),
            "title": str(payload.title or ""),
            "url": str(payload.url or ""),
            "payload": self._compact_payload(payload, category),
            "skip_mentions": bool(state.pop("skip_mentions", False)),
            **state,
        }
        async with self.store._write_lock:
            pending = copy.deepcopy(self.store.data.get("pending_deliveries", {}))
            if not isinstance(pending, dict):
                pending = {}
            pending[task_id] = record
            self.store.data["pending_deliveries"] = self._prune_failed(pending)
            await self.store.save()
        return record

    async def remove_pending_for(self, stream_id: str, uid: int | None = None):
        async with self.store._write_lock:
            raw = self.store.data.get("pending_deliveries", {})
            if not isinstance(raw, dict):
                return
            pending = copy.deepcopy(raw)
            changed = False
            for key, record in list(pending.items()):
                rec_stream = record.get("stream_id") if isinstance(record, dict) else ""
                rec_uid = record.get("uid") if isinstance(record, dict) else None
                match_stream = rec_stream == stream_id or key.startswith(stream_id + "/")
                if not match_stream:
                    continue
                if uid is None or rec_uid == int(uid) or key == self.key(stream_id, int(uid)):
                    pending.pop(key, None)
                    changed = True
            if changed:
                self.store.data["pending_deliveries"] = pending
                await self.store.save()

    async def resolve_pending(self, stream_id: str, uid: int, action: str, task_id: str | None = None):
        if action not in {"ack", "retry"}:
            raise ValueError("处理方式只能是 ack（忽略/清除）或 retry（立即重试）")
        uid_int = int(uid)
        async with self.store._write_lock:
            raw = self.store.data.get("pending_deliveries", {})
            pending = copy.deepcopy(raw) if isinstance(raw, dict) else {}
            target_key = None
            if task_id and task_id in pending:
                rec = pending[task_id]
                if isinstance(rec, dict) and rec.get("stream_id") == stream_id and int(rec.get("uid", -1)) == uid_int:
                    target_key = task_id
            if not target_key:
                legacy_key = self.key(stream_id, uid_int)
                if legacy_key in pending:
                    target_key = legacy_key
                else:
                    matches = [
                        k for k, rec in pending.items()
                        if isinstance(rec, dict) and rec.get("stream_id") == stream_id and int(rec.get("uid", -1)) == uid_int
                    ]
                    if matches:
                        matches.sort(key=lambda k: pending[k].get("time", 0))
                        target_key = matches[0]
            if not target_key:
                raise ValueError("没有找到对应的重试或失败记录")
            record = pending[target_key]
            if action == "ack":
                pending.pop(target_key, None)
                self.store.data["pending_deliveries"] = pending
                await self.store.save()
            elif "payload" not in record:
                pending.pop(target_key, None)
                self.store.data["pending_deliveries"] = pending
                await self.store.save()
                return {"action": "retry_legacy", "task_id": target_key}
            else:
                self._reset_retry(record)
                pending[target_key] = record
                self.store.data["pending_deliveries"] = pending
                await self.store.save()
                return {"action": "retry", "task_id": target_key}
        if "payload" not in record:
            await self.commit_delivery(record)
        return {"action": "ack", "task_id": target_key}

    def _reset_retry(self, record: dict):
        record.update(status="retrying", retry_count=0, max_retries=max(1, int(self.config.push.retry_max_attempts)),
                      next_retry_at=0, notified_admin=False)

    @staticmethod
    def _has_retry_payload(record: dict) -> bool:
        return isinstance(record.get("payload"), dict) and bool(record["payload"])

    async def resolve_pending_bulk(self, action: str) -> int:
        if action not in {"retry_all", "clear_failed"}:
            raise ValueError("不支持此批量处理方式")
        count = 0
        async with self.store._write_lock:
            pending = self.pending()
            for key, record in list(pending.items()):
                if action == "clear_failed" and record["status"] == "failed":
                    del pending[key]
                elif action == "retry_all" and record["status"] in PENDING_STATUSES[:-1] and self._has_retry_payload(record):
                    self._reset_retry(record)
                else:
                    continue
                count += 1
            if count:
                self.store.data["pending_deliveries"] = pending
                await self.store.save()
        return count

    async def commit_delivery(self, delivery: dict):
        stream_id, uid = delivery["stream_id"], int(delivery["uid"])
        if delivery["category"] == "dynamic":
            if delivery.get("dyn_id"):
                await self.store.update_last_dynamic_id(stream_id, uid, str(delivery["dyn_id"]))
        else:
            await self.store.update_live_status(
                stream_id, uid, bool(delivery["is_live"]), live_start_ts=int(delivery.get("live_start", 0)),
            )

    async def initialize(self, stream_id: str, uid: int):
        """A failed initial request must not turn old history into new notifications later."""
        sub = self.store.get_subscription(stream_id, uid)
        if not sub:
            return False
        dyn = await self.client.get_latest_dynamics(uid)
        if not dyn or "items" not in dyn:
            return False
        for item in reversed(dyn.get("items") or []):
            if item.get("id_str"):
                await self.store.update_last_dynamic_id(stream_id, uid, str(item["id_str"]))
        baselines = dict(self.store.data.get("baselines", {}))
        baselines[self.key(stream_id, uid)] = True
        await self.save_runtime("baselines", baselines)
        return True

    async def start(self):
        due = self.due
        gap_until = 0.0
        last = self.store.get_last_success_sub_notify_ts()
        if self.config.push.reconnect_silent and last and time.time() - last > 21600:
            uid_count = len({sub.uid for subs in self.store.get_all_subscriptions().values() for sub in subs})
            self.silent_until = time.monotonic() + self.config.push.interval_secs + self.config.push.task_gap_secs * uid_count + 60
        while True:
            try:
                targets = {}
                for stream_id, records in self.store.get_all_subscriptions().items():
                    for sub in list(records):
                        targets.setdefault(sub.uid, []).append(stream_id)
                due = {uid: due.get(uid, 0) for uid in targets}
                self.due = due
                now = time.monotonic()
                ready = [uid for uid in targets if due[uid] <= now]
                if not ready or now < gap_until:
                    await asyncio.sleep(1)
                    continue
                batch_uids = sorted(ready, key=lambda item: (due[item], item))[:50]
                # UID-level requests are shared across all subscribed chats.
                if self.client.credential is None:
                    await asyncio.sleep(5)
                    continue
                live_uids = [item for item in batch_uids if any("live" not in (self.store.get_subscription(s, item).filter_types if self.store.get_subscription(s, item) else ["live"]) for s in targets[item])]
                live_map = {}
                live_failed = False
                if live_uids:
                    try:
                        result = await self.client.get_live_info_by_uids(live_uids)
                        live_map = result if isinstance(result, dict) else {}
                        if len(live_uids) == 1 and "live_status" in live_map:
                            live_map = {str(live_uids[0]): live_map}
                        live_failed = not isinstance(result, dict)
                    except Exception as exc:
                        live_failed = True
                        logger.warning("直播批量查询失败: %s", type(exc).__name__)
                    await self._record_poll_result(not live_failed)
                for uid in batch_uids:
                    dyn = await self.client.get_latest_dynamics(uid)
                    await self._record_poll_result(dyn is not None)
                    live = live_map.get(str(uid), live_map.get(uid))
                    render_cache: RenderCache = {}
                    try:
                        for stream_id in targets[uid]:
                            try:
                                async with self.lock:
                                    await self.check(stream_id, uid, dyn, live, render_cache=render_cache)
                            except asyncio.CancelledError:
                                raise
                            except Exception:
                                logger.exception("处理订阅失败 stream=%s uid=%s", stream_id, uid)
                    finally:
                        for path in render_cache.values():
                            if path:
                                Path(path).unlink(missing_ok=True)
                    finished = time.monotonic()
                    due[uid] = finished + self.poll_delay(uid, dyn is not None and not live_failed)
                    gap_until = finished + self.config.push.task_gap_secs
                    if uid != batch_uids[-1]:
                        await asyncio.sleep(self.config.push.task_gap_secs)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("B站轮询异常")
                await asyncio.sleep(5)

    def poll_delay(self, uid: int, success: bool) -> float:
        if success:
            self._poll_backoff.pop(uid, None)
            return float(self.config.push.interval_secs)
        delay = min(3600.0, max(float(self.config.push.interval_secs), self._poll_backoff.get(uid, 0.0) * 2))
        self._poll_backoff[uid] = delay
        return min(3600.0, delay + random.uniform(0, delay * 0.2))

    async def _record_poll_result(self, success: bool):
        if success:
            self._risk_polls = 0
        elif self.client.last_error_signal:
            self._risk_polls += 1
            await self.notify_risk()

    async def notify_risk(self):
        if self._risk_polls < 3 or time.monotonic() - self._risk_notified_at < 21600:
            return
        if not self.config.bili.notify_admin_on_auth_or_risk:
            return
        await self.plugin.notify_admins("【B站风控提醒】接口连续触发登录或风控限制，插件将退避重试。请检查登录状态、请求频率与网络。")
        self._risk_notified_at = time.monotonic()

    async def retry_loop(self):
        """Background loop that retries failed deliveries without blocking normal polling."""
        while True:
            try:
                await self.process_due_retries()
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("B站推送重试任务异常")
                await asyncio.sleep(5)

    async def process_due_retries(self, now: float | None = None, task_id: str | None = None) -> int:
        async with self._retry_lock:
            current_ts = time.time() if now is None else float(now)
            defer_until = self._delay_until(current_ts)
            pending = self.pending()
            due_items = sorted(pending.items(), key=lambda item: (float(item[1]["next_retry_at"] or 0), item[1]["time"] if "time" in item[1] else 0))
            processed = 0
            for key, snapshot in due_items:
                if task_id is not None and key != task_id:
                    continue
                record = self.store.data.get("pending_deliveries", {}).get(key)
                if not isinstance(record, dict) or not self._has_retry_payload(record):
                    continue
                if any(record.get(field) != snapshot.get(field) for field in ("status", "next_retry_at", "retry_count") if field in record):
                    continue
                status = snapshot["status"]
                next_at = float(snapshot["next_retry_at"] or 0)
                if status == "deferred":
                    if defer_until is not None:
                        if next_at != defer_until:
                            async with self.store._write_lock:
                                if self.store.data["pending_deliveries"].get(key) is record and record.get("status") == "deferred":
                                    record["next_retry_at"] = defer_until
                                    await self.store.save()
                        continue
                elif status != "retrying" or next_at > current_ts or (defer_until is not None and next_at != 0):
                    continue
                await self._retry_single(key, snapshot, current_ts)
                processed += 1
            return processed

    def _delay_until(self, now: float) -> float | None:
        if self.config.push.quiet_hours_mode == "delay":
            end = self.quiet_hours_end(datetime.fromtimestamp(now))
            if end is not None:
                return end.timestamp()
        return None

    async def _retry_single(self, key: str, record: dict, now: float):
        if key in self._in_flight_retries:
            return
        self._in_flight_retries.add(key)
        try:
            stream_id = str(record["stream_id"])
            uid = int(record["uid"])
            category = str(record.get("category") or "dynamic")
            offline = bool(record.get("offline", False))
            sub = self.store.get_subscription(stream_id, uid)
            if not sub:
                # Subscription was removed; discard obsolete retry item.
                async with self.store._write_lock:
                    raw = copy.deepcopy(self.store.data.get("pending_deliveries", {}))
                    if isinstance(raw, dict) and raw.pop(key, None) is not None:
                        self.store.data["pending_deliveries"] = raw
                        await self.store.save()
                return
            payload = self._restore_payload(record["payload"], category)
            try:
                await self.send_payload(stream_id, payload, sub, category, offline, skip_mentions=bool(record.get("skip_mentions")))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error_text = self._format_error(exc)
                max_retries = int(record.get("max_retries") if record.get("max_retries") is not None else self.config.push.retry_max_attempts)
                # Respect updated config when still retrying automatically.
                configured_max = int(self.config.push.retry_max_attempts)
                if configured_max > 0:
                    max_retries = configured_max
                interval = int(self.config.push.retry_interval_secs)
                should_notify = False
                updated_record = None
                async with self.store._write_lock:
                    raw = copy.deepcopy(self.store.data.get("pending_deliveries", {}))
                    if not isinstance(raw, dict) or key not in raw:
                        return
                    current = raw[key]
                    was_deferred = current.get("status") == "deferred"
                    retry_count = 0 if was_deferred else int(current.get("retry_count", 0)) + 1
                    current["retry_count"] = retry_count
                    current["max_retries"] = max_retries
                    current["last_attempt_at"] = int(now)
                    current["last_error"] = error_text
                    current["skip_mentions"] = bool(current.get("skip_mentions") or getattr(exc, "skip_mentions", False))
                    if (was_deferred and max_retries <= 0) or (not was_deferred and retry_count >= max_retries):
                        current["status"] = "failed"
                        current["next_retry_at"] = 0
                        should_notify = self.config.push.notify_admin_on_retry_fail and not current.get("notified_admin")
                    else:
                        current["status"] = "retrying"
                        current["next_retry_at"] = now + interval
                    raw[key] = current
                    self.store.data["pending_deliveries"] = self._prune_failed(raw)
                    await self.store.save()
                    updated_record = copy.deepcopy(current)
                if updated_record["status"] == "failed":
                    logger.warning(
                        "订阅推送重试达到上限(%s/%s)仍失败 stream=%s uid=%s error=%s",
                        updated_record["retry_count"], max_retries, stream_id, uid, error_text,
                    )
                    if should_notify:
                        await self._notify_admins_and_mark(key, updated_record)
                else:
                    logger.warning(
                        "订阅推送失败（已重试 %s/%s 次），将在 %s 秒后再次重试 stream=%s uid=%s error=%s",
                        updated_record["retry_count"], max_retries, interval, stream_id, uid, error_text,
                    )
                return

            # Retry succeeded!
            async with self.store._write_lock:
                raw = copy.deepcopy(self.store.data.get("pending_deliveries", {}))
                if isinstance(raw, dict) and raw.pop(key, None) is not None:
                    self.store.data["pending_deliveries"] = raw
                    await self.store.save()
            await self.store.set_last_success_sub_notify_ts(int(now))
            logger.info("订阅推送重试成功 stream=%s uid=%s category=%s", stream_id, uid, category)
            if category == "dynamic" and self.config.ai.enable_summary:
                try:
                    await self.summary(stream_id, payload, str(record.get("dyn_id") or ""))
                except Exception:
                    logger.exception("AI摘要失败，动态本体已重试推送成功")
        finally:
            self._in_flight_retries.discard(key)

    async def _notify_admins_and_mark(self, key: str, record: dict):
        await self.notify_admins_retry_failed(record)
        async with self.store._write_lock:
            raw = copy.deepcopy(self.store.data.get("pending_deliveries", {}))
            if isinstance(raw, dict) and key in raw:
                raw[key]["notified_admin"] = True
                self.store.data["pending_deliveries"] = raw
                await self.store.save()

    async def notify_admins_retry_failed(self, record: dict):
        if not self.config.push.notify_admin_on_retry_fail:
            return
        admins = [str(value).strip() for value in self.config.access.admin_users if str(value).strip()]
        if not admins:
            logger.warning("订阅推送重试达到上限仍失败，但未配置插件管理员 QQ 号，无法发送私聊通知")
            return
        stream_id = str(record.get("stream_id") or "")
        uid = record.get("uid", "")
        category = str(record.get("category") or "dynamic")
        offline = bool(record.get("offline", False))
        kind_label = "动态" if category == "dynamic" else ("下播提醒" if offline else "开播提醒")
        session_name = stream_id
        account_id = ""
        scope = ""
        try:
            for stream in await self.transport.streams():
                if str(stream.get("stream_id") or stream.get("session_id")) == stream_id:
                    name = stream.get("group_name") or stream.get("user_cardname") or stream.get("user_nickname")
                    if name:
                        session_name = f"{name}（{stream_id}）"
                    account_id = str(stream.get("account_id") or "")
                    scope = str(stream.get("scope") or "")
                    break
        except Exception:
            pass
        up_name = str(record.get("up_name") or "")
        up_label = f"{up_name}（UID {uid}）" if up_name and up_name != "MaiBot" else f"UID {uid}"
        retries = int(record.get("retry_count", 0))
        lines = [
            "【Bilibili 推送失败提醒】",
            f"目标聊天：{session_name}",
            f"订阅 UP 主：{up_label}",
            f"推送类型：{kind_label}" + (f"（动态 ID：{record['dyn_id']}）" if record.get("dyn_id") else ""),
        ]
        if record.get("title"):
            lines.append(f"标题：{record['title']}")
        if record.get("url"):
            lines.append(f"链接：{record['url']}")
        if retries > 0:
            lines.append(f"失败情况：首次发送失败后已自动重试 {retries} 次，均未成功")
        else:
            lines.append("失败情况：首次发送失败（当前未开启自动重试）")
        if record.get("last_error"):
            lines.append(f"最近错误：{record['last_error']}")
        lines.append("后续新推送不会被阻塞，可在 WebUI「Bilibili 订阅管理」或使用 /bili_pending 手动再次重试或清除记录。")
        content = "\n".join(lines)
        for admin_id in admins:
            try:
                await self.transport.send_private_text(admin_id, content, account_id=account_id, scope=scope)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("向管理员 %s 发送推送失败提醒未成功: %s", admin_id, type(exc).__name__)

    async def check(self, stream_id: str, uid: int, dyn, live, *, render_cache: RenderCache | None = None):
        sub = self.store.get_subscription(stream_id, uid)
        if not sub:
            return
        name = str((live or {}).get("uname") or "")
        for item in (dyn or {}).get("items") or []:
            name = str(((item.get("modules") or {}).get("module_author") or {}).get("name") or name)
            if name:
                break
        await self.store.update_up_name(stream_id, uid, name)
        if not self.store.data.get("baselines", {}).get(self.key(stream_id, uid)):
            if not dyn or "items" not in dyn:
                return
            for item in reversed(dyn.get("items") or []):
                if item.get("id_str"):
                    await self.store.update_last_dynamic_id(stream_id, uid, str(item["id_str"]))
            baselines = dict(self.store.data.get("baselines", {}))
            baselines[self.key(stream_id, uid)] = True
            await self.save_runtime("baselines", baselines)
            return
        silent = time.monotonic() < self.silent_until
        if dyn:
            parsed = self.parser._parse_and_filter_dynamics(dyn, sub)
            sent = 0
            # Oldest first; a failed delivery is queued for background retry and does not block newer items.
            for result in reversed(parsed):
                if not result.dyn_id:
                    continue
                if not result.has_payload() or silent:
                    await self.store.update_last_dynamic_id(stream_id, uid, result.dyn_id)
                    continue
                if sent >= self.config.push.dynamic_limit:
                    break
                await self.deliver(stream_id, sub, result.payload, "dynamic", render_cache=render_cache, dyn_id=result.dyn_id)
                sent += 1
        if live and "live" not in sub.filter_types:
            now_live, started, ended = self.parser._evaluate_live_transition(sub, live)
            live_start = self.parser._parse_live_start_timestamp(live) or sub.last_live_start_ts
            if now_live and not started and live_start != sub.last_live_start_ts:
                await self.store.update_live_status(stream_id, uid, True, live_start_ts=live_start)
            if not (started or ended):
                return
            if silent or (ended and "live_end" in sub.filter_types):
                await self.store.update_live_status(stream_id, uid, now_live, live_start_ts=live_start if now_live else 0)
                return
            name = html.escape(str(live.get("uname") or uid))
            url = f"https://live.bilibili.com/{int(live.get('room_id') or 0)}"
            text = f"📣 你订阅的 UP「{name}」{'开播了' if started else '下播了'}！"
            if ended and live_start:
                duration = self.parser._format_live_duration_text(max(0, int(time.time()) - live_start))
                text += f"<br>本场直播时长：{duration}"
            payload = RenderPayload(name="MaiBot", avatar=image_to_base64(self.plugin.logo.get_active_path()), banner=image_to_base64(BANNER_PATH),
                                    title=str(live.get("title") or ""), url=url, qrcode=create_qrcode(url), text=text,
                                    image_urls=[str(live.get("cover_from_user") or "")], uid=str(uid))
            await self.deliver(stream_id, sub, payload, "live", is_live=now_live, live_start=live_start if now_live else 0,
                               offline=ended, render_cache=render_cache, render_id=live_start if ended else 0)

    def plain_text(self, payload, nested=False):
        body = payload.summary or render_text_to_plain(payload.text)
        values = {"name": payload.name, "uid": payload.uid, "action": ACTIONS.get(payload.type, "发布了新动态"),
                  "title": payload.title, "text": body, "url": payload.url}
        template = self.config.push.plain_push_forward_template if nested else self.config.push.plain_push_template
        if template:
            try:
                return "\n".join(line for line in template.format_map(values).splitlines() if line.strip())
            except (KeyError, ValueError):
                logger.warning("文字模板格式错误，使用内置格式")
        return "\n".join(str(v) for v in [f"{payload.name} {values['action']}", payload.title, body, payload.url] if v)

    async def plain_segments(self, payload):
        segments = [text_segment(self.plain_text(payload))]
        segments += [{"type": "imageurl", "data": url} for url in payload.image_urls if url]
        if getattr(payload, "forward", None):
            forward = payload.forward
            segments.append(text_segment("转发原文：\n" + self.plain_text(forward, nested=True)))
            segments += [{"type": "imageurl", "data": url} for url in forward.image_urls if url]
        return segments

    async def mentions(self, stream_id: str, sub, category: str, offline=False):
        if offline:
            return []
        stream = await self.transport.session(stream_id)
        if not stream.get("group_id"):
            return []
        mute_all = self.config.push.quiet_hours_mode == "mute_at_all" and self.quiet_hours_end() is not None
        if not mute_all and (sub.at_all or (category == "live" and sub.live_atall)) and await self.transport.can_at_all(stream_id):
            return [at_segment("all"), text_segment(" ")]
        return [segment for user in sub.at_sub_users for segment in (at_segment(user), text_segment(" "))]

    async def send_payload(self, stream_id: str, payload: RenderPayload, sub=None, category="dynamic", offline=False,
                           skip_mentions=False, *, render_cache: RenderCache | None = None, render_id: str | int = ""):
        path = None
        try:
            if self.config.push.render_as_image:
                renderer = self.plugin.renderer
                if render_cache is None:
                    path = await renderer.render_dynamic(payload)
                else:
                    key = (renderer.style, category, render_id, offline)
                    if key not in render_cache:
                        render_cache[key] = await renderer.render_dynamic(payload)
                    path = render_cache[key]
            mentions = await self.mentions(stream_id, sub, category, offline) if sub and not skip_mentions else []
            if path and not await asyncio.to_thread(is_height_valid, path):
                if mentions:
                    await self.transport.send(stream_id, mentions)
                try:
                    await self.transport.send_file(stream_id, path, f"bilibili-{int(time.time())}.png")
                except Exception as exc:
                    exc.skip_mentions = bool(mentions)
                    raise
                return
            if path:
                encoded = await asyncio.to_thread(lambda: base64.b64encode(Path(path).read_bytes()).decode("ascii"))
                segments = [{"type": "image", "content": encoded}]
                if payload.url:
                    segments.append(text_segment(payload.url))
            else:
                segments = await self.plain_segments(payload)
            await self.transport.send(stream_id, segments, forward=self.config.push.forward, mentions=mentions, sync_history=True)
        finally:
            if path and render_cache is None:
                Path(path).unlink(missing_ok=True)

    async def deliver(self, stream_id: str, sub, payload, category: str, offline=False, *,
                      render_cache: RenderCache | None = None, render_id: str | int = "", **state):
        delivery_state = {"stream_id": stream_id, "uid": sub.uid, "category": category, **state}
        defer_until = self._delay_until(time.time())
        if defer_until is not None:
            await self._enqueue_retry(stream_id, sub.uid, payload, category, offline, "", defer_until=defer_until, **state)
            await self.commit_delivery(delivery_state)
            return False
        try:
            await self.send_payload(stream_id, payload, sub, category, offline,
                                    render_cache=render_cache, render_id=render_id or state.get("dyn_id", ""))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error_text = self._format_error(exc)
            # Advance cursor/live state immediately so subsequent updates are never blocked.
            await self.commit_delivery(delivery_state)
            record = await self._enqueue_retry(stream_id, sub.uid, payload, category, offline, error_text, skip_mentions=bool(getattr(exc, "skip_mentions", False)), **state)
            if record["status"] == "failed":
                logger.warning("订阅推送失败且未开启自动重试 stream=%s uid=%s error=%s", stream_id, sub.uid, error_text)
                if self.config.push.notify_admin_on_retry_fail:
                    await self._notify_admins_and_mark(record["id"], record)
            else:
                logger.warning(
                    "订阅推送失败，已加入后台重试队列（%s 秒后第 1/%s 次重试，不阻塞后续推送）stream=%s uid=%s error=%s",
                    self.config.push.retry_interval_secs, self.config.push.retry_max_attempts, stream_id, sub.uid, error_text,
                )
            return False
        await self.commit_delivery(delivery_state)
        await self.store.set_last_success_sub_notify_ts(int(time.time()))
        if category == "dynamic" and self.config.ai.enable_summary:
            try:
                await self.summary(stream_id, payload, str(state.get("dyn_id") or ""))
            except Exception:
                logger.exception("AI摘要失败，动态本体已成功推送")
        return True

    async def summary(self, stream_id: str, payload, dyn_id: str):
        cache_key = (dyn_id, self.config.ai.model, self.config.ai.summary_prompt, self.config.ai.include_images)
        text = self.summary_cache.get(cache_key)
        if not text:
            content = self.plain_text(payload)
            if payload.forward:
                content += "\n转发原文：\n" + self.plain_text(payload.forward, nested=True)
            prompt = (self.config.ai.summary_prompt or "请简洁总结以下 B站动态，先用一句话概括，再列2至4条要点。不要编造未提供的信息。\n{content}").replace("{content}", content)
            if self.config.ai.include_images:
                parts = [{"type": "text", "text": prompt}]
                urls = [url.replace("http://", "https://", 1) for url in payload.image_urls[:8]]
                parts += [{"type": "image_url", "image_url": {"url": url}} for url in urls if url.startswith("https://")]
                prompt = [{"role": "user", "content": parts}]
            result = await self.plugin.ctx.llm.generate(prompt, model=self.config.ai.model, max_tokens=1000)
            if not result.get("success"):
                raise RuntimeError("摘要模型调用失败")
            text = str(result.get("response") or "").strip()
            if not text:
                return
            self.summary_cache[cache_key] = text
            while len(self.summary_cache) > 64:
                self.summary_cache.pop(next(iter(self.summary_cache)))
        await self.transport.send(stream_id, [text_segment("动态摘要：\n" + text)], sync_history=True)
