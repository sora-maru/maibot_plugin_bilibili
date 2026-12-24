import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from maibot_sdk.context import PluginContext, PluginPaths

from maibot_plugin_bilibili.core.data_manager import DataManager
from maibot_plugin_bilibili.core.models import SubscriptionRecord
from maibot_plugin_bilibili.plugin import create_plugin
from maibot_plugin_bilibili.services.transport import DeliveryUncertain


def dynamic(dyn_id="101", text="新作品", kind="DYNAMIC_TYPE_WORD"):
    return {"id_str": dyn_id, "type": kind, "modules": {
        "module_author": {"name": "测试UP", "face": "", "pub_time": "刚刚"},
        "module_dynamic": {"major": {"opus": {"summary": {"text": text, "rich_text_nodes": []}, "pics": [], "jump_url": f"//www.bilibili.com/opus/{dyn_id}"}}},
    }}


class Host:
    """Exercise real SDK serialization/normalization against host-shaped RPC results."""
    def __init__(self):
        self.calls = []
        self.sent = []
        self.confirmed = True
        self.streams = [
            {"stream_id": "group-stream", "platform": "qq", "group_id": "100", "group_name": "测试群", "account_id": "999", "user_id": "", "scope": ""},
            {"stream_id": "private-stream", "platform": "qq", "group_id": "", "user_id": "1", "user_nickname": "管理员", "account_id": "999", "scope": ""},
        ]

    async def rpc(self, method, plugin_id="", payload=None, **kwargs):
        self.calls.append((method, payload))
        if method != "cap.call":
            raise AssertionError(method)
        cap, args = payload["capability"], payload["args"]
        if cap == "chat.get_all_streams":
            return {"success": True, "streams": self.streams}
        if cap == "chat.open_session":
            if args.get("chat_type") == "private" and args.get("user_id"):
                opened = {"stream_id": f"opened-private-{args['user_id']}", "platform": "qq", "group_id": "", "user_id": str(args["user_id"]), "account_id": "999", "scope": ""}
                return {"success": True, **opened, "stream": opened}
            return {"success": True, **self.streams[0], "stream": self.streams[0]}
        if cap.startswith("send."):
            self.sent.append((cap, copy.deepcopy(args)))
            return {"success": self.confirmed, "sent": self.confirmed, "message_id": "123" if self.confirmed else None}
        if cap == "api.call":
            name = args["api_name"]
            if name.endswith("get_group_member_info"):
                return {"success": True, "result": {"role": "admin" if args["args"]["user_id"] in {1, 999} else "member"}}
            if name.endswith("get_group_at_all_remain"):
                return {"success": True, "result": {"can_at_all": True, "remain_at_all_count_for_self": 2, "remain_at_all_count_for_group": 2}}
            if name.endswith("action.call"):
                return {"success": True, "result": {"retcode": 0, "status": "ok"}}
            raise AssertionError(name)
        if cap == "render.html2png":
            return {"success": False, "error": "renderer intentionally unavailable in tests"}
        if cap == "llm.generate":
            return {"success": True, "response": "测试摘要"}
        raise AssertionError(cap)


@pytest.fixture
async def plugin(tmp_path):
    host = Host()
    p = create_plugin()
    p.set_plugin_config({"plugin": {"config_version": "1.0.0"}, "access": {"admin_users": ["1"]}, "push": {"render_as_image": False}})
    p._set_context(PluginContext("github.sora-maru.bilibili", rpc_call=host.rpc, paths=PluginPaths(tmp_path / "data", tmp_path / "runtime")))
    await p.on_load()
    # Keep the lifecycle initialization real, but drive polling deterministically.
    for task in list(p.tasks):
        task.cancel()
    await asyncio.gather(*list(p.tasks), return_exceptions=True)
    p.client.get_latest_dynamics = AsyncMock(return_value={"items": [dynamic("100")]})
    p.client.get_live_info_by_uids = AsyncMock(return_value=None)
    yield p, host
    await p.on_unload()


async def subscribe(p, stream="group-stream", options=""):
    await p.subscribe(stream, 42, options, "1")
    return p.store.get_subscription(stream, 42)


def message(text, *, card=False, own=False, session="group-stream"):
    return {"platform": "qq", "account_id": "999", "session_id": session,
            "message_info": {"user_info": {"user_id": "999" if own else "2"}, "group_info": {"group_id": "100"}, "additional_config": {}},
            "processed_plain_text": ("[小程序] 哔哩哔哩 链接: " if card else "") + text, "raw_message": []}


def test_registration_and_schema():
    p = create_plugin()
    p.set_plugin_config({})
    components = p.get_components()
    names = {item["name"] for item in components}
    assert {"bili_search_hot_videos", "bili_get_user_dynamics", "bgm_search_subjects_advanced", "bgm_recommend_hot_subjects", "get_bgm_daily_schedule", "bilibili_link_parser", "bilibili_commands"} <= names
    assert len(names) == len(components)
    assert p.config.access.admin_users == []
    assert p.build_config_schema()
    assert "astrbot" not in __import__("sys").modules


async def test_risk_counter_survives_non_risk_error(plugin):
    p, _ = plugin
    p.client.record_request_error(RuntimeError("HTTP 412"))
    assert p.client.risk_count == 1
    assert not p.client.record_request_error(TimeoutError("network timeout"))
    assert p.client.risk_count == 1 and not p.client.last_error_signal


async def test_b23_shortlink_uses_proxy(plugin, monkeypatch):
    p, _ = plugin
    p.client.proxy = "http://proxy.invalid:8080"
    captured = {}

    class Response:
        status = 302
        headers = {"Location": "https://www.bilibili.com/video/BV1xx411c7mD?from=b23"}
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False

    class Session:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        def get(self, **kwargs):
            captured.update(kwargs)
            return Response()

    monkeypatch.setattr("maibot_plugin_bilibili.bili_client.aiohttp.ClientSession", lambda: Session())
    p.client.risk_count = 2
    assert await p.client.b23_to_bv("https://b23.tv/test") == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert captured["proxy"] == p.client.proxy and p.client.risk_count == 2


async def test_b23_shortlink_uses_proxy_without_touching_risk(plugin, monkeypatch):
    p, _ = plugin
    p.client.proxy = "http://proxy.invalid:8080"
    captured = {}

    class Response:
        status = 302
        headers = {"Location": "https://www.bilibili.com/video/BV1xx411c7mD?from=b23"}
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False

    class Session:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        def get(self, **kwargs):
            captured.update(kwargs)
            return Response()

    monkeypatch.setattr("maibot_plugin_bilibili.bili_client.aiohttp.ClientSession", lambda: Session())
    p.client.risk_count = 2
    assert await p.client.b23_to_bv("https://b23.tv/test") == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert captured["proxy"] == p.client.proxy and p.client.risk_count == 2


async def test_data_manager_mutations_hold_write_lock(tmp_path):
    manager = DataManager(tmp_path)
    await manager.add_subscription("group-stream", SubscriptionRecord(uid=42))
    observed = []
    original_save = manager.save

    async def save():
        observed.append(manager._write_lock.locked())
        await original_save()

    manager.save = save
    await manager.set_last_success_sub_notify_ts(123)
    await manager.update_last_dynamic_id("group-stream", 42, "99")
    await manager.update_live_status("group-stream", 42, True)
    assert observed[-3:] == [True, True, True]
    assert not list(Path(manager.path).parent.glob(".astrbot-plugin-*"))


async def test_subscription_baseline_does_not_push_history(plugin):
    p, host = plugin
    await subscribe(p)
    await p.engine.check("group-stream", 42, {"items": [dynamic("100")]}, None)
    assert not host.sent
    assert p.store.get_subscription("group-stream", 42).last == "100"


