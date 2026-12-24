"""PostgreSQL-backed OpsBackend using the pipeline state machine functions."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from contentos import db
from contentos.ops.models import (
    ActionKind,
    VideoStage,
    VideoStatusContract,
    allowed_actions_for_breaker,
)
from contentos.ops.postgres_store import PostgresOpsStore
from contentos.ops.service import DigestSnapshot, FactoryStatusSnapshot, SpendSnapshot
from contentos.pipeline import machine

CRITIQUE_KIND_ORDER = (
    "packaging",
    "uniqueness",
    "script",
    "hook_alignment",
    "originality",
    "naturalness",
    "grip",
)
CRITIQUE_KIND_LABELS = {
    "packaging": "packaging",
    "uniqueness": "uniqueness",
    "script": "script",
    "hook_alignment": "hook alignment",
    "originality": "originality",
    "naturalness": "naturalness",
    "grip": "grip",
}

STATE_TO_STAGE: dict[str, VideoStage] = {
    "queued": "Packaging",
    "packaging": "Packaging",
    "packaging_critique": "Self-Critiqued",
    "scripting": "Scripted",
    "script_critique": "Self-Critiqued",
    "voicing": "Audio/Mastered",
    "mastering": "Audio/Mastered",
    "provenance_check": "Provenance Verified",
    "rendering": "Rendered",
    "preflight": "Pre-Flight",
    "uploading": "Pre-Flight",
    "processing": "Unlisted Soak",
    "soaking": "Unlisted Soak",
    "ready": "Unlisted Soak",
    "published": "Auto-Published",
    "measured": "Auto-Published",
    "killed": "Killed",
}


class PostgresOpsBackend:
    """Real PostgreSQL backend for Mobile Command Center API routes and Telegram ops."""

    def __init__(self, db_url: str | None = None) -> None:
        self._db_url = db_url

    def _connect(self):
        return db.connect(self._db_url)

    @staticmethod
    def _critique_note_lines(notes: Any) -> list[str]:
        """One string per `critique_runs.notes` element, matching what operators copy from the database."""
        if notes is None:
            return []
        if not isinstance(notes, list):
            notes = [notes]
        lines: list[str] = []
        for note in notes:
            if isinstance(note, str):
                lines.append(note)
            else:
                lines.append(json.dumps(note, ensure_ascii=False))
        return lines

    def _hold_critique_by_video(
        self, conn, video_ids: list[Any]
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        """Latest failed critique bars and full notes for each video."""
        ids = [vid for vid in video_ids if vid]
        if not ids:
            return {}, {}
        rows = conn.execute(
            """
            SELECT DISTINCT ON (video_id, kind)
                   video_id::text AS video_id,
                   kind::text AS kind,
                   total_score::float8 AS score,
                   threshold::float8 AS threshold,
                   passed,
                   notes
              FROM critique_runs
             WHERE video_id = ANY (%s)
             ORDER BY video_id, kind, retry_round DESC, loop_no DESC
            """,
            (ids,),
        ).fetchall()
        failed_bars: dict[str, list[dict[str, Any]]] = {}
        feedback: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if row["passed"]:
                continue
            kind = row["kind"]
            label = CRITIQUE_KIND_LABELS.get(kind, kind.replace("_", " "))
            score = float(row["score"])
            threshold = float(row["threshold"])
            failed_bars.setdefault(row["video_id"], []).append(
                {"kind": kind, "label": label, "score": score, "threshold": threshold}
            )
            feedback.setdefault(row["video_id"], []).append(
                {
                    "kind": kind,
                    "label": label,
                    "score": score,
                    "threshold": threshold,
                    "lines": self._critique_note_lines(row["notes"]),
                }
            )
        order = {kind: index for index, kind in enumerate(CRITIQUE_KIND_ORDER)}
        for bars in failed_bars.values():
            bars.sort(key=lambda bar: (order.get(bar["kind"], len(order)), bar["kind"]))
        for sections in feedback.values():
            sections.sort(key=lambda s: (order.get(s["kind"], len(order)), s["kind"]))
        return failed_bars, feedback

    def _has_active_strike_freeze(self, conn) -> bool:
        row = conn.execute(
            """
            SELECT 1
              FROM channel_incidents
             WHERE resolved_at IS NULL
               AND (frozen_until IS NULL OR frozen_until > now())
             LIMIT 1
            """
        ).fetchone()
        return row is not None

    def get_factory_status(self) -> FactoryStatusSnapshot:
        with self._connect() as conn:
            ch_rows = conn.execute("SELECT autopilot FROM channels").fetchall()
            frozen = self._has_active_strike_freeze(conn)
            running = (not frozen) and any(r["autopilot"] != "paused" for r in ch_rows)

            v_rows = conn.execute(
                """
                SELECT v.id AS video_id, v.channel_id, c.brand_name AS channel_name,
                       v.kind, v.title, v.state, v.hold, v.hold_reason, v.privacy,
                       v.publish_slot_at, v.updated_at,
                       COALESCE((
                         SELECT SUM(COALESCE(tl.actual_usd, tl.reserved_usd))
                           FROM token_ledger tl
                          WHERE tl.video_id = v.id AND tl.status <> 'released'
                       ), 0)::float8 AS cost_usd
                  FROM videos v
                  JOIN channels c ON c.id = v.channel_id
                 WHERE v.state NOT IN ('measured', 'killed')
                 ORDER BY v.publish_slot_at ASC NULLS LAST, v.updated_at DESC
                """
            ).fetchall()

            jobs_by_stage: dict[str, int] = {}
            next_publishes: list[VideoStatusContract] = []
            for r in v_rows:
                stage = STATE_TO_STAGE.get(r["state"], "Packaging")
                jobs_by_stage[stage] = jobs_by_stage.get(stage, 0) + 1
                if r["publish_slot_at"] is not None and len(next_publishes) < 3:
                    next_publishes.append(
                        VideoStatusContract(
                            video_id=r["video_id"],
                            channel_id=r["channel_id"],
                            channel_name=r["channel_name"],
                            kind=r["kind"],
                            title=r["title"],
                            state=r["state"],
                            stage=stage,
                            hold=r["hold"],
                            hold_reason=r["hold_reason"],
                            privacy=r["privacy"],
                            publish_slot_at=r["publish_slot_at"],
                            updated_at=r["updated_at"],
                            cost_usd=float(r["cost_usd"]),
                        )
                    )

            open_alerts = conn.execute(
                "SELECT count(*) AS cnt FROM alert_events WHERE status = 'open'"
            ).fetchone()["cnt"]

            return FactoryStatusSnapshot(
                running=running,
                jobs_by_stage=jobs_by_stage,
                open_alerts=int(open_alerts),
                next_publishes=next_publishes,
            )

    def get_spend_snapshot(self) -> SpendSnapshot:
        with self._connect() as conn:
            day_spent = conn.execute(
                """
                SELECT COALESCE(SUM(COALESCE(actual_usd, reserved_usd)), 0)::float8 AS s
                  FROM token_ledger
                 WHERE status <> 'released'
                   AND spend_day = (now() AT TIME ZONE 'America/Los_Angeles')::date
                """
            ).fetchone()["s"]

            month_spent = conn.execute(
                """
                SELECT COALESCE(SUM(COALESCE(actual_usd, reserved_usd)), 0)::float8 AS s
                  FROM token_ledger
                 WHERE status <> 'released'
                   AND date_trunc('month', spend_day) = date_trunc('month', (now() AT TIME ZONE 'America/Los_Angeles')::date)
                """
            ).fetchone()["s"]

            day_cap_row = conn.execute(
                "SELECT cap_usd::float8 AS cap FROM spend_caps WHERE period = 'day' AND channel_id IS NULL LIMIT 1"
            ).fetchone()
            month_cap_row = conn.execute(
                "SELECT cap_usd::float8 AS cap FROM spend_caps WHERE period = 'month' AND channel_id IS NULL LIMIT 1"
            ).fetchone()

            top_rows = conn.execute(
                """
                SELECT COALESCE(v.title, v.id::text) AS title,
                       SUM(COALESCE(tl.actual_usd, tl.reserved_usd))::float8 AS cost
                  FROM token_ledger tl
                  JOIN videos v ON v.id = tl.video_id
                 WHERE tl.status <> 'released'
                 GROUP BY v.id, v.title
                 ORDER BY cost DESC
                 LIMIT 3
                """
            ).fetchall()

            return SpendSnapshot(
                day_spent_usd=float(day_spent),
                day_cap_usd=float(day_cap_row["cap"]) if day_cap_row else 15.0,
                month_spent_usd=float(month_spent),
                month_cap_usd=float(month_cap_row["cap"]) if month_cap_row else 250.0,
                costliest_videos=[(r["title"], float(r["cost"])) for r in top_rows],
            )

    def get_digest_snapshot(self) -> DigestSnapshot:
        spend = self.get_spend_snapshot()
        with self._connect() as conn:
            published_today = conn.execute(
                """
                SELECT count(*) AS cnt
                  FROM videos
                 WHERE state IN ('published', 'measured')
                   AND (updated_at AT TIME ZONE 'America/Los_Angeles')::date =
                       (now() AT TIME ZONE 'America/Los_Angeles')::date
                """
            ).fetchone()["cnt"]

            mut_rows = conn.execute(
                """
                SELECT m.id::text AS id, c.brand_name, m.param_path, m.old_value, m.new_value
                  FROM rsi_mutations m
                  JOIN channels c ON c.id = m.channel_id
                 WHERE m.status = 'applied'
                 ORDER BY m.applied_at DESC NULLS LAST, m.created_at DESC
                 LIMIT 3
                """
            ).fetchall()

            pending_cards = conn.execute("SELECT count(*) AS cnt FROM studio_handoffs").fetchone()["cnt"]

            adverse_count = conn.execute(
                """
                SELECT count(*) AS cnt
                  FROM soak_checks
                 WHERE result = 'adverse' AND resolved_at IS NULL
                """
            ).fetchone()["cnt"]

            soak_summary = (
                f"{adverse_count} adverse soak signal(s) held for review."
                if adverse_count > 0
                else "No adverse signal detected on active soak videos."
            )

            rsi_changes = [
                (r["id"], f"{r['brand_name']} {r['param_path']} {r['old_value']} -> {r['new_value']}")
                for r in mut_rows
            ]

            return DigestSnapshot(
                published_today=int(published_today),
                top_movers=[],
                spend=spend,
                rsi_changes=rsi_changes,
                pending_studio_cards=int(pending_cards),
                soak_summary=soak_summary,
            )

    def pause_channel(self, channel_name: str, *, actor: str) -> str:
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            row = conn.execute(
                "UPDATE channels SET autopilot = 'paused' WHERE brand_name = %s RETURNING brand_name",
                (channel_name,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Channel not found: {channel_name}")
            return f"Paused {channel_name}"

    def resume_channel(self, channel_name: str, *, actor: str) -> str:
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            row = conn.execute(
                """
                UPDATE channels
                   SET autopilot = CASE
                     WHEN youtube_channel_id IS NOT NULL AND autopilot_consent_at IS NULL THEN 'paused'
                     ELSE 'safe_launch_mode'
                   END
                 WHERE brand_name = %s
                RETURNING brand_name, autopilot
                """,
                (channel_name,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Channel not found: {channel_name}")
            if row["autopilot"] == "paused":
                raise ValueError(f"{channel_name} requires autopilot consent before resuming")
            return f"Resumed {channel_name}"

    def set_channel_autopilot(self, channel_id: str, action: str, *, actor: str) -> str:
        """Pause or resume a single channel by UUID without disturbing other channels."""
        if action not in ("pause", "resume"):
            raise ValueError(f"Unsupported channel action: {action!r}")
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            if action == "pause":
                row = conn.execute(
                    "UPDATE channels SET autopilot = 'paused' WHERE id = %s RETURNING brand_name",
                    (channel_id,),
                ).fetchone()
                if row is None:
                    raise ValueError(f"Channel not found: {channel_id}")
                return f"Paused {row['brand_name']}"
            row = conn.execute(
                """
                UPDATE channels
                   SET autopilot = CASE
                     WHEN youtube_channel_id IS NOT NULL AND autopilot_consent_at IS NULL THEN 'paused'::autopilot_mode
                     ELSE 'safe_launch_mode'::autopilot_mode
                   END
                 WHERE id = %s
                RETURNING brand_name, autopilot
                """,
                (channel_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Channel not found: {channel_id}")
            if row["autopilot"] == "paused":
                raise ValueError(
                    f"{row['brand_name']} requires autopilot consent before resuming"
                )
            return f"Resumed {row['brand_name']}"

    def toggle_factory(self, *, actor: str) -> str:
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            any_running = conn.execute(
                "SELECT 1 FROM channels WHERE autopilot <> 'paused' LIMIT 1"
            ).fetchone()
            if any_running:
                conn.execute("UPDATE channels SET autopilot = 'paused'")
                return "paused"
            conn.execute(
                """
                UPDATE channels
                   SET autopilot = 'safe_launch_mode'
                 WHERE youtube_channel_id IS NULL OR autopilot_consent_at IS NOT NULL
                """
            )
            return "running"

    def apply_alert_action(self, alert_id: str, action: ActionKind, *, actor: str) -> str:
        with self._connect() as conn:
            alert = conn.execute(
                """
                SELECT ae.id, ae.breaker, ae.channel_id, ae.video_id, ae.status, c.brand_name
                  FROM alert_events ae
                  LEFT JOIN channels c ON c.id = ae.channel_id
                 WHERE ae.id = %s
                """,
                (alert_id,),
            ).fetchone()
            if alert is None:
                raise ValueError(f"Alert not found: {alert_id}")

            breaker = alert["breaker"]
            video_id = alert["video_id"]
            is_strike_freeze = self._has_active_strike_freeze(conn)
            allowed = allowed_actions_for_breaker(breaker, is_strike_freeze=is_strike_freeze)
            if breaker is not None and action not in allowed:
                raise ValueError(f"Action {action!r} is not allowed for breaker {breaker!r}")

            conn.execute("SELECT set_config('contentos.actor', %s, false)", (actor,))

            if action == "retry":
                if video_id is None:
                    raise ValueError("Retry requires a video_id on the alert")
                # Always go through the state machine's own retry function.
                machine.retry(conn, video_id)
                result_label = "Retry queued"
            elif action == "kill":
                if video_id is None:
                    raise ValueError("Kill requires a video_id on the alert")
                with conn.transaction():
                    conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
                    # Guarded by guard_video() and logged by log_video().
                    conn.execute(
                        "UPDATE videos SET state = 'killed', hold = NULL, hold_reason = NULL WHERE id = %s",
                        (video_id,),
                    )
                result_label = "Job killed"
            elif action == "pause_channel":
                if alert["channel_id"] is not None:
                    with conn.transaction():
                        conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
                        conn.execute(
                            "UPDATE channels SET autopilot = 'paused' WHERE id = %s",
                            (alert["channel_id"],),
                        )
                result_label = f"Paused {alert['brand_name'] or 'channel'}"
            elif action == "approve":
                if breaker == "provenance":
                    raise ValueError("Provenance holds cannot be approved")
                if video_id is not None:
                    if breaker == "brand_safety_or_claim":
                        with conn.transaction():
                            conn.execute(
                                """
                                UPDATE soak_checks
                                   SET resolved_at = now(), resolved_by = %s
                                 WHERE video_id = %s AND result = 'adverse' AND resolved_at IS NULL
                                """,
                                (actor, video_id),
                            )
                        machine.retry(conn, video_id)
                        result_label = "Approved (Studio checked)"
                    elif breaker == "spend_cap":
                        # The hold reason starts with the cap that tripped: "video cap", "day cap" or "month cap".
                        video = conn.execute(
                            "SELECT kind, hold_reason FROM videos WHERE id = %s", (video_id,)
                        ).fetchone()
                        period = (video["hold_reason"] or "").split(" ", 1)[0]
                        if period not in ("video", "day", "month"):
                            raise ValueError(f"Cannot tell which cap to raise: {video['hold_reason']}")
                        with conn.transaction():
                            conn.execute(
                                """
                                UPDATE spend_caps
                                   SET cap_usd = cap_usd + %s, raised_at = now()
                                 WHERE period = %s AND channel_id IS NULL AND (kind IS NULL OR kind = %s)
                                """,
                                ({"video": 2, "day": 5, "month": 25}[period], period, video["kind"]),
                            )
                        machine.retry(conn, video_id)
                        result_label = "Approved (one-time raise)"
                    elif breaker == "structural_approval":
                        with conn.transaction():
                            conn.execute(
                                "UPDATE videos SET human_approved_at = now() WHERE id = %s",
                                (video_id,),
                            )
                        machine.retry(conn, video_id)
                        result_label = "Approved"
                    elif breaker == "quality_floor":
                        machine.approve_quality_floor(conn, video_id)
                        result_label = "Approved (score accepted)"
                    else:
                        machine.retry(conn, video_id)
                        result_label = "Approved"
                else:
                    result_label = "Approved"
            else:
                result_label = f"Applied {action}"

            with conn.transaction():
                conn.execute(
                    """
                    UPDATE alert_events
                       SET status = 'actioned',
                           actioned_at = now(),
                           action = %s,
                           actor = %s
                     WHERE id = %s
                    """,
                    (action, actor, alert_id),
                )
            return result_label

    def undo_rsi_mutation(self, mutation_id: str, *, actor: str) -> str:
        with self._connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            row = conn.execute(
                """
                UPDATE rsi_mutations
                   SET status = 'rolled_back', rolled_back_at = now()
                 WHERE id = %s AND status = 'applied'
                RETURNING param_path, old_value
                """,
                (mutation_id,),
            ).fetchone()
            if row is None:
                existing = conn.execute(
                    "SELECT status, param_path FROM rsi_mutations WHERE id = %s",
                    (mutation_id,),
                ).fetchone()
                if existing is None:
                    raise ValueError(f"Mutation not found: {mutation_id}")
                return f"Already rolled back {existing['param_path']}"
            return f"Rolled back {row['param_path']} to {row['old_value']}"

    def get_home_data(
        self,
        store: PostgresOpsStore,
        *,
        object_store: Any | None = None,
        signed_url_ttl_seconds: int = 300,
    ) -> dict[str, Any]:
        """Build the Mobile Command Center JSON payload from PostgreSQL."""
        now = datetime.now(timezone.utc)
        with self._connect() as conn:
            frozen = self._has_active_strike_freeze(conn)
            ch_rows = conn.execute("SELECT autopilot FROM channels").fetchall()
            if frozen:
                hb_status = "frozen"
            elif any(r["autopilot"] != "paused" for r in ch_rows):
                hb_status = "running"
            else:
                hb_status = "paused"

            active_workers = conn.execute(
                "SELECT count(DISTINCT lease_owner) AS cnt FROM videos WHERE lease_owner IS NOT NULL AND lease_expires_at > now()"
            ).fetchone()["cnt"]

            mail_probe = conn.execute(
                """
                SELECT received_at
                  FROM owner_mail_events
                 WHERE category = 'heartbeat' AND dkim_pass = true
                 ORDER BY received_at DESC
                 LIMIT 1
                """
            ).fetchone()
            mail_alive = (
                mail_probe is not None
                and mail_probe["received_at"] >= now - timedelta(hours=24)
            )

            # Breakers (open + recent actioned)
            alert_rows = conn.execute(
                """
                SELECT ae.id, ae.dedupe_key, ae.breaker, ae.channel_id, c.brand_name AS channel_name,
                       ae.video_id, ae.title, ae.body, ae.status, ae.created_at, ae.delivered_at,
                       ae.actioned_at, ae.action, ae.actor
                  FROM alert_events ae
                  LEFT JOIN channels c ON c.id = ae.channel_id
                 ORDER BY (ae.status = 'open') DESC, ae.created_at DESC
                 LIMIT 20
                """
            ).fetchall()

            # Videos (enforcing the no-contradiction soak invariant!)
            video_rows = conn.execute(
                """
                SELECT v.id AS video_id, v.channel_id, c.brand_name AS channel_name,
                       v.kind, v.title, v.state, v.hold, v.hold_reason, v.privacy,
                       v.publish_slot_at, v.soak_until, v.duration_s, v.updated_at,
                       v.master_object_key,
                       (
                         SELECT a.object_key
                           FROM packaging_variants pv
                           JOIN asset_provenance a ON a.id = pv.thumbnail_asset_id
                          WHERE pv.video_id = v.id AND pv.is_selected
                          LIMIT 1
                       ) AS thumb_object_key,
                       COALESCE((
                         SELECT SUM(COALESCE(tl.actual_usd, tl.reserved_usd))
                           FROM token_ledger tl
                          WHERE tl.video_id = v.id AND tl.status <> 'released'
                       ), 0)::float8 AS cost_usd,
                       EXISTS (
                         SELECT 1 FROM soak_checks sc
                          WHERE sc.video_id = v.id AND sc.result = 'adverse' AND sc.resolved_at IS NULL
                       ) AS has_adverse_soak,
                       EXISTS (
                         SELECT 1 FROM alert_events ae
                          WHERE ae.video_id = v.id AND ae.status = 'open'
                            AND ae.breaker = 'brand_safety_or_claim'
                       ) AS has_open_claim_alert
                  FROM videos v
                  JOIN channels c ON c.id = v.channel_id
                 WHERE v.state NOT IN ('killed')
                 ORDER BY v.updated_at DESC
                 LIMIT 12
                """
            ).fetchall()

            video_ids_for_critique = [r["video_id"] for r in alert_rows] + [r["video_id"] for r in video_rows]
            failed_bars, critique_feedback = self._hold_critique_by_video(conn, video_ids_for_critique)

            breakers: list[dict[str, Any]] = []
            for r in alert_rows:
                allowed = allowed_actions_for_breaker(r["breaker"], is_strike_freeze=frozen)
                actions = (
                    store.ensure_alert_tokens(str(r["id"]), allowed)
                    if r["status"] == "open"
                    else []
                )
                breakers.append(
                    {
                        "id": str(r["id"]),
                        "dedupe_key": r["dedupe_key"],
                        "breaker": r["breaker"],
                        "channel_id": str(r["channel_id"]) if r["channel_id"] else None,
                        "channel_name": r["channel_name"],
                        "video_id": str(r["video_id"]) if r["video_id"] else None,
                        "title": r["title"],
                        "body": r["body"],
                        "failed_bars": failed_bars.get(str(r["video_id"]), []) if r["video_id"] else [],
                        "critique_feedback": (
                            critique_feedback.get(str(r["video_id"]), []) if r["video_id"] else []
                        ),
                        "status": r["status"],
                        "actions": actions,
                        "created_at": r["created_at"].isoformat(),
                        "delivered_at": r["delivered_at"].isoformat() if r["delivered_at"] else None,
                        "is_strike_freeze": frozen if r["breaker"] == "brand_safety_or_claim" else False,
                        "actioned_result": r["action"],
                        "actioned_at": r["actioned_at"].isoformat() if r["actioned_at"] else None,
                        "actioned_by": r["actor"],
                    }
                )

            jobs_by_stage: dict[str, int] = {}
            todays_videos: list[dict[str, Any]] = []
            for r in video_rows:
                stage = STATE_TO_STAGE.get(r["state"], "Packaging")
                jobs_by_stage[stage] = jobs_by_stage.get(stage, 0) + 1

                # Never contradict a hold or adverse soak signal!
                clean_soak = (
                    r["state"] in ("soaking", "ready")
                    and r["hold"] is None
                    and not r["has_adverse_soak"]
                    and not r["has_open_claim_alert"]
                )
                soak_signal_label = "No adverse signal detected" if clean_soak else None
                soak_evidence_level = (
                    ("api_and_mailbox" if mail_alive else "api_only")
                    if clean_soak
                    else None
                )

                raw_key = str(r["master_object_key"]).strip() if r["master_object_key"] else ""
                if not raw_key:
                    preview_url = None
                elif raw_key.startswith("/demo/"):
                    preview_url = raw_key
                elif object_store is not None:
                    preview_url = object_store.signed_get_url(
                        raw_key, ttl_seconds=signed_url_ttl_seconds
                    )
                else:
                    preview_url = raw_key if raw_key.startswith("/") else None
                # Only the demo clips use /demo posters; real videos use their signed object-store thumbnail.
                poster_url = None
                thumb_key = str(r["thumb_object_key"]).strip() if r["thumb_object_key"] else ""
                if raw_key.startswith("/demo/"):
                    poster_url = f"/demo/{'solar-sail' if 'solar-sail' in raw_key else 'lighthouse'}-poster.png"
                elif thumb_key and object_store is not None and object_store.exists(thumb_key):
                    poster_url = object_store.signed_get_url(
                        thumb_key, ttl_seconds=signed_url_ttl_seconds
                    )

                todays_videos.append(
                    {
                        "video_id": str(r["video_id"]),
                        "channel_id": str(r["channel_id"]),
                        "channel_name": r["channel_name"],
                        "kind": r["kind"],
                        "title": r["title"],
                        "state": r["state"],
                        "stage": stage,
                        "hold": r["hold"],
                        "hold_reason": r["hold_reason"],
                        "failed_bars": failed_bars.get(str(r["video_id"]), []) if r["hold"] else [],
                        "critique_feedback": (
                            critique_feedback.get(str(r["video_id"]), []) if r["hold"] else []
                        ),
                        "privacy": r["privacy"],
                        "publish_slot_at": (
                            r["publish_slot_at"].isoformat() if r["publish_slot_at"] else None
                        ),
                        "updated_at": r["updated_at"].isoformat(),
                        "cost_usd": float(r["cost_usd"]),
                        "duration_sec": (
                            int(round(float(r["duration_s"])))
                            if r["duration_s"] is not None
                            else (52 if r["kind"] != "long_form" else 614)
                        ),
                        "preview_url": preview_url,
                        "poster_url": poster_url,
                        "soak_evidence_level": soak_evidence_level,
                        "soak_signal_label": soak_signal_label,
                        "soak_ends_at": r["soak_until"].isoformat() if r["soak_until"] else None,
                    }
                )

            # Spend
            spend = self.get_spend_snapshot()
            top_video_rows = conn.execute(
                """
                SELECT v.id::text AS video_id, COALESCE(v.title, v.id::text) AS title,
                       c.brand_name AS channel_name,
                       SUM(COALESCE(tl.actual_usd, tl.reserved_usd))::float8 AS cost_usd
                  FROM token_ledger tl
                  JOIN videos v ON v.id = tl.video_id
                  JOIN channels c ON c.id = v.channel_id
                 WHERE tl.status <> 'released'
                 GROUP BY v.id, v.title, c.brand_name
                 ORDER BY cost_usd DESC
                 LIMIT 3
                """
            ).fetchall()

            # RSI mutations
            mut_rows = conn.execute(
                """
                SELECT m.id::text AS id, m.channel_id::text AS channel_id,
                       c.brand_name AS channel_name, m.param_path,
                       m.old_value, m.new_value, m.status,
                       m.metrics_before, m.applied_at, m.rolled_back_at, m.created_at
                  FROM rsi_mutations m
                  JOIN channels c ON c.id = m.channel_id
                 WHERE m.status IN ('applied', 'rolled_back')
                 ORDER BY COALESCE(m.applied_at, m.created_at) DESC
                 LIMIT 10
                """
            ).fetchall()

            rsi_mutations = []
            for m in mut_rows:
                reason = ""
                if isinstance(m["metrics_before"], dict):
                    reason = str(m["metrics_before"].get("reason", ""))
                if not reason:
                    reason = "Bounded micro-mutation applied by RSI controller."
                rsi_mutations.append(
                    {
                        "id": m["id"],
                        "channel_id": m["channel_id"],
                        "channel_name": m["channel_name"],
                        "param_path": m["param_path"],
                        "old_value": str(m["old_value"]),
                        "new_value": str(m["new_value"]),
                        "reason": reason,
                        "status": m["status"],
                        "applied_at": (m["applied_at"] or m["created_at"]).isoformat(),
                        "rolled_back_at": (
                            m["rolled_back_at"].isoformat() if m["rolled_back_at"] else None
                        ),
                    }
                )

            channel_list_rows = conn.execute(
                """
                SELECT id::text AS channel_id, brand_name, track::text AS track,
                       autopilot::text AS autopilot,
                       (youtube_channel_id IS NOT NULL AND autopilot_consent_at IS NULL) AS needs_consent
                  FROM channels
                 ORDER BY created_at DESC
                """
            ).fetchall()

            return {
                "mode": "live",
                "generated_at": now.isoformat(),
                "channels": [dict(c) for c in channel_list_rows],
                "heartbeat": {
                    "status": hb_status,
                    "updated_at": now.isoformat(),
                    "active_workers": int(active_workers),
                    "mail_path_alive": mail_alive,
                    "last_mail_check_at": (
                        mail_probe["received_at"].isoformat() if mail_probe else None
                    ),
                    "jobs_by_stage": jobs_by_stage,
                },
                "breakers": breakers,
                "todays_videos": todays_videos,
                "spend": {
                    "day_spent_usd": spend.day_spent_usd,
                    "day_cap_usd": spend.day_cap_usd,
                    "month_spent_usd": spend.month_spent_usd,
                    "month_cap_usd": spend.month_cap_usd,
                    "costliest_videos": [
                        {
                            "video_id": r["video_id"],
                            "title": r["title"],
                            "channel_name": r["channel_name"],
                            "cost_usd": float(r["cost_usd"]),
                        }
                        for r in top_video_rows
                    ],
                },
                "rsi_mutations": rsi_mutations,
            }
