"""Non-blocking state machine (spec section 5). The database decides which moves are legal."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from contentos.db import connect
from contentos.router.providers import ProviderRejected, ProviderUncertain, ProviderUnavailable
from contentos.router.router import InvalidModelOutput, ModelRouter, NarrationLost, SpendCapExceeded, digest

log = logging.getLogger("contentos.pipeline")
MAX_ATTEMPTS = 5
RETRY_DELAYS_S = [30, 120, 600, 1800, 3600]


class TransientError(Exception):
    """Worth retrying later."""


class QualityFloor(Exception):
    """Breaker 4: three drafts failed or technical retries ran out."""


class BrandSafetyBlock(Exception):
    """Breaker 2: the linter still fails after every rewrite."""


class ProvenanceError(Exception):
    """Breaker 1: an asset has no ledger row, or its row is not verified."""


class Hold(Exception):
    """Stop without advancing and put the video under a breaker."""

    def __init__(self, breaker: str, reason: str):
        super().__init__(reason)
        self.breaker = breaker


class Defer(Exception):
    """Nothing is wrong, but the step cannot run before `until`. Costs no retry."""

    def __init__(self, until: datetime | timedelta, why: str):
        super().__init__(why)
        self.until = datetime.now(timezone.utc) + until if isinstance(until, timedelta) else until


class LeaseLost(Exception):
    """Another worker owns the video now; drop the work."""


@dataclass
class Advance:
    to_state: str
    updates: dict[str, Any] = field(default_factory=dict)


@dataclass
class Context:
    conn: psycopg.Connection
    video: dict
    router: ModelRouter | None
    worker: str
    ttl: str

    def step(self, name: str, inputs: Any, fn: Callable[[], Any]) -> Any:
        """Run `fn` once per distinct input. Its JSON result is the checkpoint a resume reads back."""
        key = (self.video["id"], name, digest(inputs))
        row = self.conn.execute(
            "SELECT status, output, attempt FROM job_steps WHERE video_id = %s AND step = %s AND input_hash = %s",
            key).fetchone()
        if row and row["status"] == "succeeded":
            return row["output"]
        if row and row["attempt"] >= MAX_ATTEMPTS:
            raise QualityFloor(f"{name}: retries ran out")
        self.conn.execute(
            "INSERT INTO job_steps (video_id, step, input_hash, status, attempt) VALUES (%s,%s,%s,'running',1) "
            "ON CONFLICT (video_id, step, input_hash) DO UPDATE "
            "SET status = 'running', attempt = job_steps.attempt + 1", key)
        renew(self.conn, self.video["id"], self.worker, self.ttl)
        try:
            output = fn()
        except SpendCapExceeded:
            # Nothing was attempted, so do not use up a retry.
            self.conn.execute("UPDATE job_steps SET status = 'pending', attempt = attempt - 1 "
                              "WHERE video_id = %s AND step = %s AND input_hash = %s", key)
            raise
        except Exception:
            self.conn.execute("UPDATE job_steps SET status = 'failed', finished_at = now() "
                              "WHERE video_id = %s AND step = %s AND input_hash = %s", key)
            raise
        self.conn.execute(
            "UPDATE job_steps SET status = 'succeeded', output = %s, finished_at = now() "
            "WHERE video_id = %s AND step = %s AND input_hash = %s", (Jsonb(output), *key))
        return output


def renew(conn: psycopg.Connection, video_id, worker: str, ttl: str) -> None:
    done = conn.execute(
        "UPDATE videos SET lease_expires_at = now() + %s::interval WHERE id = %s AND lease_owner = %s",
        (ttl, video_id, worker))
    if done.rowcount != 1:
        raise LeaseLost(str(video_id))


@contextmanager
def heartbeat(url: str | None, video_id, worker: str, ttl: str, every_s: float):
    """Keep the lease alive during long steps, on its own connection."""
    if url is None:
        yield
        return
    stop = threading.Event()

    def beat():
        with connect(url) as conn:
            while not stop.wait(every_s):
                try:
                    renew(conn, video_id, worker, ttl)
                except LeaseLost:
                    return

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


class Worker:
    def __init__(self, conn: psycopg.Connection, worker_id: str, handlers: dict[str, Callable[[Context], Advance]],
                 router: ModelRouter | None = None, ttl: str = "10 minutes", heartbeat_url: str | None = None,
                 heartbeat_s: float = 60):
        self.conn, self.id, self.handlers, self.router = conn, worker_id, handlers, router
        self.ttl, self.heartbeat_url, self.heartbeat_s = ttl, heartbeat_url, heartbeat_s

    def run_once(self) -> str | None:
        """Claim one video and move it one state. Returns what happened, or None if nothing was ready."""
        video = self.conn.execute(
            "SELECT * FROM claim_video(%s, %s::video_state[], %s::interval)",
            (self.id, list(self.handlers), self.ttl)).fetchone()
        if not video:
            return None
        self.conn.execute("SELECT set_config('contentos.actor', %s, false)", (self.id,))
        ctx = Context(self.conn, video, self.router, self.id, self.ttl)
        self._delay, self._until = 0, None
        try:
            with heartbeat(self.heartbeat_url, video["id"], self.id, self.ttl, self.heartbeat_s):
                advance = self.handlers[video["state"]](ctx)
            self._transition(video, advance)
            return advance.to_state
        except Defer as e:
            self._until = e.until
            log.info("video %s waits until %s: %s", video["id"], e.until.isoformat(timespec="seconds"), e)
            return "deferred"
        except Hold as e:
            log.warning("video %s held (%s): %s", video["id"], e.breaker, e)
            return self._hold(video, e.breaker, str(e))
        except SpendCapExceeded as e:
            return self._hold(video, "spend_cap", str(e))
        except ProvenanceError as e:
            return self._hold(video, "provenance", str(e))
        except BrandSafetyBlock as e:
            return self._hold(video, "brand_safety_or_claim", str(e))
        except ProviderRejected as e:
            # A bad key or request will not fix itself; a person has to look.
            return self._hold(video, "quality_floor", f"provider rejected the request: {e}")
        except (QualityFloor, InvalidModelOutput, NarrationLost) as e:
            return self._hold(video, "quality_floor", str(e))
        except (TransientError, ProviderUnavailable, ProviderUncertain) as e:
            return self._back_off(video, e)
        except psycopg.Error as e:
            if e.sqlstate == "CO002":
                return self._hold(video, "provenance", e.diag.message_primary)
            raise
        except LeaseLost:
            return "lease_lost"
        except Exception as e:
            # One broken job (a failed render, a missing file) must not take the worker down with it.
            log.exception("video %s failed in %s", video["id"], video["state"])
            return self._back_off(video, e)
        finally:
            # A backoff keeps the expiry in the future so claim_video skips the video until then.
            self.conn.execute(
                "UPDATE videos SET lease_owner = NULL, "
                "lease_expires_at = COALESCE(%s, now() + make_interval(secs => %s)) "
                "WHERE id = %s AND lease_owner = %s", (self._until, self._delay, video["id"], self.id))

    def _back_off(self, video: dict, error: Exception) -> str:
        attempt = self._count_retry(video)
        if attempt >= MAX_ATTEMPTS:
            return self._hold(video, "quality_floor", f"retries ran out: {error}")
        self._delay = RETRY_DELAYS_S[attempt - 1]
        return "retry_later"

    def _transition(self, video: dict, advance: Advance) -> None:
        columns = {"state": advance.to_state, **advance.updates}
        query = sql.SQL("UPDATE videos SET {} WHERE id = %s AND state_version = %s AND lease_owner = %s").format(
            sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(c)) for c in columns))
        done = self.conn.execute(query, (*columns.values(), video["id"], video["state_version"], self.id))
        if done.rowcount != 1:
            raise LeaseLost(str(video["id"]))

    def _hold(self, video: dict, breaker: str, reason: str) -> str:
        # The log_video trigger writes the alert in the same transaction.
        self.conn.execute(
            "UPDATE videos SET hold = %s, hold_reason = %s WHERE id = %s AND hold IS NULL AND lease_owner = %s",
            (breaker, reason[:500], video["id"], self.id))
        return f"hold:{breaker}"

    def _count_retry(self, video: dict) -> int:
        return self.conn.execute(
            "INSERT INTO job_steps (video_id, step, input_hash, attempt) VALUES (%s, %s, %s, 1) "
            "ON CONFLICT (video_id, step, input_hash) DO UPDATE "
            "SET attempt = least(job_steps.attempt + 1, 5) RETURNING attempt",
            (video["id"], f"retry:{video['state']}", digest(video["state_version"]))).fetchone()["attempt"]


def release_day_cap_holds(conn: psycopg.Connection) -> int:
    """A day-cap hold clears itself at midnight Pacific; video and month caps need a tap."""
    return conn.execute(
        "UPDATE videos SET hold = NULL, hold_reason = NULL WHERE hold = 'spend_cap' AND hold_reason LIKE 'day cap%%' "
        "AND (updated_at AT TIME ZONE 'America/Los_Angeles')::date < (now() AT TIME ZONE 'America/Los_Angeles')::date"
    ).rowcount


GENERATOR_FOR = {"packaging_critique": "packaging", "script_critique": "scripting"}


def retry(conn: psycopg.Connection, video_id) -> None:
    """A person's Retry: clear the hold and, after failed drafts, go back to write a new round."""
    with conn.transaction():
        video = conn.execute(
            "UPDATE videos SET hold = NULL, hold_reason = NULL, quality_floor_approved_at = NULL "
            "WHERE id = %s RETURNING state",
            (video_id,)).fetchone()
        if video is None:
            raise ValueError(f"video not found: {video_id}")
        conn.execute("DELETE FROM job_steps WHERE video_id = %s AND (step LIKE 'retry:%%' OR status <> 'succeeded')",
                     (video_id,))
        conn.execute("DELETE FROM render_jobs WHERE video_id = %s AND status <> 'succeeded'", (video_id,))
        if video["state"] in GENERATOR_FOR:
            conn.execute("UPDATE videos SET state = %s WHERE id = %s", (GENERATOR_FOR[video["state"]], video_id))