async def test_new_dynamic_sent_once_persisted_after_restart(plugin):
    p, host = plugin
    await subscribe(p)
    dyn = {"items": [dynamic("102"), dynamic("101"), dynamic("100")]}
    await p.engine.check("group-stream", 42, dyn, None)
    await p.engine.check("group-stream", 42, dyn, None)
    assert len(host.sent) == 2
    assert "101" in host.sent[0][1]["segments"][0]["content"]
    reloaded = DataManager(Path(p.store.path).parent)
    assert reloaded.get_subscription("group-stream", 42).last == "102"
    assert not p.engine.pending()


async def test_failed_send_queues_retry_without_blocking_next_updates(plugin):
    p, host = plugin
    await subscribe(p)
    outcomes = iter([False, True, True])

    async def scripted_rpc(method, plugin_id="", payload=None, **kwargs):
        if method == "cap.call" and payload["capability"].startswith("send."):
            host.confirmed = next(outcomes)
        return await orig_rpc(method, plugin_id=plugin_id, payload=payload, **kwargs)

    orig_rpc = host.rpc
    p._ctx._rpc_call = scripted_rpc
    dyn = {"items": [dynamic("102", "第二条"), dynamic("101", "第一条"), dynamic("100")]}
    await p.engine.check("group-stream", 42, dyn, None)
    # 101 failed once and entered retry queue, 102 still sent immediately without being blocked.
    assert len(host.sent) == 2
    assert "101" in host.sent[0][1]["segments"][0]["content"]
    assert "102" in host.sent[1][1]["segments"][0]["content"]
    assert p.store.get_subscription("group-stream", 42).last == "102"
    pending = p.engine.pending()
    assert len(pending) == 1
    task = next(iter(pending.values()))
    assert task["dyn_id"] == "101" and task["status"] == "retrying" and task["retry_count"] == 0
    assert task["payload"]["banner"] == "" and task["payload"]["qrcode"] == ""
    assert DataManager(Path(p.store.path).parent).data["pending_deliveries"]
    # Subsequent poll with 103 is also never blocked by 101 waiting in retry queue.
    await p.engine.check("group-stream", 42, {"items": [dynamic("103", "第三条"), dynamic("102"), dynamic("101"), dynamic("100")]}, None)
    assert len(host.sent) == 3
    assert "103" in host.sent[2][1]["segments"][0]["content"]
    assert p.store.get_subscription("group-stream", 42).last == "103"


async def test_auto_retry_respects_interval_and_succeeds(plugin):
    p, host = plugin
    await subscribe(p)
    host.confirmed = False
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    task = next(iter(p.engine.pending().values()))
    next_at = task["next_retry_at"]
    # Not due yet (before 60s default interval).
    assert await p.engine.process_due_retries(now=next_at - 1) == 0
    assert len(host.sent) == 1
    # Due at interval: retry succeeds and clears queue.
    host.confirmed = True
    assert await p.engine.process_due_retries(now=next_at) == 1
    assert len(host.sent) == 2
    assert "101" in host.sent[1][1]["segments"][0]["content"]
    assert not p.engine.pending()


async def test_retry_exhausted_notifies_admin_privately_and_configurable(plugin):
    p, host = plugin
    await subscribe(p)
    p.config.push.retry_interval_secs = 60
    p.config.push.retry_max_attempts = 3
    p.config.push.notify_admin_on_retry_fail = True
    # Fail all group sends, succeed private admin notification.
    orig_rpc = host.rpc

    async def rpc(method, plugin_id="", payload=None, **kwargs):
        if method == "cap.call" and payload["capability"].startswith("send."):
            host.confirmed = payload["args"].get("stream_id") == "private-stream"
        return await orig_rpc(method, plugin_id=plugin_id, payload=payload, **kwargs)

    p._ctx._rpc_call = rpc
    await p.engine.check("group-stream", 42, {"items": [dynamic("101", "测试失败动态"), dynamic("100")]}, None)
    assert len(host.sent) == 1
    for attempt in range(1, 4):
        task = next(iter(p.engine.pending().values()))
        assert task["status"] == "retrying"
        assert task["retry_count"] == attempt - 1
        assert await p.engine.process_due_retries(now=task["next_retry_at"]) == 1
    # 1 initial + 3 retries + 1 private admin alert = 5 sends.
    group_sends = [item for item in host.sent if item[1].get("stream_id") == "group-stream"]
    admin_sends = [item for item in host.sent if item[1].get("stream_id") == "private-stream"]
    assert len(group_sends) == 4
    assert len(admin_sends) == 1
    alert_text = admin_sends[0][1]["text"]
    assert "推送失败提醒" in alert_text and "42" in alert_text and "101" in alert_text and "3 次" in alert_text
    task = next(iter(p.engine.pending().values()))
    assert task["status"] == "failed" and task["retry_count"] == 3 and task["notified_admin"] is True
    # No further automatic retries once exhausted.
    assert await p.engine.process_due_retries(now=9999999999) == 0


async def test_retry_notify_can_be_disabled_and_open_session_fallback(plugin):
    p, host = plugin
    await subscribe(p)
    p.config.push.retry_interval_secs = 15
    p.config.push.retry_max_attempts = 1
    p.config.push.notify_admin_on_retry_fail = False
    host.confirmed = False
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    task = next(iter(p.engine.pending().values()))
    await p.engine.process_due_retries(now=task["next_retry_at"])
    # Admin alert disabled -> only 2 group attempts, no private alert.
    assert len(host.sent) == 2
    assert next(iter(p.engine.pending().values()))["status"] == "failed"
    # Now enable admin alert with an admin not in streams() to verify chat.open_session fallback.
    p.config.access.admin_users = ["88888"]
    p.config.push.notify_admin_on_retry_fail = True
    p.config.push.retry_max_attempts = 0
    orig_rpc = host.rpc

    async def rpc(method, plugin_id="", payload=None, **kwargs):
        if method == "cap.call" and payload["capability"].startswith("send."):
            host.confirmed = payload["args"].get("stream_id") == "opened-private-88888"
        return await orig_rpc(method, plugin_id=plugin_id, payload=payload, **kwargs)

    p._ctx._rpc_call = rpc
    await p.engine.check("group-stream", 42, {"items": [dynamic("102"), dynamic("101"), dynamic("100")]}, None)
    opened_alerts = [item for item in host.sent if item[1].get("stream_id") == "opened-private-88888"]
    assert len(opened_alerts) == 1
    assert "102" in opened_alerts[0][1]["text"]


async def test_manual_ack_and_retry_and_legacy_record_non_blocking(plugin):
    p, host = plugin
    await subscribe(p)
    # Seed a legacy pending record without payload; it must not block new pushes.
    await p.engine.mark_pending("group-stream", 42, category="dynamic", dyn_id="99")
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    assert len(host.sent) == 1
    await p.engine.resolve_pending("group-stream", 42, "ack")
    assert not p.engine.pending()
    # Trigger a failed delivery, then manually trigger retry via page_pending.
    host.confirmed = False
    await p.engine.check("group-stream", 42, {"items": [dynamic("102"), dynamic("101"), dynamic("100")]}, None)
    state = await p.page_state()
    assert len(state["pending"]) == 1 and "payload" not in state["pending"][0]
    task_id = state["pending"][0]["id"]
    host.confirmed = True
    await p.page_pending("group-stream", "42", "retry", task_id=task_id)
    await asyncio.gather(*list(p.tasks), return_exceptions=True)
    assert not p.engine.pending()
    assert "102" in host.sent[-1][1]["segments"][0]["content"]


def test_retry_config_defaults_and_chinese_labels():
    p = create_plugin()
    p.set_plugin_config({})
    assert p.config.push.retry_interval_secs == 60
    assert p.config.push.retry_max_attempts == 3
    assert p.config.push.notify_admin_on_retry_fail is True
    schema = json.dumps(p.build_config_schema(), ensure_ascii=False)
    for label in ("失败重试间隔（秒）", "最大重试次数", "重试失败私聊通知管理员"):
        assert label in schema


