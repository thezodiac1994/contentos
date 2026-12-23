"""Tests for the Telegram ops adapter and webhook router against a fake Telegram HTTP server."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contentos.ops import (
    AlertContract,
    InMemoryOpsBackend,
    InMemoryOpsStore,
    OpsChannel,
    OpsService,
    TelegramChannelAdapter,
    TelegramConfig,
    VideoStatusContract,
    create_telegram_router,
)


class FakeTelegramServer:
    """Minimal local HTTP server emulating Telegram Bot API endpoints."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._next_message_id = 100
        self._lock = threading.Lock()
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                body = json.loads(raw.decode("utf-8")) if raw else {}
                method = self.path.rsplit("/", 1)[-1]
                with parent._lock:
                    parent.calls.append((method, body))
                    if method == "sendMessage":
                        parent._next_message_id += 1
                        msg_id = parent._next_message_id
                        resp = {
                            "ok": True,
                            "result": {
                                "message_id": msg_id,
                                "chat": {"id": body["chat_id"]},
                                "text": body.get("text", ""),
                            },
                        }
                    else:
                        resp = {"ok": True, "result": True}
                encoded = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture()
def fake_telegram() -> FakeTelegramServer:
    server = FakeTelegramServer()
    try:
        yield server
    finally:
        server.stop()


def _make_stack(fake_telegram: FakeTelegramServer):
    config = TelegramConfig(
        bot_token="000000:TEST_ONLY_FAKE_TOKEN",
        webhook_secret="super-secret-webhook-token-123",
        allowed_chat_ids=frozenset({"9001"}),
        allowed_user_ids=frozenset({"42"}),
        api_base_url=fake_telegram.base_url,
    )
    adapter = TelegramChannelAdapter(config)
    now = datetime.now(timezone.utc)
    sample_video = VideoStatusContract(
        video_id=uuid4(),
        channel_id=uuid4(),
        channel_name="KestrelAtlas",
        kind="long_form",
        title="How Clockwork Lighthouses Kept Time in Fog",
        state="soaking",
        stage="Unlisted Soak",
        hold=None,
        hold_reason=None,
        privacy="unlisted",
        publish_slot_at=now + timedelta(hours=4),
        updated_at=now,
        cost_usd=2.18,
    )
    backend = InMemoryOpsBackend(videos=[sample_video])
    store = InMemoryOpsStore()
    service = OpsService(channel=adapter, backend=backend, store=store)
    app = FastAPI()
    app.include_router(create_telegram_router(service, config))
    client = TestClient(app)
    return config, adapter, backend, store, service, client


def test_telegram_adapter_satisfies_ops_channel_protocol(fake_telegram: FakeTelegramServer) -> None:
    _, adapter, _, _, _, _ = _make_stack(fake_telegram)
    assert isinstance(adapter, OpsChannel)
    adapter.close()


def test_webhook_rejects_missing_or_wrong_secret(fake_telegram: FakeTelegramServer) -> None:
    _, adapter, _, _, _, client = _make_stack(fake_telegram)
    payload = {
        "message": {
            "message_id": 1,
            "chat": {"id": 9001},
            "from": {"id": 42, "username": "gautam"},
            "text": "/status",
        }
    }
    assert client.post("/webhooks/telegram", json=payload).status_code == 401
    assert (
        client.post(
            "/webhooks/telegram",
            json=payload,
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
        ).status_code
        == 401
    )
    assert len(fake_telegram.calls) == 0
    adapter.close()


