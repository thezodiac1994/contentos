"""The whole pipeline on this machine with fake AI, a fake voice and the fake YouTube server.

Everything real that can run without accounts does: PostgreSQL, the worker process, the linter, FFmpeg,
Remotion, the asset ledger and the uploader. `python -m tests.e2e.sample` and the acceptance tests use this.
"""
from __future__ import annotations

import base64
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from psycopg.types.json import Jsonb

from contentos.db import ROOT, connect
from contentos.youtube.vault import Vault
from tests.youtube.fake_youtube import FakeYouTube

FIXTURE = json.loads((Path(__file__).with_name("fixture.json")).read_text())
TOKEN_KEY = bytes(range(32))  # test key; the real one lives in CONTENTOS_TOKEN_KEY_FILE
YOUTUBE_CHANNEL = "UCquillbySynthetic000001"


def seed(conn, fake: FakeYouTube) -> str:
    """The fictional channel, show and topic, and one long-form video in the queue."""
    bible, topic = FIXTURE["show_bible"], FIXTURE["topic"]
    token = fake.add_channel(YOUTUBE_CHANNEL)
    with conn.transaction():
        channel = conn.execute(
            "INSERT INTO channels (brand_name, track, youtube_channel_id, autopilot_consent_at, max_uploads_per_day) "
            "VALUES (%s,'niche',%s,now(),2) RETURNING id", (bible["show"]["name"], YOUTUBE_CHANNEL)).fetchone()["id"]
        vault = Vault(TOKEN_KEY)
        conn.execute(
            "INSERT INTO oauth_credentials (channel_id, google_account, refresh_token_enc, key_id, scopes) "
            "VALUES (%s,'synthetic@example.invalid',%s,%s,'{}')",
            (channel, vault.seal(token, f"refresh:{channel}"), vault.key_id))
        book = conn.execute("INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id", (channel,)).fetchone()
        version = conn.execute(
            "INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by) VALUES (%s,1,%s,'e2e') "
            "RETURNING id", (book["id"], Jsonb(bible))).fetchone()["id"]
        series = conn.execute("INSERT INTO series (channel_id, name, premise) VALUES (%s,'Sample','synthetic') "
                              "RETURNING id", (channel,)).fetchone()["id"]
        topic_id = conn.execute(
            "INSERT INTO topics (channel_id, headline, dedupe_hash, sources) VALUES (%s,%s,'sample',%s) RETURNING id",
            (channel, topic["headline"], Jsonb(topic["sources"]))).fetchone()["id"]
        return str(conn.execute(
            "INSERT INTO videos (idempotency_key, channel_id, topic_id, series_id, show_bible_version_id, kind) "
            "VALUES ('sample:1',%s,%s,%s,%s,'long_form') RETURNING id", (channel, topic_id, series, version)
        ).fetchone()["id"])


class Factory:
    """One database, one object folder, one fake YouTube and a worker process that can be killed."""

    def __init__(self, url: str, work: Path, telegram_url: str | None = None):
        self.url, self.work, self.objects = url, work, work / "objects"
        work.mkdir(parents=True, exist_ok=True)
        self.fake = FakeYouTube()
        self.log = work / "worker.log"
        self.calls = work / "model_calls.jsonl"
        self.process: subprocess.Popen | None = None
        self.env = {**os.environ, "CONTENTOS_OBJECT_DIR": str(self.objects), "DATABASE_URL": url,
                    "CONTENTOS_GOLD_DIR": str(work / "gold"),
                    "CONTENTOS_TOKEN_KEY": base64.urlsafe_b64encode(TOKEN_KEY).decode()}
        for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN"):
            self.env.pop(name, None)
        if telegram_url:
            self.env |= {"TELEGRAM_BOT_TOKEN": "fake-token", "TELEGRAM_WEBHOOK_SECRET": "fake-secret",
                         "TELEGRAM_ALLOWED_CHAT_IDS": "7777", "TELEGRAM_API_BASE_URL": telegram_url}

    def start(self) -> None:
        with self.log.open("ab") as out:
            # Its own process group, so a kill takes the renderer and FFmpeg with it, like a server dying.
            self.process = subprocess.Popen(
                [sys.executable, "-m", "tests.e2e.worker", self.url, self.fake.url, str(self.calls)],
                cwd=ROOT, env=self.env, stdout=out, stderr=out, start_new_session=True)

    def kill(self) -> None:
        if self.process and self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait()
        self.process = None

    def close(self) -> None:
        self.kill()
        self.fake.close()

    def wait(self, condition, timeout_s: float = 900, every_s: float = 0.1, stop_on_hold: bool = True):
        """Until `condition(conn)` is truthy. Fails at once if the worker dies or a video is held."""
        deadline = time.monotonic() + timeout_s
        with connect(self.url) as conn:
            while time.monotonic() < deadline:
                if value := condition(conn):
                    return value
                if self.process and self.process.poll() is not None:
                    raise AssertionError(f"the worker exited:\n{self.log.read_text()[-4000:]}")
                held = conn.execute("SELECT kind::text, state::text, hold::text, hold_reason FROM videos "
                                    "WHERE hold IS NOT NULL").fetchall()
                if held and stop_on_hold:
                    raise AssertionError(f"held: {held}\n{self.log.read_text()[-4000:]}")
                time.sleep(every_s)
        raise AssertionError(f"timed out:\n{self.log.read_text()[-4000:]}")


def all_soaking(conn) -> bool:
    rows = conn.execute("SELECT state::text AS state FROM videos").fetchall()
    return len(rows) == 2 and all(r["state"] == "soaking" for r in rows)


def videos(conn) -> list[dict]:
    """The episode first, then the Short."""
    return conn.execute("SELECT * FROM videos ORDER BY (kind = 'derivative_short'), created_at").fetchall()