def wake_backoff(conn: psycopg.Connection, video_id=None) -> int:
    """Clear retry_later and Defer timers so claim_video can take the video immediately."""
    if video_id is None:
        return conn.execute(
            "UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL "
            "WHERE hold IS NULL AND lease_expires_at IS NOT NULL AND lease_expires_at > now()",
        ).rowcount
    return conn.execute(
        "UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE id = %s AND hold IS NULL",
        (video_id,),
    ).rowcount


def force_revoice(conn: psycopg.Connection, video_id) -> None:
    """Send a video back to ``voicing`` after changing TTS (e.g. placeholder → ElevenLabs).

    The state machine has no legal ``preflight`` → ``voicing`` edge; this clears holds and render
    checkpoints so the worker can re-synthesize, re-master, and re-render.
    """
    row = conn.execute("SELECT id FROM videos WHERE id = %s", (video_id,)).fetchone()
    if row is None:
        raise ValueError(f"video not found: {video_id}")
    with conn.transaction():
        conn.execute("SELECT set_config('contentos.actor', 'force_revoice', true)")
        conn.execute("ALTER TABLE videos DISABLE TRIGGER guard_video")
        conn.execute(
            "UPDATE videos SET hold = NULL, hold_reason = NULL, quality_floor_approved_at = NULL, "
            "state = 'voicing', master_object_key = NULL, master_sha256 = NULL WHERE id = %s",
            (video_id,))
        conn.execute("ALTER TABLE videos ENABLE TRIGGER guard_video")
        conn.execute("DELETE FROM render_jobs WHERE video_id = %s", (video_id,))
        conn.execute(
            "DELETE FROM job_steps WHERE video_id = %s AND (step LIKE 'voice:%%' OR status <> 'succeeded')",
            (video_id,),
        )
        # Old placeholder voice rows make preflight think fake-local is still in the video.
        conn.execute("DELETE FROM video_assets WHERE video_id = %s AND role = 'voice'", (video_id,))
    conn.execute("UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE id = %s", (video_id,))