async def test_failed_initial_query_establishes_later_baseline(plugin):
    p, host = plugin
    p.client.get_latest_dynamics.return_value = None
    result = await p.subscribe("group-stream", 42, "", "1")
    assert not result.initialized
    await p.engine.check("group-stream", 42, {"items": [dynamic("120")]}, None)
    assert not host.sent
    assert p.store.get_subscription("group-stream", 42).last == "120"


async def test_filters_and_filtered_cursor(plugin):
    p, host = plugin
    await subscribe(p, options="广告")
    await p.engine.check("group-stream", 42, {"items": [dynamic(text="广告内容"), dynamic("100")]}, None)
    assert not host.sent
    assert p.store.get_subscription("group-stream", 42).last == "101"


async def test_video_title_regex_is_filtered(plugin):
    p, _ = plugin
    item = dynamic(kind="DYNAMIC_TYPE_AV")
    item["modules"]["module_dynamic"]["major"] = {"archive": {"title": "广告视频", "bvid": "BV1xx411c7mD", "cover": ""}}
    sub = SubscriptionRecord(uid=42, filter_regex=["广告"])
    parsed = p.parser._parse_and_filter_dynamics({"items": [item]}, sub)
    assert not parsed[0].has_payload()


async def test_forward_type_filter(plugin):
    p, _ = plugin
    result = p.parser._parse_and_filter_dynamics({"items": [dynamic(kind="DYNAMIC_TYPE_FORWARD")]}, SubscriptionRecord(uid=42, filter_types=["forward"]))
    assert result[0].reason == "forward"


async def test_personal_at_does_not_change_group_filters_or_atall(plugin):
    p, _ = plugin
    sub = await subscribe(p, options="lottery live_atall at_all 广告")
    await p.command(stream_id="group-stream", user_id="2", group_id="100", text="/bili_sub 42 at_sub")
    assert sub.filter_types == ["lottery"] and sub.filter_regex == ["广告"]
    assert sub.live_atall and sub.at_all and "2" in sub.at_sub_users


async def test_member_cannot_create_subscription(plugin):
    p, host = plugin
    await p.command(stream_id="group-stream", user_id="2", group_id="100", text="/bili_sub 42")
    assert not p.store.get_subscription("group-stream", 42)
    assert "权限不足" in host.sent[-1][1]["text"]


async def test_login_is_admin_private_only(plugin):
    p, host = plugin
    await p.command(stream_id="group-stream", user_id="1", group_id="100", text="/bili_login")
    assert p.login_task is None
    assert "私聊" in host.sent[-1][1]["text"]
    await p.command(stream_id="private-stream", user_id="2", text="/bili_login")
    assert p.login_task is None


async def test_page_overwrite_can_disable_atall_and_replace_users(plugin):
    p, _ = plugin
    await subscribe(p, options="at_all live_atall at_sub")
    await p.page_save("group-stream", "42", options="", at_users="2 3")
    sub = p.store.get_subscription("group-stream", 42)
    assert not sub.at_all and not sub.live_atall
    assert sorted(sub.at_sub_users) == ["2", "3"]


async def test_page_delete_cleans_pending_and_baseline(plugin):
    p, _ = plugin
    await subscribe(p)
    await p.engine.mark_pending("group-stream", 42, category="dynamic", dyn_id="101")
    await p.page_delete("group-stream", "42")
    assert not p.engine.pending()
    assert "group-stream/42" not in p.store.data["baselines"]


async def test_sub_test_does_not_advance_or_at(plugin):
    p, host = plugin
    sub = await subscribe(p, options="at_all")
    sub.last = "100"
    p.client.get_latest_dynamics.return_value = {"items": [dynamic()]}
    await p.command(stream_id="group-stream", user_id="1", group_id="100", text="/bili_sub_test 42")
    assert sub.last == "100"
    assert len(host.sent) == 1
    assert all(s["type"] != "at" for s in host.sent[0][1]["segments"])


async def test_live_start_and_end_have_correct_at_behavior(plugin):
    p, host = plugin
    sub = await subscribe(p, options="live_atall")
    live = {"live_status": 1, "live_time": 1000, "room_id": 99, "uname": "测试UP", "title": "直播标题"}
    await p.engine.check("group-stream", 42, None, live)
    assert sub.is_live
    assert host.sent[0][1]["segments"][0] == {"type": "at", "data": {"target_user_id": "all"}}
    await p.engine.check("group-stream", 42, None, {**live, "live_status": 0})
    assert not sub.is_live and sub.last_live_start_ts == 0
    assert all(s["type"] != "at" for s in host.sent[-1][1]["segments"])


async def test_live_end_filter_still_updates_state(plugin):
    p, host = plugin
    sub = await subscribe(p, options="live_end")
    sub.is_live = True
    await p.engine.check("group-stream", 42, None, {"live_status": 0})
    assert not sub.is_live and not host.sent


async def test_failed_live_queues_retry_without_blocking_later_updates(plugin):
    p, host = plugin
    sub = await subscribe(p)
    host.confirmed = False
    await p.engine.check("group-stream", 42, None, {"live_status": 1, "room_id": 99, "live_time": 1000, "uname": "测试UP", "title": "开播"})
    # Live state advances immediately so subsequent dynamic/live checks are not blocked.
    assert sub.is_live and sub.last_live_start_ts == 1000
    task = next(iter(p.engine.pending().values()))
    assert task["category"] == "live" and task["status"] == "retrying"
    host.confirmed = True
    await p.engine.process_due_retries(now=task["next_retry_at"])
    assert not p.engine.pending()
    assert len(host.sent) == 2


async def test_reconnect_silent_consumes_without_sending(plugin):
    p, host = plugin
    await subscribe(p)
    p.engine.silent_until = float("inf")
    await p.engine.check("group-stream", 42, {"items": [dynamic(), dynamic("100")]}, None)
    assert not host.sent and p.store.get_subscription("group-stream", 42).last == "101"


async def test_limit_keeps_unprocessed_items_for_next_poll(plugin):
    p, host = plugin
    p.config.push.dynamic_limit = 1
    await subscribe(p)
    dyn = {"items": [dynamic("102"), dynamic("101"), dynamic("100")]}
    await p.engine.check("group-stream", 42, dyn, None)
    assert p.store.get_subscription("group-stream", 42).last == "101"
    await p.engine.check("group-stream", 42, dyn, None)
    assert p.store.get_subscription("group-stream", 42).last == "102" and len(host.sent) == 2


async def test_forward_mentions_outside_nodes(plugin):
    p, host = plugin
    p.config.push.forward = True
    await subscribe(p, options="at_sub")
    await p.engine.check("group-stream", 42, {"items": [dynamic(), dynamic("100")]}, None)
    assert [c[0] for c in host.sent] == ["send.hybrid", "send.forward"]
    assert host.sent[0][1]["segments"][0]["type"] == "at"
    assert all(s["type"] != "at" for s in host.sent[1][1]["messages"][0]["segments"])


async def test_hook_extracts_video_and_cooldown(plugin):
    p, host = plugin
    p.client.get_video_info = AsyncMock(return_value={"info": {"title": "测试视频", "owner": {"name": "UP"}, "stat": {}}, "online": {}})
    await p.receive(message("看看 BV1xx411c7mD"))
    await p.receive(message("看看 BV1xx411c7mD"))
    assert p.client.get_video_info.await_count == 1 and len(host.sent) == 1


