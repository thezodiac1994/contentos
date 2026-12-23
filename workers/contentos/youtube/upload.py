"""The `uploading` and `processing` states.

Exactly one video per row, whatever crashes:
- the attempt, its marker tag and its session URL are committed before the bytes they describe are sent;
- a resume always asks the session first;
- if the session is gone and the last byte was never sent, no video can exist, so a new session is safe;
- if the last byte was sent, the channel's uploads are searched, and when the video is not found the job
  is held for a person. It is never uploaded again automatically.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import psycopg
from psycopg.types.json import Jsonb

from contentos.db import ROOT
from contentos.pipeline.machine import Advance, Context, Defer, Hold, TransientError, renew
from contentos.pipeline.voices import is_fake_youtube, stand_in_voices
from contentos.router.router import digest
from contentos.storage import LocalObjectStore, ObjectStore, object_store_from_env

from .api import ApiError, AuthRequired, Channel, Endpoints, OAuthClient, QuotaExhausted, send
from .vault import Vault

log = logging.getLogger("contentos.youtube")

CHUNK_UNIT = 256 * 1024
MAX_UPLOAD_ATTEMPTS = 5
THUMBNAIL_MAX_BYTES = 50 * 1024 * 1024
PARTS = "snippet,status,paidProductPlacementDetails"


@dataclass
class Settings:
    vault: Vault
    client: OAuthClient
    endpoints: Endpoints = field(default_factory=Endpoints)
    object_dir: Path = field(default_factory=lambda: Path(
        os.environ.get("CONTENTOS_OBJECT_DIR") or ROOT / "data" / "objects"))
    chunk_bytes: int = 32 * CHUNK_UNIT
    gap: timedelta = timedelta(minutes=30)
    http: object = send
    store: ObjectStore | None = None  # where masters are; the local object directory unless given

    def __post_init__(self):
        if self.chunk_bytes <= 0 or self.chunk_bytes % CHUNK_UNIT:
            raise ValueError("chunk_bytes must be a multiple of 256 KiB")
        self.store = self.store or LocalObjectStore(self.object_dir)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(Vault.from_env(), OAuthClient.from_env(), store=object_store_from_env(),
                   gap=timedelta(minutes=float(os.environ.get("CONTENTOS_UPLOAD_GAP_MINUTES", "30"))))

    def channel(self, conn, channel_id) -> Channel:
        return Channel(conn, channel_id, self.endpoints, self.vault, self.client, self.http)


def next_pacific_midnight(conn) -> datetime:
    return conn.execute(
        "SELECT (date_trunc('day', now() AT TIME ZONE 'America/Los_Angeles') + interval '1 day 5 minutes') "
        "AT TIME ZONE 'America/Los_Angeles' AS t").fetchone()["t"]


@contextmanager
def waits(ctx: Context):
    """Turns conditions that clear by themselves (or with a reconnect) into a wait rather than a breaker."""
    try:
        yield
    except AuthRequired as e:
        raise Defer(timedelta(minutes=15), f"reconnect needed: {e}")
    except QuotaExhausted as e:
        raise Defer(next_pacific_midnight(ctx.conn), str(e))
    except ApiError as e:
        raise Hold("quality_floor", str(e))
    except psycopg.Error as e:
        if e.sqlstate == "CO007":
            raise Defer(timedelta(hours=1), e.diag.message_primary)
        raise


def checked_file(path: Path | None, sha256: str, what: str) -> Path:
    """The file must be the one the ledger and the gates approved."""
    if path is None or not path.is_file():
        raise Hold("quality_floor", f"{what} file is missing")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
            raise Hold("provenance", f"{what} file does not match its recorded hash")
    return path


def stored_file(settings: Settings, key: str | None) -> Path | None:
    """A master from the object store, as a local file."""
    if not key:
        return None
    try:
        return settings.store.local_path(key, settings.object_dir / "cache")
    except (FileNotFoundError, ValueError):
        return None


def object_file(settings: Settings, key: str | None) -> Path | None:
    """A file the worker keeps beside itself, such as a thumbnail."""
    path = (settings.object_dir / (key or "")).resolve()
    return path if key and path.is_relative_to(settings.object_dir.resolve()) else None


def assert_publishable(ctx: Context, endpoints: Endpoints) -> None:
    """Raises CO002 (the worker holds for provenance) or CO007 (all channels frozen)."""
    ctx.conn.execute("SELECT assert_provenance(%s), assert_no_incident()", (ctx.video["id"],))
    roles = {r["role"] for r in ctx.conn.execute(
        "SELECT DISTINCT role FROM video_assets WHERE video_id = %s", (ctx.video["id"],))}
    if missing := {"visual", "voice"} - roles:
        raise Hold("provenance", f"the asset ledger has no {' or '.join(sorted(missing))} row")
    if not is_fake_youtube(endpoints) and (stand_ins := stand_in_voices(ctx.conn, ctx.video["id"])):
        raise Hold("provenance", f"the narration is a placeholder voice ({', '.join(stand_ins)}); "
                                 "it must not be uploaded")
    if ctx.conn.execute("SELECT hold FROM videos WHERE id = %s", (ctx.video["id"],)).fetchone()["hold"]:
        raise Defer(timedelta(0), "held")


def synthetic_media(conn, video_id) -> bool:
    """Spec section 2: AI voice, AI music or a photorealistic AI visual."""
    return conn.execute(
        "SELECT EXISTS (SELECT 1 FROM video_assets va JOIN asset_provenance a ON a.id = va.asset_id "
        "WHERE va.video_id = %s AND (a.source_type = 'original_ai_generated' OR a.ai_provider IS NOT NULL) "
        "AND (va.role IN ('voice','music') OR (va.role <> 'thumbnail' AND a.is_photorealistic))) AS s",
        (video_id,)).fetchone()["s"]


class Uploader:
    def __init__(self, settings: Settings):
        self.settings = settings

    def handlers(self) -> dict:
        return {"uploading": self.uploading, "processing": self.processing}

    # -- uploading ---------------------------------------------------------------------------------

    def uploading(self, ctx: Context) -> Advance:
        with waits(ctx), self._exclusive(ctx):
            video = self._video(ctx)
            if not video["youtube_video_id"]:
                self._upload(ctx, video)
            return Advance("processing")

    @contextmanager
    def _exclusive(self, ctx: Context):
        """Held by the connection, so a dead worker releases it and a stalled one keeps others out."""
        key = f"youtube:upload:{ctx.video['id']}"
        if not ctx.conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS ok", (key,)).fetchone()["ok"]:
            raise Defer(timedelta(minutes=2), "another worker is uploading this video")
        try:
            yield
        finally:
            if not ctx.conn.closed:
                ctx.conn.execute("SELECT pg_advisory_unlock(hashtext(%s))", (key,))

    def _video(self, ctx: Context) -> dict:
        return ctx.conn.execute(
            "SELECT v.*, c.youtube_channel_id, c.max_uploads_per_day, c.autopilot_consent_at FROM videos v "
            "JOIN channels c ON c.id = v.channel_id WHERE v.id = %s", (ctx.video["id"],)).fetchone()

    def _upload(self, ctx: Context, video: dict) -> None:
        attempt = ctx.conn.execute(
            "SELECT * FROM upload_attempts WHERE video_id = %s AND status <> 'abandoned'", (video["id"],)).fetchone()
        if attempt and attempt["youtube_video_id"]:
            self._record(ctx, attempt, attempt["response_echo"] or {})
            return
        if not video["youtube_channel_id"] or not video["autopilot_consent_at"]:
            raise Defer(timedelta(hours=1), "the channel is not connected")
        assert_publishable(ctx, self.settings.endpoints)
        path = checked_file(stored_file(self.settings, video["master_object_key"]), video["master_sha256"],
                            "master video")
        channel = self.settings.channel(ctx.conn, video["channel_id"])

        for _ in range(MAX_UPLOAD_ATTEMPTS):
            if attempt and attempt["file_sha256"] != video["master_sha256"]:
                if attempt["final_chunk_sent_at"]:
                    self._reconcile(ctx, channel, attempt, "the master file changed after it was sent")
                    return
                self._abandon(ctx, attempt, "the master file changed before the last byte was sent")
                attempt = None
            attempt = attempt or self._new_attempt(ctx, video, path)
            if attempt["session_uri_enc"] is None:
                self._open_session(ctx, channel, video, attempt)
                attempt = self._reload(ctx, attempt)
            uri = self.settings.vault.open(attempt["session_uri_enc"], f"session:{attempt['id']}")
            if self._transfer(ctx, channel, attempt, uri, path):
                return
            attempt = None
        raise Hold("quality_floor", "upload sessions kept failing before the last byte")

    def _reload(self, ctx, attempt) -> dict:
        return ctx.conn.execute("SELECT * FROM upload_attempts WHERE id = %s", (attempt["id"],)).fetchone()

    def _new_attempt(self, ctx: Context, video: dict, path: Path) -> dict:
        count = ctx.conn.execute("SELECT count(*) AS n FROM upload_attempts WHERE video_id = %s",
                                 (video["id"],)).fetchone()["n"]
        title = (video["title"] or "").strip()
        description = video["description"] or ""
        if not title or len(description.encode()) > 5000 or any(c in title + description for c in "<>"):
            raise Hold("quality_floor", "title or description is not acceptable to YouTube")
        if video["brand_partner_channel_id"]:
            raise Hold("quality_floor", "brand partner linking is not supported yet")
        synthetic = synthetic_media(ctx.conn, video["id"])
        marker = f"cos-{uuid.uuid4().hex[:20]}"
        body = {
            "snippet": {"title": title, "description": description, "tags": [marker], "categoryId": "27"},
            "status": {"privacyStatus": "unlisted", "containsSyntheticMedia": synthetic,
                       "selfDeclaredMadeForKids": False, "embeddable": True, "license": "youtube"},
            "paidProductPlacementDetails": {"hasPaidProductPlacement": video["has_paid_placement"]},
        }
        with ctx.conn.transaction():
            ctx.conn.execute("UPDATE videos SET contains_synthetic_media = %s WHERE id = %s", (synthetic, video["id"]))
            return ctx.conn.execute(
                "INSERT INTO upload_attempts (video_id, attempt_no, marker_tag, request_body, file_sha256, file_bytes) "
                "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
                (video["id"], count + 1, marker, Jsonb(body), video["master_sha256"], path.stat().st_size)).fetchone()

    def _take_slot(self, ctx: Context, video: dict, attempt: dict) -> None:
        """Channel limit, daily pace and the gap between uploads, decided under one lock."""
        with ctx.conn.transaction():
            ctx.conn.execute("SELECT pg_advisory_xact_lock(hashtext('youtube:stagger'))")
            blocked = ctx.conn.execute(
                "SELECT blocked_until FROM youtube_upload_blocks WHERE channel_id = %s AND blocked_until > now()",
                (video["channel_id"],)).fetchone()
            today = ctx.conn.execute(
                "SELECT count(DISTINCT a.video_id) AS n FROM upload_attempts a JOIN videos v ON v.id = a.video_id "
                "WHERE v.channel_id = %s AND v.id <> %s AND a.status <> 'abandoned' "
                "AND (a.session_opened_at AT TIME ZONE 'America/Los_Angeles')::date = "
                "(now() AT TIME ZONE 'America/Los_Angeles')::date", (video["channel_id"], video["id"])).fetchone()["n"]
            last = ctx.conn.execute(
                "SELECT max(session_opened_at) + %s AS free_at, max(session_opened_at) + %s > now() AS busy "
                "FROM upload_attempts WHERE video_id <> %s",
                (self.settings.gap, self.settings.gap, video["id"])).fetchone()
            if not blocked and today < video["max_uploads_per_day"] and not last["busy"]:
                ctx.conn.execute("UPDATE upload_attempts SET session_opened_at = now() WHERE id = %s", (attempt["id"],))
                return
        if blocked:
            raise Defer(blocked["blocked_until"], "the channel reached YouTube's upload limit")
        if today >= video["max_uploads_per_day"]:
            raise Defer(next_pacific_midnight(ctx.conn), "the channel's uploads for today are used")
        raise Defer(last["free_at"], "staggering uploads")

    def _open_session(self, ctx: Context, channel: Channel, video: dict, attempt: dict) -> None:
        mine = channel.get("channels", "channels.list", video["id"], part="id", mine="true")["items"]
        if [c["id"] for c in mine] != [video["youtube_channel_id"]]:
            raise Hold("quality_floor", "the stored authorization belongs to a different YouTube channel")
        self._take_slot(ctx, video, attempt)
        query = urlencode({"uploadType": "resumable", "part": PARTS})
        reply = channel.request(
            "POST", f"{self.settings.endpoints.upload}/videos?{query}",
            {"Content-Type": "application/json; charset=UTF-8", "Slug": f"{attempt['marker_tag']}.mp4",
             "X-Upload-Content-Length": str(attempt["file_bytes"]), "X-Upload-Content-Type": "video/mp4"},
            json.dumps(attempt["request_body"]).encode(), quota="videos.insert", video_id=video["id"])
        if reply.status != 200:
            ctx.conn.execute("UPDATE upload_attempts SET session_opened_at = NULL WHERE id = %s", (attempt["id"],))
            if reply.reason == "uploadLimitExceeded":
                self._limit_reached(ctx, video["channel_id"])
            raise ApiError(reply.status, reply.reason)
        uri = reply.headers.get("location", "")
        expected, got = urlsplit(self.settings.endpoints.upload), urlsplit(uri)
        if (got.scheme, got.netloc) != (expected.scheme, expected.netloc):
            raise TransientError("the upload session URL is not on YouTube's upload host")
        ctx.conn.execute(
            "UPDATE upload_attempts SET session_uri_enc = %s, status = 'session_open' WHERE id = %s",
            (self.settings.vault.seal(uri, f"session:{attempt['id']}"), attempt["id"]))

    def _limit_reached(self, ctx: Context, channel_id):
        row = ctx.conn.execute(
            "INSERT INTO youtube_upload_blocks (channel_id, blocked_until, reason) "
            "VALUES (%s, now() + interval '24 hours', 'uploadLimitExceeded') ON CONFLICT (channel_id) DO UPDATE "
            "SET blocked_until = EXCLUDED.blocked_until RETURNING blocked_until", (channel_id,)).fetchone()
        raise Defer(row["blocked_until"], "the channel reached YouTube's upload limit")

    def _transfer(self, ctx: Context, channel: Channel, attempt: dict, uri: str, path: Path) -> bool:
        """Finish the session. False means the attempt was abandoned and a new one is safe."""
        size = attempt["file_bytes"]
        reply = channel.request("PUT", uri, {"Content-Range": f"bytes */{size}"})
        stalled = 0
        with path.open("rb") as f:
            while True:
                if reply.status in (200, 201):
                    self._record(ctx, attempt, reply.json())
                    return True
                if reply.status != 308:
                    return self._session_failed(ctx, channel, attempt, reply)
                received = reply.headers.get("range")
                offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
                end = min(offset + self.settings.chunk_bytes, size)
                if offset >= size:
                    raise TransientError("YouTube has every byte but has not answered yet")
                renew(ctx.conn, ctx.video["id"], ctx.worker, ctx.ttl)
                assert_publishable(ctx, self.settings.endpoints)
                if end == size:
                    ctx.conn.execute("UPDATE upload_attempts SET final_chunk_sent_at = now() "
                                     "WHERE id = %s AND status = 'session_open'", (attempt["id"],))
                    attempt = self._reload(ctx, attempt)
                f.seek(offset)
                reply = channel.request(
                    "PUT", uri, {"Content-Range": f"bytes {offset}-{end - 1}/{size}", "Content-Type": "video/mp4"},
                    f.read(end - offset))
                if reply.status == 308:
                    stalled = 0 if reply.headers.get("range") != received else stalled + 1
                    if stalled >= 3:
                        raise TransientError("the upload is not making progress")

    def _session_failed(self, ctx: Context, channel: Channel, attempt: dict, reply) -> bool:
        why = "the upload session expired" if reply.status in (404, 410) else f"{reply.status} {reply.reason}"
        limit = reply.reason == "uploadLimitExceeded"
        if attempt["final_chunk_sent_at"] and not limit:
            self._reconcile(ctx, channel, attempt, why)
            return True
        # Either the last byte never left, or YouTube explicitly refused the upload.
        if limit and attempt["final_chunk_sent_at"] and (found := self._find(ctx, channel, attempt))[0]:
            self._adopt(ctx, attempt, found[0])
            return True
        self._abandon(ctx, attempt, why)
        if limit:
            self._limit_reached(ctx, ctx.video["channel_id"])
        if reply.status not in (404, 410):
            raise Hold("quality_floor", f"YouTube refused the upload: {why}")
        return False

    def _find(self, ctx: Context, channel: Channel, attempt: dict) -> tuple[dict | None, dict]:
        """The uploaded video carrying this attempt's marker, plus what was seen."""
        since = (attempt["created_at"] - timedelta(days=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ids = channel.recent_uploads(since, ctx.video["id"])
        items = [v for i in range(0, len(ids), 50)
                 for v in channel.videos(ids[i:i + 50], "snippet,status,fileDetails", ctx.video["id"])]
        tagged = [v for v in items if attempt["marker_tag"] in v["snippet"].get("tags", [])]
        size = str(attempt["file_bytes"])
        lookalikes = [v["id"] for v in items if v.get("fileDetails", {}).get("fileSize") == size
                      or v.get("fileDetails", {}).get("fileName") == f"{attempt['marker_tag']}.mp4"]
        evidence = {"uploads_checked": len(ids), "marker_matches": [v["id"] for v in tagged],
                    "file_matches": lookalikes}
        return (tagged[0] if len(tagged) == 1 else None), evidence

    def _reconcile(self, ctx: Context, channel: Channel, attempt: dict, why: str) -> None:
        found, evidence = self._find(ctx, channel, attempt)
        evidence["why"] = why
        ctx.conn.execute("UPDATE upload_attempts SET reconcile_evidence = %s WHERE id = %s",
                         (Jsonb(evidence), attempt["id"]))
        if found:
            self._adopt(ctx, attempt, found)
            return
        raise Hold("quality_floor",
             f"Upload state unclear ({why}). Marker {attempt['marker_tag']}; checked {evidence['uploads_checked']} "
             f"uploads, {len(evidence['marker_matches'])} marker and {len(evidence['file_matches'])} file matches. "
             "Check Studio, then run `python -m contentos.youtube resolve`. It will not be uploaded again by itself.")

    def _adopt(self, ctx: Context, attempt: dict, item: dict) -> None:
        self._record(ctx, attempt, {"id": item["id"], "status": item["status"]})

    def _abandon(self, ctx: Context, attempt: dict, why: str) -> None:
        ctx.conn.execute(
            "UPDATE upload_attempts SET status = 'abandoned', reconcile_evidence = %s WHERE id = %s",
            (Jsonb({"why": why, "last_byte_sent": attempt["final_chunk_sent_at"] is not None}), attempt["id"]))

    def _record(self, ctx: Context, attempt: dict, echo: dict) -> None:
        youtube_id = echo.get("id") or attempt["youtube_video_id"]
        if not youtube_id:
            raise TransientError("YouTube reported success without a video ID")
        privacy = echo.get("status", {}).get("privacyStatus")
        with ctx.conn.transaction():
            ctx.conn.execute(
                "UPDATE upload_attempts SET status = 'uploaded', youtube_video_id = %s, response_echo = %s "
                "WHERE id = %s", (youtube_id, Jsonb(echo), attempt["id"]))
            if privacy == "unlisted":
                ctx.conn.execute("UPDATE videos SET youtube_video_id = %s, privacy = 'unlisted' WHERE id = %s",
                                 (youtube_id, attempt["video_id"]))
        if privacy != "unlisted":
            raise Hold("quality_floor", f"YouTube video {youtube_id} is {privacy or 'of unknown privacy'}, "
                                       "not unlisted; check it in Studio")
        log.info("video %s uploaded as %s (unlisted)", attempt["video_id"], youtube_id)

    # -- processing --------------------------------------------------------------------------------

    def processing(self, ctx: Context) -> Advance:
        with waits(ctx):
            video = self._video(ctx)
            channel = self.settings.channel(ctx.conn, video["channel_id"])
            youtube_id = video["youtube_video_id"]
            items = channel.videos([youtube_id], "status,processingDetails", video["id"])
            if not items:
                self._rejected(ctx, youtube_id, {"why": "the video is no longer on the channel"})
            status = items[0]["status"]
            processing = items[0].get("processingDetails", {}).get("processingStatus")
            if (status.get("uploadStatus") in ("rejected", "failed", "deleted") or status.get("privacyStatus") != "unlisted"
                    or processing in ("failed", "terminated")):
                self._rejected(ctx, youtube_id, items[0])
            if processing != "succeeded":
                uploaded = ctx.conn.execute(
                    "SELECT now() - final_chunk_sent_at > interval '24 hours' AS stuck FROM upload_attempts "
                    "WHERE video_id = %s AND status = 'uploaded'", (video["id"],)).fetchone()
                if uploaded and uploaded["stuck"]:
                    raise Hold("quality_floor", "YouTube has not finished processing after 24 hours")
                raise Defer(timedelta(minutes=2), "YouTube is still processing")
            self._thumbnail(ctx, channel, youtube_id)
            soak = ctx.conn.execute(
                "SELECT now() + make_interval(mins => (soak_hours * 60)::int) AS t FROM channels WHERE id = %s",
                (video["channel_id"],)).fetchone()["t"]
            return Advance("soaking", {"soak_until": soak})

    def _rejected(self, ctx: Context, youtube_id: str, raw: dict):
        # The trip_on_adverse trigger sets the brand_safety_or_claim hold.
        ctx.conn.execute(
            "INSERT INTO soak_checks (video_id, signal, result, dedupe_key, raw) "
            "VALUES (%s,'api_status','adverse',%s,%s) ON CONFLICT (dedupe_key) DO NOTHING",
            (ctx.video["id"], f"processing:{youtube_id}", Jsonb(raw)))
        raise Defer(timedelta(hours=1), "YouTube rejected or removed the video")

    def _thumbnail(self, ctx: Context, channel: Channel, youtube_id: str) -> None:
        """Set once per (video, image). Long videos and Shorts alike, only after processing."""
        asset = ctx.conn.execute(
            "SELECT a.object_key, a.sha256 FROM packaging_variants p JOIN asset_provenance a "
            "ON a.id = p.thumbnail_asset_id WHERE p.video_id = %s AND p.is_selected", (ctx.video["id"],)).fetchone()
        if not asset:
            raise Hold("quality_floor", "no thumbnail is selected")
        key = (ctx.video["id"], digest([youtube_id, asset["sha256"]]))
        if ctx.conn.execute("SELECT 1 FROM job_steps WHERE video_id = %s AND step = 'youtube_thumbnail' "
                            "AND input_hash = %s AND status = 'succeeded'", key).fetchone():
            return
        ctx.conn.execute("SELECT assert_provenance(%s)", (ctx.video["id"],))
        path = checked_file(stored_file(self.settings, asset["object_key"]), asset["sha256"], "thumbnail")
        data = path.read_bytes()
        kind = ("image/png" if data.startswith(b"\x89PNG") else
                "image/jpeg" if data.startswith(b"\xff\xd8\xff") else None)
        if not kind or len(data) > THUMBNAIL_MAX_BYTES:
            raise Hold("quality_floor", "the thumbnail must be a PNG or JPEG of at most 50 MB")
        query = urlencode({"videoId": youtube_id, "uploadType": "media"})
        reply = channel.request("POST", f"{self.settings.endpoints.upload}/thumbnails/set?{query}",
                                {"Content-Type": kind}, data, quota="thumbnails.set", video_id=ctx.video["id"])
        if reply.status == 429:
            raise Defer(timedelta(hours=1), "too many thumbnails recently")
        if reply.status == 403:
            raise Hold("quality_floor", "YouTube refused the thumbnail; is the channel phone-verified?")
        if reply.status != 200:
            raise ApiError(reply.status, reply.reason)
        ctx.conn.execute(
            "INSERT INTO job_steps (video_id, step, input_hash, status, output, finished_at) "
            "VALUES (%s,'youtube_thumbnail',%s,'succeeded','{}',now()) ON CONFLICT (video_id, step, input_hash) "
            "DO UPDATE SET status = 'succeeded', output = '{}'", key)
