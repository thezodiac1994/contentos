"""Real-PostgreSQL E2E tests for live API routes, auth guard, Telegram outbox (<60s), and restart-safe idempotency."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from contentos import db
from contentos.ops import (
    AlertOutboxWorker,
    OpsService,
    PostgresOpsBackend,
    PostgresOpsStore,
    TelegramChannelAdapter,
    TelegramConfig,
    create_telegram_router,
)
from contentos.ops.tests.test_telegram_adapter import FakeTelegramServer
from contentos.pipeline.critique import Verdict, position_of, record
from contentos.pipeline.machine import Advance, Worker
from contentos_api import app as api_module


def _advance_video_to_state(conn: psycopg.Connection, video_id, target_state: str, *, asset_id=None) -> None:
    """Walk a video through legal state_transitions in Postgres so guard_video() is respected."""
    # packaging -> packaging_critique -> scripting -> script_critique -> voicing -> mastering -> provenance_check
    ch_id = conn.execute("SELECT channel_id FROM videos WHERE id = %s", (video_id,)).fetchone()["channel_id"]
    if asset_id is None:
        sha = uuid4().hex + uuid4().hex
        asset_id = conn.execute(
            """
            INSERT INTO asset_provenance (source_type, title, license_url, attribution_text, sha256, object_key, status, verified_by, verified_at)
            VALUES ('youtube_audio_library', 'Synthetic Loop', 'https://example.invalid/lic', 'Synthetic test asset', %s, %s, 'verified', 'test', now())
            RETURNING id
            """,
            (sha, f"assets/{sha}.wav"),
        ).fetchone()["id"]

    conn.execute("UPDATE videos SET state = 'packaging' WHERE id = %s", (video_id,))
    conn.execute("UPDATE videos SET state = 'packaging_critique' WHERE id = %s", (video_id,))
    for idx in range(3):
        conn.execute(
            """
            INSERT INTO packaging_variants (video_id, revision, variant_no, concept, title, thumbnail_text, thumbnail_asset_id, width, height, is_selected)
            VALUES (%s, 1, %s, 'synthetic', %s, 'Title', %s, 1280, 720, %s)
            """,
            (video_id, idx + 1, f"Variant {idx + 1}", asset_id, idx == 0),
        )
    record(
        conn,
        video_id,
        position_of(1),
        [Verdict("packaging", 88, 75, True, []), Verdict("uniqueness", 88, 70, True, [])],
    )
    conn.execute("UPDATE videos SET state = 'scripting' WHERE id = %s", (video_id,))
    conn.execute("UPDATE videos SET state = 'script_critique' WHERE id = %s", (video_id,))
    scene_id = conn.execute(
        """
        INSERT INTO scenes (video_id, revision, scene_no, start_s, end_s, narration, composition_id, props)
        VALUES (%s, 1, 1, 0, 6, 'Opening line.', 'ColdOpen', '{}'::jsonb)
        RETURNING id
        """,
        (video_id,),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO video_assets (video_id, asset_id, scene_id, role) VALUES (%s, %s, %s, 'music')",
        (video_id, asset_id, scene_id),
    )
    record(
        conn,
        video_id,
        position_of(1),
        [
            Verdict("script", 85, 78, True, []),
            Verdict("hook_alignment", 85, 80, True, []),
            Verdict("originality", 85, 0, True, [], max_cosine=0.2),
            Verdict("naturalness", 85, 75, True, []),
            Verdict("grip", 85, 70, True, []),
        ],
    )
    conn.execute("UPDATE videos SET state = 'voicing' WHERE id = %s", (video_id,))
    conn.execute("UPDATE videos SET state = 'mastering' WHERE id = %s", (video_id,))
    conn.execute("UPDATE videos SET state = 'provenance_check' WHERE id = %s", (video_id,))
    if target_state == "provenance_check":
        return

    conn.execute("UPDATE videos SET state = 'rendering' WHERE id = %s", (video_id,))
    if target_state == "rendering":
        return

    conn.execute("UPDATE videos SET state = 'preflight', master_sha256 = %s WHERE id = %s", ("b" * 64, video_id))
    for gate in ("brand_safety", "preflight"):
        conn.execute(
            "INSERT INTO compliance_audits (video_id, gate, verdict, rule_version) VALUES (%s, %s, 'pass', 'v1')",
            (video_id, gate),
        )
    conn.execute("UPDATE videos SET state = 'uploading' WHERE id = %s", (video_id,))
    conn.execute(
        "UPDATE videos SET state = 'processing', privacy = 'unlisted', youtube_video_id = %s WHERE id = %s",
        (f"yt_{uuid4().hex[:8]}", video_id),
    )
    conn.execute(
        "UPDATE videos SET state = 'soaking', soak_until = now() + interval '12 hours' WHERE id = %s",
        (video_id,),
    )
    _ = ch_id


@pytest.fixture()
def pg_db_url():
    base = db.database_url()
    name = f"test_ops_{uuid4().hex[:8]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(base, dbname=name)
    db.migrate(url)
    try:
        yield url
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _seed_channel_and_bible(conn: psycopg.Connection, brand_name: str):
    ch_id = conn.execute(
        """
        INSERT INTO channels (brand_name, track, autopilot)
        VALUES (%s, 'niche', 'safe_launch_mode')
        RETURNING id
        """,
        (brand_name,),
    ).fetchone()["id"]
    sb_id = conn.execute(
        "INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id",
        (ch_id,),
    ).fetchone()["id"]
    bible_id = conn.execute(
        """
        INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by)
        VALUES (%s, 1, '{"voice_id":"v1","target_wpm":160,"palette":{},"typography":{},"motifs":[],"persona":"calm","music_stems":[],"visual_template":"clean"}'::jsonb, 'test')
        RETURNING id
        """,
        (sb_id,),
    ).fetchone()["id"]
    conn.execute("UPDATE show_bibles SET active_version_id = %s WHERE id = %s", (bible_id, sb_id))
    series_id = conn.execute(
        "INSERT INTO series (channel_id, name, premise) VALUES (%s, 'Flagship', 'Fictional explainers') RETURNING id",
        (ch_id,),
    ).fetchone()["id"]
    return ch_id, bible_id, series_id


def test_provenance_breaker_alerts_telegram_within_60s_and_retry_resumes_after_restart(
    pg_db_url: str,
) -> None:
    fake_tg = FakeTelegramServer()
    try:
        with db.connect(pg_db_url) as conn:
            ch_id, bible_id, series_id = _seed_channel_and_bible(conn, "KestrelAtlas")
            asset_id = conn.execute(
                """
                INSERT INTO asset_provenance (source_type, title, license_url, attribution_text, sha256, object_key, status, verified_by, verified_at)
                VALUES ('youtube_audio_library', 'Foghorn Stem', 'https://example.invalid/foghorn', 'Synthetic test asset', %s, 'assets/foghorn.wav', 'verified', 'test', now())
                RETURNING id
                """,
                ("c" * 64,),
            ).fetchone()["id"]
            video_id = conn.execute(
                """
                INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind, title)
                VALUES (%s, %s, %s, %s, 'long_form', 'Inside a Paper-Bridge Truss Test')
                RETURNING id
                """,
                (f"vid:{uuid4()}", ch_id, series_id, bible_id),
            ).fetchone()["id"]
            _advance_video_to_state(conn, video_id, "provenance_check", asset_id=asset_id)

        config = TelegramConfig(
            bot_token="000000:TEST_PG_TOKEN",
            webhook_secret="pg-webhook-secret-999",
            allowed_chat_ids=frozenset({"7777"}),
            allowed_user_ids=frozenset({"11"}),
            api_base_url=fake_tg.base_url,
        )
        adapter1 = TelegramChannelAdapter(config)
        store1 = PostgresOpsStore(pg_db_url)
        backend1 = PostgresOpsBackend(pg_db_url)
        service1 = OpsService(channel=adapter1, backend=backend1, store=store1)
        outbox = AlertOutboxWorker(pg_db_url, service1, "7777", poll_interval_s=0.1)
        outbox.start()

        try:
            # Trip Breaker 1 (provenance) by revoking the verified licence row.
            t0 = time.monotonic()
            with db.connect(pg_db_url) as conn:
                conn.execute(
                    "UPDATE asset_provenance SET status = 'revoked' WHERE id = %s",
                    (asset_id,),
                )

            # Wait for the alert to arrive on the fake Telegram server (must be < 60s).
            deadline = t0 + 60.0
            while time.monotonic() < deadline:
                if any(m == "sendMessage" for m, _ in fake_tg.calls):
                    break
                time.sleep(0.05)
            elapsed = time.monotonic() - t0
            assert elapsed < 60.0, f"Alert took {elapsed:.2f}s (>60s)"
        finally:
            outbox.stop()
            adapter1.close()

        send_calls = [(m, b) for m, b in fake_tg.calls if m == "sendMessage"]
        assert len(send_calls) == 1
        sent_body = send_calls[0][1]
        assert "HOLD  KestrelAtlas" in sent_body["text"]
        assert "Inside a Paper-Bridge Truss Test" in sent_body["text"]
        buttons = {
            btn["text"]: btn["callback_data"]
            for row in sent_body["reply_markup"]["inline_keyboard"]
            for btn in row
        }
        assert "Approve" not in buttons
        assert set(buttons.keys()) == {"Retry", "Kill"}

        # Fix the licence row in Postgres.
        with db.connect(pg_db_url) as conn:
            conn.execute(
                "UPDATE asset_provenance SET status = 'verified' WHERE id = %s",
                (asset_id,),
            )

        # Simulate a full process restart: brand new adapter, store, backend, service, and FastAPI app!
        adapter2 = TelegramChannelAdapter(config)
        store2 = PostgresOpsStore(pg_db_url)
        backend2 = PostgresOpsBackend(pg_db_url)
        service2 = OpsService(channel=adapter2, backend=backend2, store=store2)
        app2 = FastAPI()
        app2.include_router(create_telegram_router(service2, config))
        client2 = TestClient(app2)

        tap_payload = {
            "callback_query": {
                "id": "cb-pg-retry-1",
                "from": {"id": 11, "username": "owner"},
                "data": buttons["Retry"],
                "message": {"message_id": 101, "chat": {"id": 7777}},
            }
        }
        headers = {"X-Telegram-Bot-Api-Secret-Token": config.webhook_secret}
        r1 = client2.post("/webhooks/telegram", json=tap_payload, headers=headers)
        assert r1.status_code == 200
        assert r1.json()["status"] == "handled"

        # Now Worker.run_once() resumes the job and moves provenance_check -> rendering!
        with db.connect(pg_db_url) as conn:
            row = conn.execute("SELECT state, hold FROM videos WHERE id = %s", (video_id,)).fetchone()
            assert row["hold"] is None
            assert row["state"] == "provenance_check"
            worker = Worker(
                conn,
                "worker-test-1",
                {"provenance_check": lambda ctx: Advance("rendering")},
            )
            moved = worker.run_once()
            assert moved == "rendering"
            row2 = conn.execute("SELECT state, hold FROM videos WHERE id = %s", (video_id,)).fetchone()
            assert row2["state"] == "rendering"
            assert row2["hold"] is None

        # Simulate a THIRD restart and replay the exact same Retry tap -> must be harmless!
        adapter2.close()
        adapter3 = TelegramChannelAdapter(config)
        service3 = OpsService(
            channel=adapter3,
            backend=PostgresOpsBackend(pg_db_url),
            store=PostgresOpsStore(pg_db_url),
        )
        app3 = FastAPI()
        app3.include_router(create_telegram_router(service3, config))
        client3 = TestClient(app3)
        r2 = client3.post("/webhooks/telegram", json=tap_payload, headers=headers)
        assert r2.status_code == 200
        assert r2.json()["status"] == "already_handled"
        adapter3.close()
    finally:
        fake_tg.stop()


def test_live_api_auth_no_contradiction_and_actions(pg_db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", pg_db_url)

    with db.connect(pg_db_url) as conn:
        ch1, b1, s1 = _seed_channel_and_bible(conn, "KestrelAtlas")
        ch2, b2, s2 = _seed_channel_and_bible(conn, "CinderWorkshop")

        conn.execute("UPDATE spend_caps SET cap_usd = 15.0 WHERE period = 'day' AND channel_id IS NULL")
        conn.execute("UPDATE spend_caps SET cap_usd = 250.0 WHERE period = 'month' AND channel_id IS NULL")
        conn.execute(
            "INSERT INTO owner_mail_events (channel_id, message_id, category, dkim_pass, subject, received_at) "
            "VALUES (%s, 'probe-1', 'heartbeat', true, 'Daily heartbeat', now())",
            (ch1,),
        )

        # Video A: clean soaking video -> should show "No adverse signal detected"
        clean_vid = conn.execute(
            """
            INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind, title, master_object_key, duration_s)
            VALUES (%s, %s, %s, %s, 'long_form', 'How Clockwork Lighthouses Kept Time in Fog', '/demo/lighthouse-episode.mp4', 614)
            RETURNING id
            """,
            (f"vid:{uuid4()}", ch1, s1, b1),
        ).fetchone()["id"]
        _advance_video_to_state(conn, clean_vid, "soaking")

        # Video B: held by adverse claim email -> MUST NOT show "No adverse signal detected"!
        held_vid = conn.execute(
            """
            INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind, title, duration_s)
            VALUES (%s, %s, %s, %s, 'long_form', 'The Brass Compass That Never Points North', 580)
            RETURNING id
            """,
            (f"vid:{uuid4()}", ch2, s2, b2),
        ).fetchone()["id"]
        _advance_video_to_state(conn, held_vid, "soaking")
        conn.execute(
            """
            INSERT INTO soak_checks (video_id, signal, result, dedupe_key)
            VALUES (%s, 'claim_email', 'adverse', 'claim-compass-1')
            """,
            (held_vid,),
        )

        # Spend entry (reserve first, then settle per guard_spend())
        conn.execute(
            """
            INSERT INTO token_ledger (idempotency_key, video_id, channel_id, tier, provider, model, step, reserved_usd, status, price_version)
            VALUES ('k1', %s, %s, 'tier2', 'anthropic', 'sonnet', 'script', 2.50, 'reserved', '2026-12')
            """,
            (clean_vid, ch1),
        )
        conn.execute(
            "UPDATE token_ledger SET status = 'settled', actual_usd = 2.18 WHERE idempotency_key = 'k1'"
        )

        # RSI mutation
        mut_id = conn.execute(
            """
            INSERT INTO rsi_mutations (channel_id, scope, param_path, old_value, new_value, numeric_new, min_bound, max_bound, status, metrics_before, applied_at)
            VALUES (%s, 'micro', 'pacing.target_wpm', '"158 WPM"'::jsonb, '"166 WPM"'::jsonb, 166, 140, 180, 'applied', '{"reason":"Higher 30s retention"}'::jsonb, now())
            RETURNING id
            """,
            (ch1,),
        ).fetchone()["id"]

    # 1. Auth guard: with CONTENTOS_CLI_TOKEN set, unauthenticated requests to /api/v1/home are refused (401)
    monkeypatch.setenv("CONTENTOS_CLI_TOKEN", "secret-api-token-xyz")
    monkeypatch.delenv("CONTENTOS_API_TOKEN", raising=False)
    client = TestClient(api_module.app, base_url="http://127.0.0.1:8000")

    assert client.get("/api/v1/home").status_code == 401
    assert client.get("/api/v1/home", headers={"Authorization": "Bearer wrong"}).status_code == 401

    # Valid bearer token succeeds
    auth_headers = {"Authorization": "Bearer secret-api-token-xyz"}
    home_resp = client.get("/api/v1/home", headers=auth_headers)
    assert home_resp.status_code == 200
    home = home_resp.json()
    assert home["mode"] == "live"
    assert home["heartbeat"]["status"] == "running"
    assert home["heartbeat"]["mail_path_alive"] is True
    assert home["spend"]["day_spent_usd"] == pytest.approx(2.18)

    # Verify NO contradiction between held video and "No adverse signal detected"
    by_id = {v["video_id"]: v for v in home["todays_videos"]}
    assert by_id[str(clean_vid)]["soak_signal_label"] == "No adverse signal detected"
    assert by_id[str(clean_vid)]["hold"] is None
    assert by_id[str(held_vid)]["hold"] == "brand_safety_or_claim"
    assert by_id[str(held_vid)]["soak_signal_label"] is None

    # 2. Apply breaker action via /api/v1/alerts/{id}/actions and verify repeat is harmless
    claim_alert = next(b for b in home["breakers"] if b["video_id"] == str(held_vid))
    approve_act = next(a for a in claim_alert["actions"] if a["action"] == "approve")

    r_act1 = client.post(
        f"/api/v1/alerts/{claim_alert['id']}/actions",
        headers=auth_headers,
        json={"action": "approve", "token": approve_act["token"]},
    )
    assert r_act1.status_code == 200
    assert r_act1.json()["status"] == "handled"

    r_act2 = client.post(
        f"/api/v1/alerts/{claim_alert['id']}/actions",
        headers=auth_headers,
        json={"action": "approve", "token": approve_act["token"]},
    )
    assert r_act2.status_code == 200
    assert r_act2.json()["status"] == "already_handled"

    # 3. Undo RSI mutation
    r_undo = client.post(f"/api/v1/mutations/{mut_id}/undo", headers=auth_headers)
    assert r_undo.status_code == 200
    assert r_undo.json()["status"] == "handled"
    assert r_undo.json()["data"]["rsi_mutations"][0]["status"] == "rolled_back"

    # 4. Toggle factory pause/resume
    r_pause = client.post("/api/v1/factory/toggle", headers=auth_headers)
    assert r_pause.status_code == 200
    assert r_pause.json()["heartbeat"]["status"] == "paused"

    r_resume = client.post("/api/v1/factory/toggle", headers=auth_headers)
    assert r_resume.status_code == 200
    assert r_resume.json()["heartbeat"]["status"] == "running"

    # 5. Without a passkey session or CLI token, every live /api/v1/* route refuses with 401 (even on loopback)
    monkeypatch.delenv("LABEL_TOKEN", raising=False)
    evil_client = TestClient(api_module.app, base_url="http://evil.example", client=("127.0.0.1", 50000))
    assert evil_client.get("/api/v1/home").status_code == 401
    remote_client = TestClient(api_module.app, base_url="http://127.0.0.1:8000", client=("198.51.100.9", 50000))
    assert remote_client.get("/api/v1/home").status_code == 401

    loopback_client = TestClient(api_module.app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    assert loopback_client.get("/api/v1/home").status_code == 401

    # 6. Labelling page still works untouched on loopback
    lbl_resp = loopback_client.get("/label")
    assert lbl_resp.status_code == 200
    assert "Label examples" in lbl_resp.text