async def test_hook_smallapp_shortlink_and_session_resolution(plugin):
    p, host = plugin
    p.client.b23_to_bv = AsyncMock(return_value="https://www.bilibili.com/video/BV1xx411c7mD")
    p.client.get_video_info = AsyncMock(return_value={"info": {"title": "视频", "stat": {}}, "online": {}})
    await p.receive(message("https://b23.tv/abc123", card=True, session=""))
    assert p.client.get_video_info.await_count == 1 and len(host.sent) == 1
    assert any(call[1].get("capability") == "chat.open_session" for call in host.calls)


async def test_hook_ignores_self_and_disabled_cards(plugin):
    p, host = plugin
    p.client.get_video_info = AsyncMock()
    await p.receive(message("BV1xx411c7mD", own=True))
    p.config.parse.enable_parse_miniapp = False
    await p.receive(message("BV1xx411c7mD", card=True))
    p.client.get_video_info.assert_not_awaited()


async def test_render_failure_uses_plain_without_losing_delivery(plugin):
    p, host = plugin
    p.config.push.render_as_image = True
    await subscribe(p)
    await p.engine.check("group-stream", 42, {"items": [dynamic(), dynamic("100")]}, None)
    assert len(host.sent) == 1 and p.store.get_subscription("group-stream", 42).last == "101"


async def test_ai_summary_after_success_only(plugin):
    p, host = plugin
    p.config.ai.enable_summary = True
    await subscribe(p)
    await p.engine.check("group-stream", 42, {"items": [dynamic(), dynamic("100")]}, None)
    assert len(host.sent) == 2
    assert "测试摘要" in host.sent[-1][1]["segments"][0]["content"]


async def test_api_does_not_disclose_credentials(plugin):
    p, _ = plugin
    await p.store.set_credential({"sessdata": "SECRET-COOKIE"})
    assert "SECRET-COOKIE" not in json.dumps(await p.page_state())


async def test_style_persistence(plugin):
    p, _ = plugin
    await p.set_style("simple")
    assert DataManager(Path(p.store.path).parent).data["renderer_template"] == "simple"
    with pytest.raises(ValueError):
        await p.set_style("../../unexpected")


async def test_failed_sdk_receipt_is_not_truthy_success(plugin):
    p, host = plugin
    host.confirmed = False
    with pytest.raises(DeliveryUncertain):
        await p.transport.send("group-stream", [{"type": "text", "content": "test"}])


async def test_lifecycle_cancels_login_and_worker(plugin):
    p, _ = plugin
    task = p.spawn(asyncio.sleep(1000))
    await p.on_unload()
    assert task.cancelled() and not p.ready and not p.tasks


def test_invalid_regex_rejected():
    with pytest.raises(Exception):
        create_plugin().parse_options("[invalid")


async def test_file_uses_upload_action_with_base64(plugin, tmp_path):
    p, host = plugin
    path = tmp_path / "image.png"
    path.write_bytes(b"sample")
    await p.transport.send_file("group-stream", str(path), "card.png")
    args = host.calls[-1][1]["args"]["args"]
    assert args["action_name"] == "upload_group_file"
    assert args["params"]["file"] == "base64://c2FtcGxl"


async def test_distinct_datastores_do_not_share_default_dict(tmp_path):
    a, b = DataManager(tmp_path / "a"), DataManager(tmp_path / "b")
    await a.add_subscription("a", SubscriptionRecord(uid=42))
    assert not b.get_all_subscriptions()


async def test_scan_login_persists_credentials_and_cleans_qr(plugin, monkeypatch, tmp_path):
    p, host = plugin
    qr = tmp_path / "login.png"
    qr.write_bytes(b"qr-image")
    credential = {"sessdata": "test-cookie", "bili_jct": "csrf", "dedeuserid": "1"}
    fake = SimpleNamespace(generate_qrcode=AsyncMock(return_value=SimpleNamespace(image_path=str(qr))),
                           poll=AsyncMock(return_value=SimpleNamespace(is_done=True, credential=credential)))
    monkeypatch.setattr("maibot_plugin_bilibili.plugin.BiliQrLoginClient", lambda **kwargs: fake)
    await p.login("private-stream")
    assert p.store.get_credential() == credential
    assert DataManager(Path(p.store.path).parent).get_credential() == credential
    assert not qr.exists()
    assert "test-cookie" not in json.dumps(host.sent)


async def test_logout_restores_configured_sessdata(plugin):
    p, _ = plugin
    p.config.bili.sessdata = "configured-cookie"
    await p.store.set_credential({"sessdata": "scan-cookie"})
    p.client.logout = AsyncMock(return_value=True)
    await p.command(stream_id="private-stream", user_id="1", text="/bili_logout")
    assert p.store.get_credential() is None
    assert p.client.credential.sessdata == "configured-cookie"


async def test_renderer_uses_real_png_response_and_removes_temporary_card(plugin):
    import base64
    import io
    from PIL import Image
    p, host = plugin
    p.config.push.render_as_image = True
    buffer = io.BytesIO()
    Image.new("RGB", (630, 500), "pink").save(buffer, format="PNG")
    p.renderer.context = SimpleNamespace(render=SimpleNamespace(html2png=AsyncMock(return_value={"image_base64": base64.b64encode(buffer.getvalue()).decode()})))
    await subscribe(p)
    await p.engine.check("group-stream", 42, {"items": [dynamic(), dynamic("100")]}, None)
    assert host.sent[0][1]["segments"][0]["type"] == "image"
    assert not list(p.renderer.cache_dir.glob("card-*.png"))


async def test_bgm_tool_returns_original_data_through_sdk_component(plugin, monkeypatch):
    p, _ = plugin
    fake = AsyncMock(return_value=[{"id": 1, "name": "测试番剧", "name_cn": "测试番剧", "date": "2026-01-01", "rating": {"score": 8.5, "rank": 100}}])
    monkeypatch.setattr("maibot_plugin_bilibili.bgm_client.BangumiApiClient.search_subjects", fake)
    result = await p.bgm_search_subjects_advanced(keyword="测试", filters={"subject_type": "anime"}, stream_id="group-stream")
    assert "测试番剧" in result["content"]
    assert fake.await_args.kwargs["filter_payload"]["type"] == [2]


async def test_bili_tool_filters_runtime_extra_arguments(plugin):
    p, _ = plugin
    p.client.get_hot_videos = AsyncMock(return_value={"list": [{"title": "测试热门", "bvid": "BV1xx411c7mD", "owner": {"name": "UP"}, "stat": {}}]})
    result = await p.bili_search_hot_videos(keyword="", limit=1, stream_id="group-stream", context={"extra": True})
    assert "BV1xx411c7mD" in result["content"]


async def test_avatar_upload_validates_and_replaces_atomically(plugin, tmp_path):
    from PIL import Image
    p, _ = plugin
    source = Path(p.ctx.paths.data_dir) / "uploads" / "logo.png"
    source.parent.mkdir(parents=True)
    Image.new("RGB", (80, 80), "pink").save(source)
    p._ctx.webui = SimpleNamespace(claim_upload=AsyncMock(return_value={"path": str(source)}))
    await p.page_logo_upload("test-token")
    assert p.logo.custom_path.is_file() and not source.exists()
    with Image.open(p.logo.custom_path) as image:
        assert image.size == (80, 80)


async def test_member_cannot_enable_atall_even_with_member_subscribe(plugin):
    p, _ = plugin
    p.config.access.allow_member_subscribe = True
    await p.command(stream_id="group-stream", user_id="2", group_id="100", text="/bili_sub 42 at_all")
    assert not p.store.get_subscription("group-stream", 42)


async def test_groups_are_isolated(plugin):
    p, host = plugin
    await subscribe(p, "group-stream", "广告")
    await subscribe(p, "private-stream")
    dyn = {"items": [dynamic(text="广告内容"), dynamic("100")]}
    await p.engine.check("group-stream", 42, dyn, None)
    await p.engine.check("private-stream", 42, dyn, None)
    assert len(host.sent) == 1 and host.sent[0][1]["stream_id"] == "private-stream"


