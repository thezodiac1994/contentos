"""A video driven through the real state machine up to `uploading`, with real files and a ledger."""
import hashlib
import json
import sys
import uuid
from datetime import timedelta
from pathlib import Path

from contentos.db import connect
from contentos.pipeline.machine import Advance, Worker
from contentos.youtube.api import OAuthClient
from contentos.youtube.upload import CHUNK_UNIT, Settings, Uploader
from contentos.youtube.vault import Vault
from tests.pipeline import seed

from .fake_youtube import endpoints_at

KEY = bytes(range(32))
CLIENT = OAuthClient("client-id", "client-secret")


def settings(url, objects: Path, **kw) -> Settings:
    return Settings(Vault(KEY), CLIENT, endpoints_at(url), object_dir=objects,
                    **{"chunk_bytes": CHUNK_UNIT, "gap": timedelta(0), **kw})


def store(objects: Path, name: str, data: bytes) -> tuple[str, str]:
    objects.mkdir(parents=True, exist_ok=True)
    (objects / name).write_bytes(data)
    return name, hashlib.sha256(data).hexdigest()


def add_asset(conn, video_id, role, source="code_rendered", key=None, sha=None, ai=False, photoreal=False, link=True):
    sha = sha or hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    asset = conn.execute(
        "INSERT INTO asset_provenance (source_type, title, object_key, sha256, attribution_text, generator_ref, "
        "license_url, ai_provider, ai_model, is_photorealistic, status, verified_by, verified_at) "
        "VALUES (%s,%s,%s,%s,'synthetic','test@Fake','https://example.invalid/terms',%s,%s,%s,'verified','test',now()) "
        "RETURNING id",
        (source, f"{role} {sha[:6]}", key or f"synthetic/{sha}", sha, "fake-ai" if ai else None,
         "fake-model" if ai else None, photoreal)).fetchone()["id"]
    if link:
        conn.execute("INSERT INTO video_assets (video_id, asset_id, role) VALUES (%s,%s,%s)", (video_id, asset, role))
    return asset


def ready_video(conn, fake, objects: Path, key="synthetic:1", kind="long_form", voice_ai=True,
                size=3 * CHUNK_UNIT + 1234, youtube_channel=None, refresh_token=None):
    """A channel connected to the fake, and one video waiting in `uploading`."""
    video_id = seed.seed_video(conn, key, kind)
    router, _ = seed.fake_router(conn)
    master = (hashlib.sha256(key.encode()).digest() * (size // 32 + 1))[:size]
    name, sha = store(objects, f"{video_id}.mp4", master)

    def preflight(ctx):
        seed.preflight(ctx)
        return Advance("uploading", {"master_sha256": sha, "master_object_key": name, "description": "Synthetic."})

    worker = Worker(conn, "seed", {**seed.HANDLERS, "preflight": preflight}, router)
    for _ in range(20):
        if state(conn, video_id)["state"] == "uploading":
            break
        worker.run_once()
    assert state(conn, video_id)["state"] == "uploading"

    add_asset(conn, video_id, "voice", "original_ai_generated" if voice_ai else "code_rendered", ai=voice_ai)
    png = b"\x89PNG\r\n\x1a\n" + key.encode()
    thumb_name, thumb_sha = store(objects, f"{video_id}.png", png)
    thumb = add_asset(conn, video_id, "thumbnail", key=thumb_name, sha=thumb_sha, link=False)
    conn.execute("UPDATE packaging_variants SET thumbnail_asset_id = %s WHERE video_id = %s AND is_selected",
                 (thumb, video_id))

    youtube_channel = youtube_channel or f"UC{uuid.uuid4().hex[:22]}"
    token = refresh_token or fake.add_channel(youtube_channel)
    channel_id = state(conn, video_id)["channel_id"]
    conn.execute("UPDATE channels SET youtube_channel_id = %s, autopilot_consent_at = now() WHERE id = %s",
                 (youtube_channel, channel_id))
    vault = Vault(KEY)
    conn.execute(
        "INSERT INTO oauth_credentials (channel_id, google_account, refresh_token_enc, key_id, scopes) "
        "VALUES (%s,%s,%s,%s,'{}')",
        (channel_id, f"{key}@example.invalid", vault.seal(token, f"refresh:{channel_id}"), vault.key_id))
    return video_id


def state(conn, video_id) -> dict:
    return conn.execute("SELECT * FROM videos WHERE id = %s", (video_id,)).fetchone()


def attempts(conn, video_id) -> list[dict]:
    return conn.execute("SELECT * FROM upload_attempts WHERE video_id = %s ORDER BY attempt_no", (video_id,)).fetchall()


def step(conn, config: Settings) -> str | None:
    """One worker turn, after letting every wait and backoff run out."""
    conn.execute("UPDATE videos SET lease_expires_at = now() - interval '1 second' WHERE lease_expires_at IS NOT NULL")
    return Worker(conn, "uploader", Uploader(config).handlers()).run_once()


def drive(conn, config: Settings, video_id, until="soaking", turns=20) -> dict:
    for _ in range(turns):
        video = state(conn, video_id)
        if video["state"] == until or video["hold"]:
            break
        step(conn, config)
    return state(conn, video_id)


if __name__ == "__main__":      # a worker process for the kill test: URL OBJECTS DATABASE_URL
    url, objects, database = sys.argv[1:]
    with connect(database) as c:
        print(json.dumps(Worker(c, "doomed", Uploader(settings(url, Path(objects))).handlers()).run_once()))
