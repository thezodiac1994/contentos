"""Channel creation (structural, explicitly confirmed), topic intake, and video queueing."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlparse

from jsonschema import Draft202012Validator

from contentos import db
from contentos.db import ROOT
from contentos.signing import signing_secret as secret_bytes

SCHEMA_PATH = ROOT / "packages" / "contracts" / "schemas" / "show_bible.schema.json"
VALID_VIDEO_KINDS = ("long_form", "derivative_short", "trending_short")
VALID_TRACKS = ("niche", "trends")
MAX_EXCERPT = 4000


class IntakeError(ValueError):
    """Raised on invalid intake input or missing structural confirmation."""


def _load_show_bible_validator() -> Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


_SHOW_BIBLE_VALIDATOR = _load_show_bible_validator()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _validate_sources(sources: list[dict[str, Any]]) -> list[dict[str, str]]:
    if not sources:
        raise IntakeError("At least one source link is required")
    cleaned: list[dict[str, str]] = []
    for item in sources:
        url = str(item.get("url", "")).strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise IntakeError(f"Invalid source URL (must be http/https): {url!r}")
        title = str(item.get("title", "")).strip() or parsed.netloc
        source = {"url": url, "title": title}
        # The passage a figure in the script is traced to; without it no number can cite this source.
        if excerpt := str(item.get("excerpt") or "").strip():
            if len(excerpt) > MAX_EXCERPT:
                raise IntakeError(f"A source excerpt is over {MAX_EXCERPT} characters")
            source["excerpt"] = excerpt
        cleaned.append(source)
    return cleaned


class IntakeService:
    """PostgreSQL-backed intake for channels (from show_bible.json), topics, and queued videos."""

    def __init__(self, *, db_url: str | None = None, signing_secret: str | None = None) -> None:
        self._db_url = db_url
        self._secret = signing_secret

    def _connect(self):
        return db.connect(self._db_url)

    def validate_show_bible(self, show_bible: dict[str, Any]) -> None:
        if not isinstance(show_bible, dict):
            raise IntakeError("show_bible must be a JSON object")
        errors = sorted(_SHOW_BIBLE_VALIDATOR.iter_errors(show_bible), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            loc = ".".join(str(p) for p in first.path) or "$"
            raise IntakeError(f"show_bible validation failed at {loc}: {first.message}")

    def _sign_channel_confirmation(self, show_bible: dict[str, Any], track: str, exp: int) -> str:
        payload = f"channel:{track}:{_canonical_json(show_bible)}:{exp}".encode("utf-8")
        digest = hmac.new(secret_bytes(self._secret), payload, hashlib.sha256).hexdigest()
        return f"{exp}.{digest}"

    def _verify_channel_confirmation(
        self, show_bible: dict[str, Any], track: str, token: str, now_ts: int | None = None
    ) -> None:
        if not token or "." not in token:
            raise IntakeError("Explicit structural confirmation token is required to add a channel")
        exp_str, sig = token.split(".", 1)
        try:
            exp = int(exp_str)
        except ValueError as exc:
            raise IntakeError("Malformed confirmation token") from exc
        current = int(now_ts if now_ts is not None else time.time())
        if exp < current:
            raise IntakeError("Confirmation token expired; preview the channel again to confirm")
        expected = self._sign_channel_confirmation(show_bible, track, exp).split(".", 1)[1]
        if not hmac.compare_digest(expected.encode(), sig.encode()):
            raise IntakeError("Confirmation token does not match the submitted show bible")

    def prepare_channel_from_bible(
        self,
        show_bible: dict[str, Any],
        *,
        track: str = "niche",
        ttl_seconds: int = 600,
    ) -> dict[str, Any]:
        """Validate a show bible and issue a short-lived structural confirmation token."""
        summary = self.channel_summary(show_bible, track=track)
        exp = int(time.time()) + ttl_seconds
        return {
            "confirmation_required": True,
            "confirmation_token": self._sign_channel_confirmation(show_bible, summary["track"], exp),
            "expires_at_epoch": exp,
            "summary": summary,
        }

    def channel_summary(self, show_bible: dict[str, Any], *, track: str = "niche") -> dict[str, Any]:
        """What adding this channel would do. The command line confirms with a flag, so needs no token."""
        self.validate_show_bible(show_bible)
        clean_track = track.strip().lower()
        if clean_track not in VALID_TRACKS:
            raise IntakeError(f"track must be one of {VALID_TRACKS}")

        brand_name = show_bible["show"]["name"].strip()
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM channels WHERE brand_name = %s", (brand_name,)
            ).fetchone()
            if exists is not None:
                raise IntakeError(f"Channel {brand_name!r} already exists")

        return {
            "show_id": show_bible["show"]["id"],
            "brand_name": brand_name,
            "description": show_bible["show"]["description"],
            "track": clean_track,
            "voice_id": show_bible["voice_id"],
            "target_wpm": show_bible["target_wpm"],
            "visual_style": show_bible["visual_template"].get("style", "inferred"),
            "warning": (
                "Adding a channel is a structural action. It creates a new channel, "
                "default series, and Show Bible v1 in paused mode."
            ),
        }

    def confirm_create_channel(
        self,
        show_bible: dict[str, Any],
        *,
        track: str = "niche",
        confirmed: bool,
        confirmation_token: str | None = None,
        actor: str = "owner",
        bypass_token_for_cli: bool = False,
    ) -> dict[str, Any]:
        """Create a channel + default series + Show Bible v1 after explicit structural confirmation."""
        if not confirmed:
            raise IntakeError("Explicit confirmation (confirmed=true) is required to add a channel")
        self.validate_show_bible(show_bible)
        clean_track = track.strip().lower()
        if clean_track not in VALID_TRACKS:
            raise IntakeError(f"track must be one of {VALID_TRACKS}")
        if not bypass_token_for_cli:
            self._verify_channel_confirmation(show_bible, clean_track, confirmation_token or "")

        brand_name = show_bible["show"]["name"].strip()
        premise = show_bible["show"]["description"].strip()

        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            existing = conn.execute(
                "SELECT id FROM channels WHERE brand_name = %s", (brand_name,)
            ).fetchone()
            if existing is not None:
                raise IntakeError(f"Channel {brand_name!r} already exists")

            ch = conn.execute(
                """
                INSERT INTO channels (brand_name, track, autopilot)
                VALUES (%s, %s::channel_track, 'paused')
                RETURNING id, brand_name, track::text AS track, autopilot::text AS autopilot, created_at
                """,
                (brand_name, clean_track),
            ).fetchone()
            assert ch is not None

            series = conn.execute(
                """
                INSERT INTO series (channel_id, name, premise)
                VALUES (%s, %s, %s)
                RETURNING id, name
                """,
                (ch["id"], f"{brand_name} Main", premise),
            ).fetchone()
            assert series is not None

            sb = conn.execute(
                "INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id",
                (ch["id"],),
            ).fetchone()
            assert sb is not None

            bible_row = conn.execute(
                """
                INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by)
                VALUES (%s, 1, %s::jsonb, %s)
                RETURNING id, version
                """,
                (sb["id"], json.dumps(show_bible), actor),
            ).fetchone()
            assert bible_row is not None

            conn.execute(
                "UPDATE show_bibles SET active_version_id = %s WHERE id = %s",
                (bible_row["id"], sb["id"]),
            )

        return {
            "channel_id": str(ch["id"]),
            "show_id": show_bible["show"]["id"],
            "brand_name": ch["brand_name"],
            "track": ch["track"],
            "autopilot": ch["autopilot"],
            "series_id": str(series["id"]),
            "show_bible_version_id": str(bible_row["id"]),
            "show_bible_version": int(bible_row["version"]),
        }

    def add_topic(
        self,
        *,
        channel_id: str,
        headline: str,
        sources: list[dict[str, Any]],
        actor: str = "owner",
    ) -> dict[str, Any]:
        """Add a topic with validated source links to a channel."""
        clean_headline = headline.strip()
        if not clean_headline:
            raise IntakeError("headline is required")
        cleaned_sources = _validate_sources(sources)
        dedupe_hash = hashlib.sha256(
            f"{channel_id}:{clean_headline.lower()}".encode("utf-8")
        ).hexdigest()

        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            ch = conn.execute(
                "SELECT id, brand_name FROM channels WHERE id = %s", (channel_id,)
            ).fetchone()
            if ch is None:
                raise IntakeError(f"Channel not found: {channel_id}")

            existing = conn.execute(
                "SELECT id FROM topics WHERE channel_id = %s AND dedupe_hash = %s",
                (channel_id, dedupe_hash),
            ).fetchone()
            if existing is not None:
                raise IntakeError("A topic with this headline already exists on this channel")

            row = conn.execute(
                """
                INSERT INTO topics (channel_id, headline, dedupe_hash, sources, status)
                VALUES (%s, %s, %s, %s::jsonb, 'selected')
                RETURNING id, channel_id, headline, sources, status, created_at
                """,
                (channel_id, clean_headline, dedupe_hash, json.dumps(cleaned_sources)),
            ).fetchone()
            assert row is not None

        return {
            "topic_id": str(row["id"]),
            "channel_id": str(row["channel_id"]),
            "channel_name": ch["brand_name"],
            "headline": row["headline"],
            "sources": row["sources"],
            "status": row["status"],
            "created_at": row["created_at"].isoformat(),
        }

    def queue_video(
        self,
        *,
        channel_id: str,
        topic_id: str,
        kind: str = "long_form",
        title: str | None = None,
        idempotency_key: str | None = None,
        actor: str = "owner",
    ) -> dict[str, Any]:
        """Queue a new video for a channel + topic using the channel's active Show Bible."""
        if kind not in VALID_VIDEO_KINDS:
            raise IntakeError(f"kind must be one of {VALID_VIDEO_KINDS}")

        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            topic = conn.execute(
                "SELECT id, channel_id, headline FROM topics WHERE id = %s",
                (topic_id,),
            ).fetchone()
            if topic is None or str(topic["channel_id"]) != str(channel_id):
                raise IntakeError("Topic not found for this channel")

            bible = conn.execute(
                "SELECT active_version_id AS id FROM show_bibles WHERE channel_id = %s",
                (channel_id,),
            ).fetchone()
            if bible is None or bible["id"] is None:
                raise IntakeError("Channel has no active show bible version")

            series = conn.execute(
                "SELECT id FROM series WHERE channel_id = %s ORDER BY created_at ASC LIMIT 1",
                (channel_id,),
            ).fetchone()

            resolved_title = (title or "").strip() or topic["headline"]
            idem = (idempotency_key or "").strip() or f"intake:{channel_id}:{topic_id}:{kind}"

            existing = conn.execute(
                "SELECT id, state::text AS state, title, kind::text AS kind FROM videos WHERE idempotency_key = %s",
                (idem,),
            ).fetchone()
            if existing is not None:
                return {
                    "video_id": str(existing["id"]),
                    "channel_id": str(channel_id),
                    "topic_id": str(topic_id),
                    "kind": existing["kind"],
                    "title": existing["title"],
                    "state": existing["state"],
                    "idempotency_key": idem,
                    "already_queued": True,
                }

            row = conn.execute(
                """
                INSERT INTO videos (
                    idempotency_key, channel_id, series_id, topic_id,
                    show_bible_version_id, kind, title, state, privacy
                )
                VALUES (%s, %s, %s, %s, %s, %s::video_kind, %s, 'queued', 'not_uploaded')
                RETURNING id, state::text AS state, title, kind::text AS kind, created_at
                """,
                (
                    idem,
                    channel_id,
                    series["id"] if series else None,
                    topic_id,
                    bible["id"],
                    kind,
                    resolved_title,
                ),
            ).fetchone()
            assert row is not None
            conn.execute("UPDATE topics SET status = 'used' WHERE id = %s", (topic_id,))

        return {
            "video_id": str(row["id"]),
            "channel_id": str(channel_id),
            "topic_id": str(topic_id),
            "kind": row["kind"],
            "title": row["title"],
            "state": row["state"],
            "idempotency_key": idem,
            "already_queued": False,
        }

    def get_overview(self) -> dict[str, Any]:
        """Return channels, recent topics, and recently queued videos for the phone intake screen."""
        with self._connect() as conn:
            channels = conn.execute(
                """
                SELECT c.id::text AS channel_id, c.brand_name,
                       c.track::text AS track, c.autopilot::text AS autopilot,
                       COALESCE(bv.version, 0) AS active_bible_version
                  FROM channels c
                  LEFT JOIN show_bibles sb ON sb.channel_id = c.id
                  LEFT JOIN show_bible_versions bv ON bv.id = sb.active_version_id
                 ORDER BY c.created_at DESC
                """
            ).fetchall()

            topics = conn.execute(
                """
                SELECT t.id::text AS topic_id, t.channel_id::text AS channel_id,
                       c.brand_name AS channel_name, t.headline, t.sources, t.status, t.created_at
                  FROM topics t
                  JOIN channels c ON c.id = t.channel_id
                 ORDER BY t.created_at DESC
                 LIMIT 30
                """
            ).fetchall()

            videos = conn.execute(
                """
                SELECT v.id::text AS video_id, v.channel_id::text AS channel_id,
                       c.brand_name AS channel_name, v.topic_id::text AS topic_id,
                       v.kind::text AS kind, v.title, v.state::text AS state, v.created_at
                  FROM videos v
                  JOIN channels c ON c.id = v.channel_id
                 ORDER BY v.created_at DESC
                 LIMIT 15
                """
            ).fetchall()

        return {
            "channels": [dict(r) for r in channels],
            "topics": [
                {
                    "topic_id": r["topic_id"],
                    "channel_id": r["channel_id"],
                    "channel_name": r["channel_name"],
                    "headline": r["headline"],
                    "sources": r["sources"] or [],
                    "status": r["status"],
                    "created_at": r["created_at"].isoformat(),
                }
                for r in topics
            ],
            "videos": [
                {
                    "video_id": r["video_id"],
                    "channel_id": r["channel_id"],
                    "channel_name": r["channel_name"],
                    "topic_id": r["topic_id"],
                    "kind": r["kind"],
                    "title": r["title"],
                    "state": r["state"],
                    "created_at": r["created_at"].isoformat(),
                }
                for r in videos
            ],
        }