def test_forward_with_empty_rich_text_nodes_does_not_stop_the_feed(plugin):
    p, _ = plugin
    forwarded = dynamic("102", kind="DYNAMIC_TYPE_FORWARD")
    forwarded["orig"] = dynamic("99", "转发原文")
    forwarded["modules"]["module_dynamic"] = {"desc": None}
    sub = SubscriptionRecord(uid=42, filter_types=["forward_lottery", "lottery"])
    results = p.parser._parse_and_filter_dynamics({"items": [forwarded, dynamic()]}, sub)

    assert [result.dyn_id for result in results] == ["102", "101"]
    assert all(result.has_payload() for result in results)
    assert results[0].payload.forward.summary == "转发原文"
    assert results[0].payload.url == "https://t.bilibili.com/102"


@pytest.mark.parametrize("major", [None, {}, {"opus": None}, {"opus": {"summary": None, "pics": None}}])
def test_word_without_opus_summary_falls_back_to_desc(plugin, major):
    p, _ = plugin
    item = dynamic()
    item["modules"]["module_dynamic"] = {"major": major, "desc": {"text": "你好 <动态>"}}
    sub = SubscriptionRecord(uid=42)
    result, = p.parser._parse_and_filter_dynamics({"items": [item]}, sub)

    assert result.has_payload()
    assert result.payload.summary == "你好 <动态>"
    assert result.payload.text == "你好 &lt;动态&gt;"
    assert result.payload.url == "https://t.bilibili.com/101" and result.payload.qrcode
    sub.filter_regex = ["你好"]
    filtered, = p.parser._parse_and_filter_dynamics({"items": [item]}, sub)
    assert not filtered.has_payload()


@pytest.mark.parametrize("kind", ["DYNAMIC_TYPE_WORD", "DYNAMIC_TYPE_DRAW", "DYNAMIC_TYPE_ARTICLE", "DYNAMIC_TYPE_AV", "DYNAMIC_TYPE_FORWARD"])
@pytest.mark.parametrize("modules", [None, {}, {"module_dynamic": None}, {"module_dynamic": {"desc": None, "major": None}},
                                     {"module_dynamic": {"desc": None, "major": {"opus": {"summary": None}, "archive": None}}}])
def test_missing_dynamic_fields_leave_a_valid_payload(plugin, kind, modules):
    p, _ = plugin
    item = {"id_str": "101", "type": kind, "orig": None}
    if modules is not None:
        item["modules"] = modules
    result, = p.parser._parse_and_filter_dynamics({"items": [item]}, SubscriptionRecord(uid=42))
    assert result.has_payload()
    assert result.payload.url == "https://t.bilibili.com/101"
    assert result.payload.image_urls == []
    assert p.renderer.build_render_data({**item, "modules": modules}, is_forward=True).url == ""


