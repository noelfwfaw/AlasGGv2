import asyncio
import json

import pytest

from module.notify import qqbot


class FakeWebSocket:
    def __init__(self, events):
        self.events = list(events)
        self.sent = []

    async def recv(self):
        if not self.events:
            await asyncio.sleep(3600)
        return json.dumps(self.events.pop(0))

    async def send(self, payload):
        event = json.loads(payload)
        self.sent.append(event)
        if event.get("op") == 2:
            self.events.append(
                {
                    "op": 0,
                    "s": 1,
                    "t": "READY",
                    "d": {"session_id": "session"},
                }
            )


class FakeConnect:
    def __init__(self, websocket):
        self.websocket = websocket

    async def __aenter__(self):
        return self.websocket

    async def __aexit__(self, *args):
        return False


def test_format_message_and_truncate():
    text = qqbot._format_message("Alas crashed", "content")
    assert text.startswith("【Alas crashed】\n")
    assert len(qqbot._format_message("title", "x" * 5000)) == qqbot.MAX_MESSAGE_CHARS


def test_payload_requires_all_fields():
    with pytest.raises(qqbot.QQBotNotifyError, match="missing config"):
        qqbot._payload({"appid": "1"})


def test_payload_reads_aliases_and_timeout():
    appid, secret, group_openid, timeout = qqbot._payload(
        {
            "app_id": 123,
            "app_secret": "secret",
            "group_openid": 456,
            "timeout": "30",
        }
    )
    assert (appid, secret, group_openid, timeout) == ("123", "secret", "456", 30.0)


def test_gateway_waits_for_ready_and_sends_while_connected(monkeypatch):
    websocket = FakeWebSocket([{"op": 10, "d": {"heartbeat_interval": 30000}}])
    sent = []

    def fake_connect(*args, **kwargs):
        return FakeConnect(websocket)

    monkeypatch.setattr(qqbot, "_import_websockets", lambda: type("W", (), {"connect": staticmethod(fake_connect)}))
    monkeypatch.setattr(qqbot, "_get_access_token", lambda *args: "token")
    monkeypatch.setattr(qqbot, "_get_gateway_url", lambda *args: "wss://gateway.invalid")
    monkeypatch.setattr(qqbot, "_post_group_message", lambda *args: sent.append(args))

    asyncio.run(qqbot._send_via_gateway("appid", "secret", "group", "hello", 5))

    assert websocket.sent[0]["op"] == 2
    assert websocket.sent[0]["d"]["token"] == "QQBot token"
    assert websocket.sent[0]["d"]["intents"] == qqbot.PUBLIC_MESSAGES_INTENT
    assert sent[0][:4] == ("appid", "token", "group", "hello")
    assert sent[0][4] <= 5


def test_gateway_reports_rejected_session(monkeypatch):
    websocket = FakeWebSocket(
        [
            {"op": 10, "d": {"heartbeat_interval": 30000}},
            {"op": 9},
        ]
    )

    monkeypatch.setattr(
        qqbot,
        "_import_websockets",
        lambda: type("W", (), {"connect": staticmethod(lambda *a, **k: FakeConnect(websocket))}),
    )
    monkeypatch.setattr(qqbot, "_get_access_token", lambda *args: "token")
    monkeypatch.setattr(qqbot, "_get_gateway_url", lambda *args: "wss://gateway.invalid")

    with pytest.raises(qqbot.QQBotNotifyError, match="rejected the session"):
        asyncio.run(qqbot._send_via_gateway("appid", "secret", "group", "hello", 5))


def test_send_qqbot_notify_uses_formatted_message(monkeypatch):
    received = {}

    async def fake_send(*args):
        received["args"] = args
        return {"id": "message"}

    monkeypatch.setattr(qqbot, "_send_via_gateway", fake_send)

    assert qqbot.send_qqbot_notify(
        {"appid": "1", "secret": "secret", "group_openid": "group"},
        title="Alas crashed",
        content="details",
    )
    assert received["args"][:3] == ("1", "secret", "group")
    assert received["args"][3] == "【Alas crashed】\ndetails"


def test_send_qqbot_notify_reports_missing_fields(monkeypatch):
    assert not qqbot.send_qqbot_notify({}, title="title", content="content")


def test_handle_notify_routes_qqbot_provider(monkeypatch):
    from module.notify import notify

    received = {}

    def fake_send(config, **kwargs):
        received.update(config=config, kwargs=kwargs)
        return True

    monkeypatch.setattr(qqbot, "send_qqbot_notify", fake_send)
    assert notify.handle_notify(
        "provider: qqbot\nappid: '1'\nsecret: 'secret'\ngroup_openid: 'group'",
        title="Alas crashed",
        content="details",
    )
    assert received["config"]["appid"] == "1"
    assert received["kwargs"] == {"title": "Alas crashed", "content": "details"}
