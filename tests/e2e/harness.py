"""The whole pipeline on this machine with fake AI, a fake voice and the fake YouTube server.

Everything real that can run without accounts does: PostgreSQL, the worker process, the linter, FFmpeg,
Remotion, the asset ledger and the uploader. `python -m tests.e2e.sample` and the acceptance tests use this.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from contentos.db import ROOT, connect
from contentos.youtube.api import OAuthClient
from contentos.youtube.connect import connect_channel
from contentos.youtube.vault import Vault
from tests.youtube.fake_youtube import FakeYouTube

FIXTURE = json.loads((Path(__file__).with_name("fixture.json")).read_text())
TOKEN_KEY = bytes(range(32))  # test key; the real one lives in CONTENTOS_TOKEN_KEY_FILE
YOUTUBE_CHANNEL = "UCquillbySynthetic000001"
CLI_TOKEN = "synthetic-e2e-cli-token"


def seed(factory: "Factory") -> str:
    """The fictional channel through the intake commands a person would run: add the channel, add the topic,
    queue the video. Then connect it to the fake YouTube and resume the factory. Returns the video ID.
    """
    bible, topic = FIXTURE["show_bible"], FIXTURE["topic"]
    name = bible["show"]["name"]
    path = factory.work / "show_bible.json"
    path.write_text(json.dumps(bible))
    factory.intake("add-channel", "--bible", str(path), "--confirm")
    sources = [arg for s in topic["sources"]
               for arg in ("--source", f"{s['title']}|{s['url']}|{s.get('excerpt', '')}")]
    added = factory.intake("add-topic", "--channel", name, "--headline", topic["headline"], *sources)
    queued = factory.intake("queue-video", "--channel", name, "--topic-id", added["topic_id"])

    with connect(factory.url) as conn:
        connect_channel(conn, name, "synthetic@example.invalid", Vault(TOKEN_KEY),
                        OAuthClient("client-id", "client-secret"), factory.fake.endpoints,
                        confirm=lambda question: True, get_code=_consent(factory.fake, YOUTUBE_CHANNEL))
        # For this synthetic channel only, so the episode and its Short both upload in one run.
        conn.execute("UPDATE channels SET max_uploads_per_day = 2 WHERE brand_name = %s", (name,))
    # Intake creates channels paused; this is the factory switch on the home screen.
    factory.api("POST", "/api/v1/factory/toggle").raise_for_status()
    return queued["video_id"]


def _consent(fake: FakeYouTube, channel_id: str):
    """Plays the person in the browser: approves and returns to the loopback redirect."""
    def get_code(auth_url, state):
        redirect = "http://127.0.0.1:9999"
        fake.challenge = parse_qs(urlsplit(auth_url(redirect)).query)["code_challenge"][0]
        fake.add_channel(channel_id)
        fake.codes["e2e-code"] = channel_id
        return "e2e-code", redirect
    return get_code


class Factory:
    """One database, one object folder, one fake YouTube and a worker process that can be killed."""

    def __init__(self, url: str, work: Path, telegram_url: str | None = None):
        self.url, self.work, self.objects = url, work, work / "objects"
        work.mkdir(parents=True, exist_ok=True)
        self.fake = FakeYouTube()
        self.log = work / "worker.log"
        self.calls = work / "model_calls.jsonl"
        self.process: subprocess.Popen | None = None
        self.server: subprocess.Popen | None = None
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.api_url = f"http://127.0.0.1:{self.port}"
        self.env = {**os.environ, "CONTENTOS_OBJECT_DIR": str(self.objects), "DATABASE_URL": url,
                    "CONTENTOS_GOLD_DIR": str(work / "gold"), "CONTENTOS_CLI_TOKEN": CLI_TOKEN,
                    "CONTENTOS_SIGNING_SECRET": "synthetic-e2e-signing-secret", "HOST": "127.0.0.1",
                    "PORT": str(self.port), "CONTENTOS_S3_ENDPOINT": "",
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

    def intake(self, *args: str) -> dict:
        done = subprocess.run([sys.executable, "-m", "contentos.intake", *args], cwd=ROOT, env=self.env,
                              capture_output=True, text=True)
        if done.returncode:
            raise AssertionError(f"intake {args[0]} failed: {done.stderr}")
        return json.loads(done.stdout)

    def api(self, method: str, path: str) -> httpx.Response:
        """One request to a real API process, signed in with the command-line token."""
        if self.server is None:
            with (self.work / "api.log").open("ab") as out:
                self.server = subprocess.Popen([sys.executable, "-m", "contentos_api"], cwd=ROOT, env=self.env,
                                               stdout=out, stderr=out)
            deadline = time.monotonic() + 30
            while True:
                try:
                    httpx.get(f"{self.api_url}/healthz", timeout=2).raise_for_status()
                    break
                except httpx.HTTPError:
                    if self.server.poll() is not None or time.monotonic() > deadline:
                        raise AssertionError((self.work / "api.log").read_text()[-4000:])
                    time.sleep(0.2)
        return httpx.request(method, self.api_url + path, headers={"Authorization": f"Bearer {CLI_TOKEN}"}, timeout=30)

    def signed_link(self, video_id) -> str:
        reply = self.api("GET", f"/api/v1/videos/{video_id}/preview-url")
        reply.raise_for_status()
        return self.api_url + reply.json()["url"]

    def play(self, video_id, save: Path) -> dict:
        """Play the finished video the way a phone gets it: a signed link, no credential on the request."""
        link = self.signed_link(video_id)
        reply = httpx.get(link, timeout=60)
        reply.raise_for_status()
        save.write_bytes(reply.content)
        part = httpx.get(link, headers={"Range": "bytes=0-1023"}, timeout=30)
        # Decodes every frame over HTTP; any damage or refused range request fails here.
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", link, "-f", "null", "-"], check=True,
                       capture_output=True)
        return {"content_type": reply.headers["content-type"], "bytes": len(reply.content),
                "sha256": hashlib.sha256(reply.content).hexdigest(), "range_status": part.status_code,
                "tampered_status": httpx.get(link[:-4] + ("0000" if link[-4:] != "0000" else "1111")).status_code,
                "unsigned_status": httpx.get(link.split("&sig=")[0]).status_code, "decoded": True}

    def close(self) -> None:
        self.kill()
        if self.server:
            self.server.kill()
            self.server.wait()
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
