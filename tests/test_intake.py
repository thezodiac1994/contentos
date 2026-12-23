"""Tests for channel (structural confirmation), topic, and video intake via API and CLI."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from contentos import db
from contentos.intake.__main__ import main as intake_cli_main
from contentos_api.app import app

SAMPLE_BIBLE = {
    "schema_version": 1,
    "show": {
        "id": "deep-ocean-files",
        "name": "Deep Ocean Files",
        "description": "Engineering explainers on deep-sea vehicles and sonar.",
        "is_placeholder": False,
    },
    "voice_id": "en_US-lessac-medium",
    "target_wpm": 150,
    "palette": {
        "background": "#07131E",
        "surface": "#0E2233",
        "text": "#F1F5F9",
        "muted": "#94A3B8",
        "accent": "#38BDF8",
        "accent_alt": "#F59E0B",
    },
    "typography": {
        "headline_family": "Inter",
        "body_family": "Inter",
        "headline_min_px": 104,
        "body_min_px": 50,
    },
    "motifs": {
        "intro": "Depth gauge sweep",
        "transition": "Sonar ring pulse",
        "outro": "Source citation card",
    },
    "persona": {
        "point_of_view": "Measured marine engineer citing primary reports",
        "banned_phrases": ["smash that like button"],
    },
    "music_stems": [{"id": "abyss-bed", "title": "Abyss Bed", "role": "bed"}],
    "visual_template": {
        "style": "blueprint",
        "composition_weights": {"ColdOpen": 1, "DiagramBuild": 3, "Outro": 1},
        "safe_margin_pct": 8,
        "max_words_on_screen": 8,
    },
    "rsi_bounds": {
        "target_wpm": {"min": 130, "max": 170},
        "cut_interval_s": {"min": 3.5, "max": 5.5},
    },
}


@pytest.fixture()
def temp_db(monkeypatch):
    db_name = f"contentos_intake_{uuid.uuid4().hex[:10]}"
    admin_url = "postgresql:///postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_name}"')
    url = f"postgresql:///{db_name}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("CONTENTOS_CLI_TOKEN", "intake-cli-secret")
    monkeypatch.setenv("CONTENTOS_SIGNING_SECRET", "intake-sign-secret")
    db.migrate(url)
    try:
        yield url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')


def test_intake_api_requires_structural_confirmation_and_queues_video(temp_db):
    client = TestClient(app)
    headers = {"Authorization": "Bearer intake-cli-secret"}

    # 1. Attempting to add channel without confirmation is refused
    unconfirmed = client.post(
        "/api/v1/intake/channels",
        headers=headers,
        json={"show_bible": SAMPLE_BIBLE, "track": "niche", "confirmed": False},
    )
    assert unconfirmed.status_code == 400

    # 2. Attempting with confirmed=True but without a valid prepare token is refused
    no_token = client.post(
        "/api/v1/intake/channels",
        headers=headers,
        json={"show_bible": SAMPLE_BIBLE, "track": "niche", "confirmed": True},
    )
    assert no_token.status_code == 400

    # 3. Prepare returns structural summary + confirmation token
    prep = client.post(
        "/api/v1/intake/channels/prepare",
        headers=headers,
        json={"show_bible": SAMPLE_BIBLE, "track": "niche"},
    )
    assert prep.status_code == 200, prep.text
    token = prep.json()["confirmation_token"]
    assert prep.json()["summary"]["show_id"] == "deep-ocean-files"

    # 4. Confirm creates channel (paused), series, and Show Bible v1
    created = client.post(
        "/api/v1/intake/channels",
        headers=headers,
        json={
            "show_bible": SAMPLE_BIBLE,
            "track": "niche",
            "confirmed": True,
            "confirmation_token": token,
        },
    )
    assert created.status_code == 200, created.text
    ch = created.json()["channel"]
    assert ch["autopilot"] == "paused"
    assert ch["show_bible_version"] == 1

    # 5. Add topic with source links
    topic_resp = client.post(
        "/api/v1/intake/topics",
        headers=headers,
        json={
            "channel_id": ch["channel_id"],
            "headline": "How Trieste survived 10,916 meters",
            "sources": [
                {"title": "NOAA Archive", "url": "https://oceanexplorer.noaa.gov/history/trieste"},
            ],
        },
    )
    assert topic_resp.status_code == 200, topic_resp.text
    topic = topic_resp.json()["topic"]

    # 6. Queue video
    vid_resp = client.post(
        "/api/v1/intake/videos",
        headers=headers,
        json={
            "channel_id": ch["channel_id"],
            "topic_id": topic["topic_id"],
            "kind": "long_form",
        },
    )
    assert vid_resp.status_code == 200, vid_resp.text
    vid = vid_resp.json()["video"]
    assert vid["state"] == "queued"
    assert vid["title"] == "How Trieste survived 10,916 meters"


def test_intake_cli_structural_confirmation_and_queue(temp_db, tmp_path: Path, capsys):
    bible_path = tmp_path / "show_bible.json"
    bible_path.write_text(json.dumps(SAMPLE_BIBLE), encoding="utf-8")

    # Without --confirm -> exits 2 and refuses
    rc_refused = intake_cli_main(
        ["add-channel", "--bible", str(bible_path), "--track", "niche"]
    )
    assert rc_refused == 2
    capsys.readouterr()

    # With --confirm -> creates channel
    rc_ok = intake_cli_main(
        ["add-channel", "--bible", str(bible_path), "--track", "niche", "--confirm"]
    )
    assert rc_ok == 0
    ch_out = json.loads(capsys.readouterr().out)
    assert ch_out["show_id"] == "deep-ocean-files"

    # Add topic
    rc_top = intake_cli_main(
        [
            "add-topic",
            "--channel",
            "Deep Ocean Files",
            "--headline",
            "Why titanium spheres beat steel hulls",
            "--source",
            "WHOI|https://www.whoi.edu/alvin",
        ]
    )
    assert rc_top == 0
    top_out = json.loads(capsys.readouterr().out)

    # Queue video
    rc_vid = intake_cli_main(
        [
            "queue-video",
            "--channel",
            "Deep Ocean Files",
            "--topic-id",
            top_out["topic_id"],
            "--kind",
            "trending_short",
        ]
    )
    assert rc_vid == 0
    vid_out = json.loads(capsys.readouterr().out)
    assert vid_out["state"] == "queued"
    assert vid_out["kind"] == "trending_short"


def test_single_channel_resume_and_pause_without_affecting_other_channels(temp_db):
    client = TestClient(app)
    headers = {"Authorization": "Bearer intake-cli-secret"}

    bible2 = json.loads(json.dumps(SAMPLE_BIBLE))
    bible2["show"]["id"] = "polar-drift"
    bible2["show"]["name"] = "Polar Drift"

    ch_ids = []
    for bible in (SAMPLE_BIBLE, bible2):
        prep = client.post(
            "/api/v1/intake/channels/prepare",
            headers=headers,
            json={"show_bible": bible, "track": "niche"},
        )
        assert prep.status_code == 200
        created = client.post(
            "/api/v1/intake/channels",
            headers=headers,
            json={
                "show_bible": bible,
                "track": "niche",
                "confirmed": True,
                "confirmation_token": prep.json()["confirmation_token"],
            },
        )
        assert created.status_code == 200
        ch_ids.append(created.json()["channel"]["channel_id"])

    # Resume ONLY channel 1; channel 2 stays paused
    res = client.post(
        f"/api/v1/channels/{ch_ids[0]}/autopilot",
        headers=headers,
        json={"action": "resume"},
    )
    assert res.status_code == 200, res.text
    channels_by_id = {c["channel_id"]: c for c in res.json()["data"]["channels"]}
    assert channels_by_id[ch_ids[0]]["autopilot"] == "safe_launch_mode"
    assert channels_by_id[ch_ids[1]]["autopilot"] == "paused"

    # Pause channel 1 back again
    paused = client.post(
        f"/api/v1/channels/{ch_ids[0]}/autopilot",
        headers=headers,
        json={"action": "pause"},
    )
    assert paused.status_code == 200
    channels_by_id2 = {c["channel_id"]: c for c in paused.json()["data"]["channels"]}
    assert channels_by_id2[ch_ids[0]]["autopilot"] == "paused"