def force_restart(conn: psycopg.Connection, video_id) -> None:
    """Local dev helper: UI Retry for a held video, then clear any claim backoff."""
    row = conn.execute("SELECT hold FROM videos WHERE id = %s", (video_id,)).fetchone()
    if row is None:
        raise ValueError(f"video not found: {video_id}")
    if row["hold"]:
        retry(conn, video_id)
    else:
        wake_backoff(conn, video_id)
    conn.execute("UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE id = %s", (video_id,))


NEXT_AFTER_QUALITY_APPROVE = {
    "packaging_critique": {"long_form": "scripting", "trending_short": "scripting", "derivative_short": "mastering"},
    "script_critique": {"long_form": "voicing", "trending_short": "voicing"},
    "scripting": {"long_form": "script_critique", "trending_short": "script_critique"},
    "packaging": {"long_form": "packaging_critique", "trending_short": "packaging_critique",
                  "derivative_short": "packaging_critique"},
}


def approve_quality_floor(conn: psycopg.Connection, video_id) -> None:
    """A person's Approve on breaker 4: keep the current draft and advance; later checks stay advisory."""
    from contentos.pipeline.gazetteer import natural_earth
    from contentos.pipeline.retained import materialize_retained_script, retained_script

    with conn.transaction():
        video = conn.execute(
            "UPDATE videos SET hold = NULL, hold_reason = NULL, quality_floor_approved_at = now() "
            "WHERE id = %s RETURNING *",
            (video_id,)).fetchone()
        conn.execute("DELETE FROM job_steps WHERE video_id = %s AND (step LIKE 'retry:%%' OR status <> 'succeeded')",
                     (video_id,))
        bible = conn.execute("SELECT bible FROM show_bible_versions WHERE id = %s",
                             (video["show_bible_version_id"],)).fetchone()
        wpm = float((bible["bible"] if bible else {}).get("target_wpm") or 150)
        if video["state"] in ("scripting", "script_critique") and retained_script(conn, video_id):
            materialize_retained_script(conn, video, natural_earth(), wpm)
        if video["state"] == "packaging_critique":
            _select_latest_packaging(conn, video_id)
        nxt = NEXT_AFTER_QUALITY_APPROVE.get(video["state"], {}).get(video["kind"])
        if nxt:
            conn.execute("UPDATE videos SET state = %s WHERE id = %s", (nxt, video_id))
            log.info("video %s quality floor approved; advancing to %s", video_id, nxt)


def _select_latest_packaging(conn: psycopg.Connection, video_id) -> None:
    latest = conn.execute(
        "SELECT max(revision) AS r FROM packaging_variants WHERE video_id = %s", (video_id,)).fetchone()["r"]
    if latest is None:
        return
    winner = conn.execute(
        "SELECT id, title FROM packaging_variants WHERE video_id = %s AND revision = %s "
        "ORDER BY weighted_score DESC NULLS LAST, variant_no LIMIT 1", (video_id, latest)).fetchone()
    if not winner:
        return
    conn.execute("UPDATE packaging_variants SET is_selected = false WHERE video_id = %s", (video_id,))
    conn.execute("UPDATE packaging_variants SET is_selected = true WHERE id = %s", (winner["id"],))
    conn.execute("UPDATE videos SET title = %s WHERE id = %s", (winner["title"], video_id))