def test_webhook_blocks_unlisted_chat_id(fake_telegram: FakeTelegramServer) -> None:
    config, adapter, _, _, _, client = _make_stack(fake_telegram)
    payload = {
        "message": {
            "message_id": 2,
            "chat": {"id": 999999},
            "from": {"id": 42, "username": "intruder"},
            "text": "/status",
        }
    }
    resp = client.post(
        "/webhooks/telegram",
        json=payload,
        headers={"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret},
    )
    assert resp.status_code == 403
    assert len(fake_telegram.calls) == 0
    adapter.close()


def test_breaker_alert_inline_buttons_and_idempotent_tap(fake_telegram: FakeTelegramServer) -> None:
    config, adapter, backend, _, service, client = _make_stack(fake_telegram)
    alert = AlertContract(
        id=uuid4(),
        dedupe_key="hold-compass-claim",
        breaker="brand_safety_or_claim",
        channel_id=uuid4(),
        channel_name="KestrelAtlas",
        video_id=uuid4(),
        title="The Brass Compass That Never Points North",
        body="Claim notice email received during soak.",
        status="open",
        actions=[],
        created_at=datetime.now(timezone.utc),
        delivered_at=None,
    )
    sent = service.send_breaker_alert("9001", alert)
    assert sent.message_id == "101"

    method, body = fake_telegram.calls[-1]
    assert method == "sendMessage"
    assert "HOLD  KestrelAtlas" in body["text"]
    keyboard = body["reply_markup"]["inline_keyboard"]
    flat_buttons = [btn for row in keyboard for btn in row]
    labels = [b["text"] for b in flat_buttons]
    assert labels == ["Approve", "Retry", "Kill", "Pause channel"]
    for b in flat_buttons:
        assert len(b["callback_data"].encode("utf-8")) <= 64

    approve_token = flat_buttons[0]["callback_data"]
    tap_payload = {
        "callback_query": {
            "id": "cb-1",
            "from": {"id": 42, "username": "gautam"},
            "data": approve_token,
            "message": {"message_id": int(sent.message_id), "chat": {"id": 9001}},
        }
    }
    headers = {"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret}

    # First tap applies action and edits message
    r1 = client.post("/webhooks/telegram", json=tap_payload, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["status"] == "handled"
    assert len(backend.applied_actions) == 1
    assert backend.applied_actions[0][1] == "approve"
    assert any(m == "editMessageText" for m, _ in fake_telegram.calls)

    # Second tap with same token is harmless ("already_handled")
    r2 = client.post("/webhooks/telegram", json=tap_payload, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["status"] == "already_handled"
    assert len(backend.applied_actions) == 1
    last_method, last_body = fake_telegram.calls[-1]
    assert last_method == "answerCallbackQuery"
    assert "already handled" in last_body["text"].lower()

    # Tapping a sibling button (Retry) on the same already-actioned alert is also harmless
    retry_token = flat_buttons[1]["callback_data"]
    tap_payload["callback_query"]["data"] = retry_token
    r3 = client.post("/webhooks/telegram", json=tap_payload, headers=headers)
    assert r3.status_code == 200
    assert r3.json()["status"] == "already_handled"
    assert len(backend.applied_actions) == 1
    adapter.close()


def test_provenance_breaker_never_shows_approve_button(fake_telegram: FakeTelegramServer) -> None:
    _, adapter, _, _, service, _ = _make_stack(fake_telegram)
    alert = AlertContract(
        id=uuid4(),
        dedupe_key="hold-provenance-missing",
        breaker="provenance",
        channel_id=uuid4(),
        channel_name="KestrelAtlas",
        video_id=uuid4(),
        title="Missing Music Licence",
        body="Asset row revoked before render.",
        status="open",
        actions=[],
        created_at=datetime.now(timezone.utc),
        delivered_at=None,
    )
    service.send_breaker_alert("9001", alert)
    _, body = fake_telegram.calls[-1]
    labels = [b["text"] for row in body["reply_markup"]["inline_keyboard"] for b in row]
    assert "Approve" not in labels
    assert labels == ["Retry", "Kill"]
    adapter.close()


def test_kill_requires_confirmation_step(fake_telegram: FakeTelegramServer) -> None:
    config, adapter, backend, _, service, client = _make_stack(fake_telegram)
    alert = AlertContract(
        id=uuid4(),
        dedupe_key="hold-quality-floor",
        breaker="quality_floor",
        channel_id=uuid4(),
        channel_name="KestrelAtlas",
        video_id=uuid4(),
        title="Low Grip Draft",
        body="3 drafts below quality floor.",
        status="open",
        actions=[],
        created_at=datetime.now(timezone.utc),
        delivered_at=None,
    )
    sent = service.send_breaker_alert("9001", alert)
    _, body = fake_telegram.calls[-1]
    buttons = {b["text"]: b["callback_data"] for row in body["reply_markup"]["inline_keyboard"] for b in row}
    headers = {"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret}

    # Step 1: tap Kill -> asks confirmation, does not execute kill yet
    r1 = client.post(
        "/webhooks/telegram",
        headers=headers,
        json={
            "callback_query": {
                "id": "cb-kill-1",
                "from": {"id": 42, "username": "gautam"},
                "data": buttons["Kill"],
                "message": {"message_id": int(sent.message_id), "chat": {"id": 9001}},
            }
        },
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "confirm_required"
    assert len(backend.applied_actions) == 0

    edit_method, edit_body = fake_telegram.calls[-1]
    assert edit_method == "editMessageText"
    confirm_buttons = {
        b["text"]: b["callback_data"]
        for row in edit_body["reply_markup"]["inline_keyboard"]
        for b in row
    }
    assert "Confirm Kill" in confirm_buttons

    # Step 2: tap Confirm Kill -> executes kill once
    r2 = client.post(
        "/webhooks/telegram",
        headers=headers,
        json={
            "callback_query": {
                "id": "cb-kill-2",
                "from": {"id": 42, "username": "gautam"},
                "data": confirm_buttons["Confirm Kill"],
                "message": {"message_id": int(sent.message_id), "chat": {"id": 9001}},
            }
        },
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "handled"
    assert len(backend.applied_actions) == 1
    assert backend.applied_actions[0][1] == "kill"
    adapter.close()


def test_expired_token_is_rejected(fake_telegram: FakeTelegramServer) -> None:
    _, adapter, backend, store, service, _ = _make_stack(fake_telegram)
    issued_at = datetime.now(timezone.utc) - timedelta(hours=73)
    rec = store.issue_token(alert_id="alert-old", action="retry", ttl_hours=72, now=issued_at)
    parsed = adapter.parse_action(
        {
            "callback_query": {
                "id": "cb-exp",
                "from": {"id": 42, "username": "gautam"},
                "data": rec.token,
                "message": {"message_id": 101, "chat": {"id": 9001}},
            }
        }
    )
    res = service.handle_action(parsed)
    assert res["status"] == "expired"
    assert len(backend.applied_actions) == 0
    adapter.close()


def test_all_slash_commands_and_undo(fake_telegram: FakeTelegramServer) -> None:
    config, adapter, backend, _, _, client = _make_stack(fake_telegram)
    headers = {"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret}

    def send_cmd(text: str) -> tuple[dict[str, Any], dict[str, Any]]:
        resp = client.post(
            "/webhooks/telegram",
            headers=headers,
            json={
                "message": {
                    "message_id": 10,
                    "chat": {"id": 9001},
                    "from": {"id": 42, "username": "gautam"},
                    "text": text,
                }
            },
        )
        assert resp.status_code == 200
        _, sent_body = fake_telegram.calls[-1]
        return resp.json(), sent_body

    # /status
    res, msg = send_cmd("/status")
    assert res["command"] == "/status"
    assert "Factory: RUNNING" in msg["text"]
    assert "Open alerts:" in msg["text"]
    assert "How Clockwork Lighthouses Kept Time in Fog" in msg["text"]

    # /pause <channel> + Undo button
    res, msg = send_cmd("/pause KestrelAtlas")
    assert res["command"] == "/pause"
    assert backend.channels["KestrelAtlas"] == "paused"
    undo_token = msg["reply_markup"]["inline_keyboard"][0][0]["callback_data"]

    # Tap Undo -> resumes channel
    undo_resp = client.post(
        "/webhooks/telegram",
        headers=headers,
        json={
            "callback_query": {
                "id": "cb-undo",
                "from": {"id": 42, "username": "gautam"},
                "data": undo_token,
                "message": {"message_id": 102, "chat": {"id": 9001}},
            }
        },
    )
    assert undo_resp.status_code == 200
    assert backend.channels["KestrelAtlas"] == "full_autopilot"

    # /resume <channel>
    res, msg = send_cmd("/resume CinderWorkshop")
    assert res["command"] == "/resume"
    assert backend.channels["CinderWorkshop"] == "full_autopilot"

    # /budget
    res, msg = send_cmd("/budget")
    assert res["command"] == "/budget"
    assert "$3.42 / $15.00" in msg["text"]
    assert "$48.75 / $250.00" in msg["text"]
    assert "How Clockwork Lighthouses Kept Time in Fog" in msg["text"]

    # /digest (must never say copyright check "passed")
    res, msg = send_cmd("/digest")
    assert res["command"] == "/digest"
    assert "Daily Digest" in msg["text"]
    assert "No adverse signal detected" in msg["text"]
    assert "copyright check passed" not in msg["text"].lower()
    assert len(msg["reply_markup"]["inline_keyboard"]) == 1
    adapter.close()
