"""The worker process: `python -m contentos.pipeline.run`.

It can be killed at any moment. Each step commits its own progress, so a restart repeats only the work
that had not finished: a model call that returned, a voiced scene, a rendered scene and the bytes
YouTube already holds are all kept.

After a failure the worker backs off (30s, 2m, …) by setting ``lease_expires_at``; ``claim_video``
skips the video until then. Use ``--force-restart`` to claim immediately instead of waiting:

  python -m contentos.pipeline.run --force-restart                    # all non-held videos
  python -m contentos.pipeline.run --force-restart <video-id>         # one video (Retry if held)
  python -m contentos.pipeline.run --force-restart <video-id> --once  # one step, then exit
"""
from __future__ import annotations

import argparse
import importlib.util
import logging
import os
import signal
import socket
import threading
import time
from collections.abc import Callable

from contentos import db
from contentos.media.tts import FakeLocalTTS, ProportionalTimestamper
from contentos.media.whisperx_align import WhisperXAligner
from contentos.ops.outbox import AlertOutboxWorker
from contentos.ops.postgres_backend import PostgresOpsBackend
from contentos.ops.postgres_store import PostgresOpsStore
from contentos.ops.service import OpsService
from contentos.ops.telegram import TelegramChannelAdapter, TelegramConfig
from contentos.pipeline.elevenlabs import ElevenLabsTTS
from contentos.pipeline.handlers import Pipeline
from contentos.pipeline.machine import Worker, force_restart, force_revoice, release_day_cap_holds, wake_backoff
from contentos.pipeline.production import Production
from contentos.router.factory import build_router
from contentos.storage import object_store_from_env

log = logging.getLogger("contentos.pipeline")


def alerts_from_env(url: str) -> AlertOutboxWorker | None:
    """Telegram delivery of holds and notices, when a bot and a chat are configured."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    chats = [c.strip() for c in os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if c.strip()]
    if not (token and secret and chats):
        log.warning("Telegram is not configured; alerts show on the home screen only")
        return None
    channel = TelegramChannelAdapter(TelegramConfig(
        bot_token=token, webhook_secret=secret, allowed_chat_ids=frozenset(chats),
        api_base_url=os.environ.get("TELEGRAM_API_BASE_URL", "https://api.telegram.org")))
    service = OpsService(channel=channel, backend=PostgresOpsBackend(url), store=PostgresOpsStore(url))
    return AlertOutboxWorker(url, service, chats[0])


def _only_one(conn, worker_id: str) -> None:
    """Held by the connection for the life of the process, so two workers can never share a name."""
    deadline = time.monotonic() + 30  # a killed worker's connection takes a moment to close
    while not conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS ok",
                           (f"contentos.worker:{worker_id}",)).fetchone()["ok"]:
        if time.monotonic() > deadline:
            raise SystemExit(f"a worker called {worker_id} is already running")
        time.sleep(0.5)


def serve(url: str, worker_id: str, handlers: dict, router_for: Callable, stop: threading.Event,
          poll_s: float = 2.0, ttl: str = "10 minutes", *, once: bool = False) -> None:
    with db.connect(url) as guard, db.connect(url) as conn:
        _only_one(guard, worker_id)
        # Leases this name still holds belong to a run that died; nobody else can be working on them.
        conn.execute("UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE lease_owner = %s",
                     (worker_id,))
        worker = Worker(conn, worker_id, handlers, router_for(conn), ttl=ttl, heartbeat_url=url)
        alerts = alerts_from_env(url)
        if alerts:
            alerts.start()
        try:
            while not stop.is_set():
                release_day_cap_holds(conn)
                outcome = worker.run_once()
                if outcome is None:
                    if once:
                        break
                    stop.wait(poll_s)
                else:
                    log.info("step finished: %s", outcome)
                    if once:
                        break
        finally:
            if alerts:
                alerts.stop()


def voice_from_env():
    """The narration provider and the aligner. The placeholder voice can never reach real YouTube."""
    choice = os.environ.get("CONTENTOS_TTS", "placeholder")
    if choice == "elevenlabs":
        tts = ElevenLabsTTS.from_env()
    elif choice == "placeholder":
        tts = FakeLocalTTS()
        log.warning("voice is the offline placeholder (flite): videos will stop at pre-flight")
    else:
        raise SystemExit(f"CONTENTOS_TTS must be 'placeholder' or 'elevenlabs', not {choice!r}")
    default = "whisperx" if choice == "elevenlabs" else "proportional"
    aligner = os.environ.get("CONTENTOS_ALIGNER", default)
    if aligner == "whisperx":
        if not importlib.util.find_spec("whisperx"):
            raise SystemExit("the whisperx aligner needs `pip install -e .[align]`")
        return tts, WhisperXAligner()
    if aligner != "proportional" or choice == "elevenlabs":
        raise SystemExit("real narration needs CONTENTOS_ALIGNER=whisperx")
    return tts, ProportionalTimestamper()


def handlers_from_env() -> dict:
    tts, aligner = voice_from_env()
    uploader = None
    if os.environ.get("CONTENTOS_YT_CLIENT_SECRETS"):
        from contentos.youtube import Settings, Uploader

        uploader = Uploader(Settings.from_env())
    store = object_store_from_env()
    production = Production(tts, aligner, youtube=uploader.settings.endpoints if uploader else None,
                            store=store)
    handlers = {**Pipeline(store=store).handlers(), **production.handlers()}
    if uploader:
        handlers |= uploader.handlers()
    else:
        log.warning("CONTENTOS_YT_CLIENT_SECRETS is not set; finished videos wait in `uploading`")
    return handlers


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Request URLs carry tokens (Telegram puts the bot token in the path).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(prog="python -m contentos.pipeline.run")
    parser.add_argument(
        "--force-restart", "--force-next-checkpoint", nargs="?", const="", metavar="VIDEO_ID",
        help="clear claim backoff (all videos, or one id: Retry if held, then wake)",
    )
    parser.add_argument("--once", action="store_true", help="run at most one claim/step, then exit")
    parser.add_argument(
        "--revoice", metavar="VIDEO_ID",
        help="send a video back to voicing (set CONTENTOS_TTS=elevenlabs first), then start the worker",
    )
    args = parser.parse_args(argv)
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    url = db.database_url()
    db.migrate(url)
    with db.connect(url) as conn:
        if args.revoice:
            force_revoice(conn, args.revoice)
            log.info("revoice: video %s is back at voicing; start worker with CONTENTOS_TTS=elevenlabs", args.revoice)
        if args.force_restart is not None:
            if args.force_restart == "":
                n = wake_backoff(conn)
                log.info("force-restart: cleared backoff on %s video(s) (held videos unchanged)", n)
            else:
                force_restart(conn, args.force_restart)
                log.info("force-restart: video %s ready to claim", args.force_restart)
    worker_id = os.environ.get("CONTENTOS_WORKER_ID") or f"worker@{socket.gethostname()}"
    serve(url, worker_id, handlers_from_env(), build_router, stop, once=args.once)


if __name__ == "__main__":
    main()