async def test_polling_shares_uid_requests_between_chats(plugin):
    p, _ = plugin
    await subscribe(p, "group-stream")
    await subscribe(p, "private-stream")
    p.client.credential = SimpleNamespace()
    p.client.get_latest_dynamics.reset_mock()
    p.client.get_live_info_by_uids.reset_mock()
    done = asyncio.Event()
    checked = []

    async def check(stream_id, uid, dyn, live, *, render_cache):
        checked.append(stream_id)
        if len(checked) == 2:
            done.set()

    p.engine.check = check
    task = p.spawn(p.engine.start())
    await asyncio.wait_for(done.wait(), timeout=3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert set(checked) == {"group-stream", "private-stream"}
    p.client.get_latest_dynamics.assert_awaited_once_with(42)
    p.client.get_live_info_by_uids.assert_awaited_once_with([42])


@pytest.mark.parametrize("long_card", [False, True])
@pytest.mark.parametrize("live_status", [0, 1])
async def test_poll_reuses_dynamic_and_live_cards_until_all_targets_finish(plugin, tmp_path, long_card, live_status, monkeypatch):
    from PIL import Image

    p, _ = plugin
    p.config.push.render_as_image = True
    for stream in ("group-stream", "private-stream"):
        await subscribe(p, stream)
        await p.store.update_live_status(stream, 42, not live_status, live_start_ts=1000 if not live_status else 0)
    p.client.credential = SimpleNamespace()
    p.client.get_latest_dynamics.return_value = {"items": [dynamic(), dynamic("100")]}
    p.client.get_live_info_by_uids.return_value = {42: {"live_status": live_status, "room_id": 99, "live_time": 1000, "title": "直播标题"}}
    cards = {}
    sent = []

    async def render(payload):
        path = tmp_path / f"{len(cards)}.png"
        Image.new("RGB", (2, 25001 if long_card else 2), "red").save(path)
        cards[payload.url] = path
        return str(path)

    async def send(stream_id, segments, **kwargs):
        assert not long_card
        assert segments and segments[0]["type"] == "image"
        sent.append(stream_id)

    async def send_file(stream_id, path, name):
        assert long_card and Path(path).is_file()
        sent.append(stream_id)

    async def stop_after_round(delay):
        raise asyncio.CancelledError

    p.renderer.render_dynamic = AsyncMock(side_effect=render)
    p.transport.send = send
    p.transport.send_file = send_file
    monkeypatch.setattr("maibot_plugin_bilibili.services.engine.asyncio.sleep", stop_after_round)
    with pytest.raises(asyncio.CancelledError):
        await p.engine.start()

    assert p.renderer.render_dynamic.await_count == 2
    assert set(cards) == {"https://www.bilibili.com/opus/101", "https://live.bilibili.com/99"}
    assert sent == [stream for stream in ("group-stream", "private-stream") for _ in cards]
    assert not list(tmp_path.glob("*.png"))


@pytest.mark.parametrize("operation", ["single", "page_test", "receive", "retry"])
async def test_standalone_sends_clean_up_their_card(plugin, tmp_path, operation):
    from PIL import Image

    p, host = plugin
    await subscribe(p)
    p.config.push.render_as_image = True
    path = tmp_path / "standalone.png"

    async def render(payload):
        assert not path.exists()
        Image.new("RGB", (2, 2), "blue").save(path)
        return str(path)

    p.renderer.render_dynamic = AsyncMock(side_effect=render)
    if operation == "page_test":
        await p.page_test("group-stream", "42")
    elif operation == "receive":
        p.client.get_video_info = AsyncMock(return_value={"info": {"title": "测试视频"}})
        await p.receive(message("BV1xx411c7mD"))
    else:
        host.confirmed = operation != "retry"
        await p.engine.check("group-stream", 42, {"items": [dynamic()]}, None)
        assert not path.exists()
        if operation == "retry":
            record, = p.engine.pending().values()
            host.confirmed = True
            assert await p.engine.process_due_retries(now=record["next_retry_at"]) == 1
            assert not p.engine.pending()
    assert p.renderer.render_dynamic.await_count == (2 if operation == "retry" else 1)
    assert not path.exists() and host.sent


async def test_post_delivery_errors_still_counts_as_sent(plugin):
    p, host = plugin
    await subscribe(p)
    orig_rpc = host.rpc

    async def rpc_with_post_error(method, plugin_id="", payload=None, **kwargs):
        res = await orig_rpc(method, plugin_id=plugin_id, payload=payload, **kwargs)
        if method == "cap.call" and payload["capability"].startswith("send."):
            res = {**res, "post_delivery_errors": ["history_write_failed"]}
        return res

    p._ctx._rpc_call = rpc_with_post_error
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    assert len(host.sent) == 1
    assert not p.engine.pending()
    assert p.store.get_subscription("group-stream", 42).last == "101"


async def test_private_admin_alert_preserves_multi_account_route(plugin):
    p, host = plugin
    host.streams.append(
        {"stream_id": "group-stream-acct2", "platform": "qq", "group_id": "200", "group_name": "二号群", "account_id": "2000", "user_id": "", "scope": "bot2"}
    )
    await subscribe(p, "group-stream-acct2")
    p.config.access.admin_users = ["1"]
    p.config.push.retry_max_attempts = 0
    p.config.push.notify_admin_on_retry_fail = True
    orig_rpc = host.rpc

    async def rpc(method, plugin_id="", payload=None, **kwargs):
        if method == "cap.call" and payload["capability"].startswith("send."):
            host.confirmed = payload["args"].get("stream_id") == "opened-private-1"
        return await orig_rpc(method, plugin_id=plugin_id, payload=payload, **kwargs)

    p._ctx._rpc_call = rpc
    await p.engine.check("group-stream-acct2", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    open_calls = [c[1]["args"] for c in host.calls if c[1].get("capability") == "chat.open_session"]
    assert open_calls and open_calls[-1]["account_id"] == "2000" and open_calls[-1]["scope"] == "bot2"
    assert any(item[1].get("stream_id") == "opened-private-1" for item in host.sent)


def test_all_config_sections_and_fields_have_chinese_labels():
    p = create_plugin()
    p.set_plugin_config({})
    schema = p.build_config_schema()
    sections = schema.get("sections") or {}
    assert len(sections) == 6
    total_fields = 0
    for sec_name, sec_meta in sections.items():
        title = str(sec_meta.get("title") or sec_meta.get("label") or "")
        assert title and any("\u4e00" <= ch <= "\u9fff" for ch in title), (sec_name, title)
        sec_fields = sec_meta.get("fields") or {}
        assert sec_fields, sec_name
        for field_name, field_meta in sec_fields.items():
            total_fields += 1
            label = str(field_meta.get("label") or "")
            desc = str(field_meta.get("description") or "")
            assert label and any("\u4e00" <= ch <= "\u9fff" for ch in label), (sec_name, field_name, label)
            assert desc and any("\u4e00" <= ch <= "\u9fff" for ch in desc), (sec_name, field_name, desc)
    assert total_fields == 33


def test_quiet_hours_boundaries_and_invalid(plugin):
    p, _ = plugin
    p.config.push.quiet_hours_enabled = True
    p.config.push.quiet_hours_start, p.config.push.quiet_hours_end = "23:00", "08:00"
    from datetime import datetime
    assert p.engine.quiet_hours_end(datetime(2026, 12, 24, 23, 0)) == datetime(2026, 12, 25, 8, 0)
    assert p.engine.quiet_hours_end(datetime(2026, 12, 25, 7, 59)) == datetime(2026, 12, 25, 8, 0)
    assert p.engine.quiet_hours_end(datetime(2026, 12, 25, 8, 0)) is None
    p.config.push.quiet_hours_start, p.config.push.quiet_hours_end = "12:00", "14:00"
    assert p.engine.quiet_hours_end(datetime(2026, 12, 24, 12, 0)) == datetime(2026, 12, 24, 14, 0)
    assert p.engine.quiet_hours_end(datetime(2026, 12, 24, 14, 0)) is None
    p.config.push.quiet_hours_start = p.config.push.quiet_hours_end = "12:00"
    assert p.engine.quiet_hours_end(datetime(2026, 12, 24, 12, 0)) is None
    p.config.push.quiet_hours_start = "bad"
    assert p.engine.quiet_hours_end(datetime(2026, 12, 24, 12, 0)) is None


async def test_page_test_preserves_cursor_without_mentions(plugin):
    p, host = plugin
    sub = await subscribe(p, options="at_all")
    before = sub.to_dict()
    p.client.get_latest_dynamics.return_value = {"items": [dynamic()]}
    result = await p.page_test("group-stream", "42")
    assert "测试" in result["message"]
    assert sub.to_dict() == before
    assert all(segment["type"] != "at" for segment in host.sent[-1][1]["segments"])


async def test_name_cache_changes_only_when_needed(plugin):
    p, _ = plugin
    sub = await subscribe(p)
    assert sub.up_name == "测试UP"
    assert not await p.store.update_up_name("group-stream", 42, "测试UP")
    assert not await p.store.update_up_name("group-stream", 42, "")
    await p.engine.check("group-stream", 42, None, {"uname": "新昵称", "live_status": 0})
    assert sub.up_name == "新昵称"
    assert DataManager(Path(p.store.path).parent).get_subscription("group-stream", 42).up_name == "新昵称"
    assert (await p.page_state())["subscriptions"][0]["up_name"] == "新昵称"


@pytest.mark.parametrize("option,external_success,skip", [("at_all", True, True), ("at_all", False, True), ("at_sub", True, True), ("at_sub", False, False)])
async def test_forward_retry_mentions_protection(plugin, option, external_success, skip):
    p, host = plugin
    p.config.push.forward = True
    await subscribe(p, options=option)
    original = host.rpc

    async def failing(method, plugin_id="", payload=None, **kwargs):
        result = await original(method, plugin_id=plugin_id, payload=payload, **kwargs)
        if payload["capability"] == "send.forward" or (payload["capability"] == "send.hybrid" and not external_success):
            return {"success": False, "sent": False}
        return result

    p._ctx._rpc_call = failing
    await p.engine.check("group-stream", 42, {"items": [dynamic()]}, None)
    record = next(iter(p.engine.pending().values()))
    assert record["skip_mentions"] is skip
    p._ctx._rpc_call = original
    host.sent.clear()
    await p.engine.process_due_retries(now=record["next_retry_at"])
    assert [name for name, _ in host.sent] == (["send.forward"] if skip else ["send.hybrid", "send.forward"])
    assert not p.engine.pending()


async def test_retry_persists_mentions_after_later_forward_failure(plugin):
    p, host = plugin
    p.config.push.forward = True
    await subscribe(p, options="at_sub")
    host.confirmed = False
    await p.engine.check("group-stream", 42, {"items": [dynamic()]}, None)
    task = next(iter(p.engine.pending().values()))
    assert not task["skip_mentions"]
    original = host.rpc

    async def forward_fails(method, plugin_id="", payload=None, **kwargs):
        result = await original(method, plugin_id=plugin_id, payload=payload, **kwargs)
        return {"success": False, "sent": False} if payload["capability"] == "send.forward" else result

    host.confirmed = True
    p._ctx._rpc_call = forward_fails
    await p.engine.process_due_retries(now=task["next_retry_at"])
    current = next(iter(p.engine.pending().values()))
    assert current["skip_mentions"]
    assert DataManager(Path(p.store.path).parent).data["pending_deliveries"][current["id"]]["skip_mentions"]


async def test_hot_update_keeps_workers_clients_and_caches(plugin):
    p, _ = plugin
    original_engine, original_client = p.engine, p.client
    p.engine.due[42] = 123
    p.engine.summary_cache["sample"] = "cached"
    worker = p.spawn(asyncio.sleep(100))
    updated = p.config.model_dump()
    updated["push"].update(retry_interval_secs=33, renderer_template="simple", recent_dynamic_cache=99)
    updated["bili"].update(proxy="http://localhost:1234", sessdata="configured")
    updated["access"]["admin_users"] = ["2"]
    p.set_plugin_config(updated)
    await p.on_config_update("self", updated, "2")
    assert p.engine is original_engine and p.client is original_client
    assert not worker.done() and p.engine.due == {42: 123}
    assert p.engine.summary_cache["sample"] == "cached"
    assert p.renderer.style == "simple" and p.store.recent_dynamic_cache == 99
    assert p.client.credential.sessdata == "configured" and p.client.proxy == "http://localhost:1234"
    assert p.config.push.retry_interval_secs == 33 and p.config.access.admin_users == ["2"]
    p.client.proxy = ""
    p.client._apply_proxy()


async def test_hot_update_only_toggle_restarts(plugin):
    p, _ = plugin
    p.on_load, p.on_unload = AsyncMock(), AsyncMock()
    updated = p.config.model_dump()
    updated["plugin"]["enabled"] = False
    await p.on_config_update("self", updated, "2")
    p.on_unload.assert_awaited_once()
    p.on_load.assert_not_awaited()
    updated["plugin"]["enabled"] = True
    await p.on_config_update("self", updated, "3")
    p.on_load.assert_awaited_once()


async def test_auth_alert_deduplicates_and_login_resets(plugin, monkeypatch):
    from maibot_plugin_bilibili.core.credential_lifecycle import CredentialRefreshResult, CredentialRefreshStatus
    p, host = plugin
    p.config.access.admin_users = ["1", "1", "2"]
    p.credentials.refresh_if_required = AsyncMock(return_value=CredentialRefreshResult(CredentialRefreshStatus.RELOGIN_REQUIRED))

    async def stop_sleep(*args):
        raise asyncio.CancelledError

    with monkeypatch.context() as context:
        context.setattr("maibot_plugin_bilibili.plugin.asyncio.sleep", stop_sleep)
        for _ in range(2):
            with pytest.raises(asyncio.CancelledError):
                await p.credential_loop()
        assert len(host.sent) == 2
        p.credentials.refresh_if_required.return_value = CredentialRefreshResult(CredentialRefreshStatus.REFRESHED)
        with pytest.raises(asyncio.CancelledError):
            await p.credential_loop()
        assert not p._auth_notified
        p.credentials.refresh_if_required.return_value = CredentialRefreshResult(CredentialRefreshStatus.RELOGIN_REQUIRED)
        p.config.bili.notify_admin_on_auth_or_risk = False
        with pytest.raises(asyncio.CancelledError):
            await p.credential_loop()
        assert len(host.sent) == 2


async def test_risk_notification_cooldown_and_backoff(plugin, monkeypatch):
    p, host = plugin
    for _ in range(3):
        p.client.record_request_error(RuntimeError("HTTP 412"))
        await p.engine._record_poll_result(False)
    await p.engine.notify_risk()
    await p.engine.notify_risk()
    assert len(host.sent) == 1
    p.engine._risk_notified_at -= 21601
    await p.engine.notify_risk()
    assert len(host.sent) == 2
    monkeypatch.setattr("maibot_plugin_bilibili.services.engine.random.uniform", lambda start, end: end)
    delays = [p.engine.poll_delay(42, False) for _ in range(10)]
    assert delays[0] == 360 and delays[-1] == 3600
    assert sorted(delays) == delays
    assert p.engine.poll_delay(42, True) == 300 and 42 not in p.engine._poll_backoff
    p.client.mark_request_success()
    assert not p.client.risk_count and not p.client.last_error_signal


@pytest.mark.parametrize("integer_keys", [True, False])
async def test_live_batches_share_results_and_skip_filtered_uids(plugin, integer_keys, monkeypatch):
    p, _ = plugin
    for uid in range(1, 54):
        await p.store.add_subscription("group-stream", SubscriptionRecord(uid=uid, filter_types=["live"] if uid == 1 else []))
    p.client.credential = SimpleNamespace()
    original_sleep = asyncio.sleep
    import time
    clock = {"offset": 0.0}
    async def fast_sleep(delay):
        clock["offset"] += delay
        await original_sleep(0)
    monkeypatch.setattr("maibot_plugin_bilibili.services.engine.asyncio.sleep", fast_sleep)
    monkeypatch.setattr("maibot_plugin_bilibili.services.engine.time", SimpleNamespace(monotonic=lambda: time.monotonic() + clock["offset"], time=time.time))
    p.client.get_live_info_by_uids = AsyncMock(side_effect=lambda uids: {(uid if integer_keys else str(uid)): {"uname": str(uid)} for uid in uids})
    checked = []
    done = asyncio.Event()

    async def check(stream_id, uid, dyn, live, *, render_cache):
        checked.append(uid)
        assert live == (None if uid == 1 else {"uname": str(uid)})
        if len(checked) == 53:
            done.set()

    p.engine.check = check
    task = p.spawn(p.engine.start())
    await asyncio.wait_for(done.wait(), 3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    batches = [call.args[0] for call in p.client.get_live_info_by_uids.await_args_list]
    assert len(batches) == 2 and all(len(batch) <= 50 for batch in batches)
    assert {uid for batch in batches for uid in batch} == set(range(2, 54))


@pytest.mark.parametrize("outcome", ["success", "timeout", "error"])
async def test_page_qr_login_states_and_no_secrets(plugin, monkeypatch, tmp_path, outcome):
    p, _ = plugin
    qr = tmp_path / "qr.png"
    qr.write_bytes(b"png")
    secret = {"sessdata": "TOP-SECRET", "bili_jct": "csrf", "dedeuserid": "1"}
    poll = AsyncMock(return_value=SimpleNamespace(is_done=outcome == "success", is_timeout=outcome == "timeout", credential=secret))
    if outcome == "error":
        poll.side_effect = RuntimeError("TOP-SECRET")
    fake = SimpleNamespace(generate_qrcode=AsyncMock(return_value=SimpleNamespace(image_path=str(qr))), poll=poll)
    monkeypatch.setattr("maibot_plugin_bilibili.plugin.BiliQrLoginClient", lambda **kwargs: fake)
    p._auth_notified.add("1")
    result = await p.page_login_start()
    assert result["image"] == "data:image/png;base64,cG5n" and not qr.exists()
    await p.login_task
    status = await p.page_login_status()
    assert status["status"] == outcome
    assert "TOP-SECRET" not in json.dumps([result, status, await p.page_state()])
    if outcome == "success":
        assert p.store.get_credential() == secret and not p._auth_notified
    p.client.logout = AsyncMock(return_value=True)
    assert (await p.page_logout())["status"] == "idle"
    assert p.store.get_credential() is None


async def test_page_login_busy_and_logout_cancels(plugin):
    p, _ = plugin
    p.login_task = p.spawn(asyncio.sleep(100))
    with pytest.raises(ValueError, match="已有扫码"):
        await p.page_login_start()
    p.client.logout = AsyncMock(return_value=False)
    await p.page_logout()
    assert p.login_task.cancelled()


async def test_cached_profile_used_when_subscription_created_or_edited(plugin):
    p, _ = plugin
    p.client.user_names[42] = "资料昵称"
    p.client.get_latest_dynamics.return_value = None
    sub = await subscribe(p)
    assert sub.up_name == "资料昵称"
    p.client.user_names[42] = "修改昵称"
    await subscribe(p)
    assert sub.up_name == "修改昵称"


async def test_bangumi_token_hot_update_preserves_engine(plugin):
    p, _ = plugin
    engine, bili_tool = p.engine, p.tools["bili_search_hot_videos"]
    old_tool = p.tools["get_bgm_daily_schedule"]
    updated = p.config.model_dump()
    updated["bili"]["bangumi_token"] = "test-token"
    p.set_plugin_config(updated)
    await p.on_config_update("self", updated, "2")
    assert p.engine is engine and p.tools["bili_search_hot_videos"] is bili_tool
    assert p.tools["get_bgm_daily_schedule"] is not old_tool


async def test_quiet_hours_mute_at_all_preserves_personal_mentions(plugin, monkeypatch):
    from datetime import datetime

    p, host = plugin
    sub = await subscribe(p, options="at_all")
    await p.store.update_subscription("group-stream", 42, [], [], False, at_all=True, add_sub_users=["777"])
    p.config.push.quiet_hours_enabled = True
    p.config.push.quiet_hours_mode = "mute_at_all"
    monkeypatch.setattr(p.engine, "quiet_hours_end", lambda now=None: datetime(2026, 12, 25, 8, 0))
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    assert len(host.sent) == 1
    at_targets = [seg["data"]["target_user_id"] for seg in host.sent[-1][1]["segments"] if seg.get("type") == "at"]
    assert at_targets == ["777"]
    assert sub.last == "101"

    host.sent.clear()
    monkeypatch.setattr(p.engine, "quiet_hours_end", lambda now=None: None)
    await p.engine.check("group-stream", 42, {"items": [dynamic("102"), dynamic("101")]}, None)
    assert len(host.sent) == 1
    at_targets = [seg["data"]["target_user_id"] for seg in host.sent[-1][1]["segments"] if seg.get("type") == "at"]
    assert at_targets == ["all"]


async def test_quiet_hours_delay_defers_and_delivers_after_end(plugin, monkeypatch):
    from datetime import datetime

    p, host = plugin
    sub = await subscribe(p)
    p.config.access.admin_users = ["1"]
    p.config.push.quiet_hours_enabled = True
    p.config.push.quiet_hours_start = "23:00"
    p.config.push.quiet_hours_end = "08:00"
    p.config.push.quiet_hours_mode = "delay"
    p.config.push.notify_admin_on_retry_fail = True

    quiet_now = datetime(2026, 12, 24, 23, 30)
    quiet_end = datetime(2026, 12, 25, 8, 0)
    monkeypatch.setattr("maibot_plugin_bilibili.services.engine.time.time", lambda: quiet_now.timestamp())
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    assert not host.sent
    assert sub.last == "101"
    pending = list(p.engine.pending().values())
    assert len(pending) == 1
    record = pending[0]
    assert record["status"] == "deferred"
    assert record["retry_count"] == 0
    assert record["next_retry_at"] == pytest.approx(quiet_end.timestamp())
    assert not record["notified_admin"]

    # Still within quiet hours: should stay deferred without sending
    assert await p.engine.process_due_retries(now=datetime(2026, 12, 25, 1, 0).timestamp()) == 0
    assert not host.sent and len(p.engine.pending()) == 1

    # Quiet hours ended: deliver automatically and clear pending record
    assert await p.engine.process_due_retries(now=quiet_end.timestamp()) == 1
    assert len(host.sent) == 1
    assert not p.engine.pending()


@pytest.mark.parametrize("max_retries,expected_status,expect_admin_alert", [(3, "retrying", False), (0, "failed", True)])
async def test_deferred_first_delivery_failure_retry_semantics(plugin, monkeypatch, max_retries, expected_status, expect_admin_alert):
    from datetime import datetime

    p, host = plugin
    await subscribe(p)
    p.config.access.admin_users = ["1"]
    p.config.push.quiet_hours_enabled = True
    p.config.push.quiet_hours_start = "23:00"
    p.config.push.quiet_hours_end = "08:00"
    p.config.push.quiet_hours_mode = "delay"
    p.config.push.retry_max_attempts = max_retries
    p.config.push.notify_admin_on_retry_fail = True

    quiet_now = datetime(2026, 12, 24, 23, 30)
    quiet_end = datetime(2026, 12, 25, 8, 0)
    monkeypatch.setattr("maibot_plugin_bilibili.services.engine.time.time", lambda: quiet_now.timestamp())
    await p.engine.check("group-stream", 42, {"items": [dynamic("101"), dynamic("100")]}, None)
    assert len(p.engine.pending()) == 1

    orig_rpc = host.rpc

    async def fail_group_only(method, plugin_id="", payload=None, **kwargs):
        if method == "cap.call" and payload["capability"].startswith("send."):
            host.confirmed = payload["args"].get("stream_id") != "group-stream"
        return await orig_rpc(method, plugin_id=plugin_id, payload=payload, **kwargs)

    p._ctx._rpc_call = fail_group_only
    assert await p.engine.process_due_retries(now=quiet_end.timestamp()) == 1
    record = next(iter(p.engine.pending().values()))
    assert record["status"] == expected_status
    assert record["retry_count"] == 0
    assert record["notified_admin"] is expect_admin_alert
    admin_msgs = [item for item in host.sent if item[1].get("stream_id") != "group-stream"]
    assert bool(admin_msgs) is expect_admin_alert


async def test_page_state_structured_filters_and_redacted_diagnostics(plugin):
    import time as std_time

    p, _ = plugin
    secret = {
        "sessdata": "SECRET-SESSDATA-VALUE",
        "bili_jct": "SECRET-CSRF-VALUE",
        "buvid3": "SECRET-BUVID3",
        "dedeuserid": "987654321",
        "ac_time_value": "SECRET-AC-TIME",
    }
    await p.store.set_credential(secret)
    p.client.set_credential(secret)
    await subscribe(p, options='lottery "广告 推广" at_all live_atall')
    p.config.push.quiet_hours_enabled = True
    p.config.push.quiet_hours_start = "23:00"
    p.config.push.quiet_hours_end = "08:00"
    p.config.push.quiet_hours_mode = "delay"
    p.engine._risk_polls = 2
    p.engine._poll_backoff[42] = 600.0
    p.engine.due[42] = std_time.monotonic() + 120.0
    await p.store.set_last_success_sub_notify_ts(1700000000)

    state = await p.page_state()
    dumped = json.dumps(state, ensure_ascii=False)
    for leaked in ("SECRET-SESSDATA-VALUE", "SECRET-CSRF-VALUE", "SECRET-BUVID3", "SECRET-AC-TIME"):
        assert leaked not in dumped

    sub_item = state["subscriptions"][0]
    assert sub_item["filter_types"] == ["lottery"]
    assert sub_item["filter_regex"] == ["广告 推广"]
    assert sub_item["at_all"] is True
    assert sub_item["live_atall"] is True

    diag = state["diagnostics"]
    assert diag["auth_source"] == "qrcode"
    assert diag["account_uid"] == "987654321"
    assert diag["risk_polls"] == 2
    assert diag["last_success_notify_ts"] == 1700000000
    assert diag["quiet_hours"]["enabled"] is True
    assert diag["quiet_hours"]["mode"] == "delay"
    assert len(diag["backoff_uids"]) == 1
    assert diag["backoff_uids"][0]["uid"] == "42"
    assert diag["backoff_uids"][0]["delay_secs"] == 600
    assert diag["pending_counts"] == {"retrying": 0, "deferred": 0, "failed": 0, "legacy": 0}


async def test_page_pending_bulk_retry_all_and_clear_failed(plugin):
    from datetime import datetime
    from maibot_plugin_bilibili.core.models import RenderPayload

    p, host = plugin
    await subscribe(p)
    payload = RenderPayload(name="测试UP", title="测试标题", text="正文", url="https://t.bilibili.com/1")
    await p.engine._enqueue_retry("group-stream", 42, payload, "dynamic", False, "timeout", dyn_id="201")
    await p.engine._enqueue_retry(
        "group-stream", 42, payload, "dynamic", False, "",
        defer_until=datetime(2099, 1, 1, 8, 0).timestamp(), dyn_id="202",
    )
    p.config.push.retry_max_attempts = 0
    await p.engine._enqueue_retry("group-stream", 42, payload, "dynamic", False, "permanent", dyn_id="203")
    p.config.push.retry_max_attempts = 3

    statuses_before = sorted(item["status"] for item in p.engine.pending().values())
    assert statuses_before == ["deferred", "failed", "retrying"]

    cleared = await p.page_pending_bulk("clear_failed")
    assert cleared["count"] == 1
    statuses_after_clear = sorted(item["status"] for item in p.engine.pending().values())
    assert statuses_after_clear == ["deferred", "retrying"]

    retried = await p.page_pending_bulk("retry_all")
    assert retried["count"] == 2
    await asyncio.gather(*list(p.tasks), return_exceptions=True)
    assert len(host.sent) == 2
    assert not p.engine.pending()
