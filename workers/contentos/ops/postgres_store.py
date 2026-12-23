"""PostgreSQL-backed single-use action token store using the ops_actions table."""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from contentos import db
from contentos.ops.models import ActionKind
from contentos.ops.store import ActionTokenRecord, ConsumeOutcome


class PostgresOpsStore:
    """Stores single-use action tokens in Postgres `ops_actions` so idempotency survives restarts."""

    def __init__(self, db_url: str | None = None) -> None:
        self._db_url = db_url

    def _connect(self):
        return db.connect(self._db_url)

    @staticmethod
    def _decode_action(token: str, db_action: str) -> ActionKind | Literal["confirm_kill", "cancel_kill"]:
        if token.startswith("ck_"):
            return "confirm_kill"
        if token.startswith("xk_"):
            return "cancel_kill"
        return db_action  # type: ignore[return-value]

    def issue_token(
        self,
        *,
        alert_id: str | None,
        action: ActionKind | Literal["confirm_kill", "cancel_kill"],
        ttl_hours: int = 72,
        target_channel: str | None = None,
        undo_operation: str | None = None,
        undo_target_id: str | None = None,
        now: datetime | None = None,
    ) -> ActionTokenRecord:
        issued_at = now or datetime.now(timezone.utc)
        expires_at = issued_at + timedelta(hours=ttl_hours)

        if action == "confirm_kill":
            token = "ck_" + secrets.token_urlsafe(21)  # 31 chars, fits 16..48 and <=64B
            db_action = "kill"
        elif action == "cancel_kill":
            token = "xk_" + secrets.token_urlsafe(21)
            db_action = "kill"
        else:
            token = secrets.token_urlsafe(24)  # 32 chars
            db_action = action

        with self._connect() as conn, conn.transaction():
            resolved_alert_id = alert_id
            if resolved_alert_id is None:
                meta = json.dumps(
                    {
                        "target_channel": target_channel,
                        "undo_operation": undo_operation,
                        "undo_target_id": undo_target_id,
                    }
                )
                row = conn.execute(
                    """
                    INSERT INTO alert_events (dedupe_key, breaker, title, body, status)
                    VALUES (%s, NULL, %s, %s, 'actioned')
                    RETURNING id
                    """,
                    (f"ops-cmd:{uuid4()}", f"Command {action}", meta),
                ).fetchone()
                assert row is not None
                resolved_alert_id = str(row["id"])

            conn.execute(
                """
                INSERT INTO ops_actions (token, alert_id, action, expires_at)
                VALUES (%s, %s, %s, %s)
                """,
                (token, resolved_alert_id, db_action, expires_at),
            )

        return ActionTokenRecord(
            token=token,
            alert_id=resolved_alert_id,
            action=action,
            expires_at=expires_at,
            target_channel=target_channel,
            undo_operation=undo_operation,
            undo_target_id=undo_target_id,
        )

    def _hydrate_record(self, conn, row: dict) -> ActionTokenRecord:
        token = row["token"]
        alert_id = str(row["alert_id"])
        decoded_action = self._decode_action(token, row["action"])
        target_channel: str | None = None
        undo_operation: str | None = None
        undo_target_id: str | None = None

        alert_row = conn.execute(
            """
            SELECT ae.breaker, ae.body, c.brand_name
              FROM alert_events ae
              LEFT JOIN channels c ON c.id = ae.channel_id
             WHERE ae.id = %s
            """,
            (alert_id,),
        ).fetchone()
        if alert_row is not None:
            target_channel = alert_row["brand_name"]
            if alert_row["breaker"] is None and alert_row["body"]:
                try:
                    meta = json.loads(alert_row["body"])
                    if isinstance(meta, dict):
                        target_channel = meta.get("target_channel") or target_channel
                        undo_operation = meta.get("undo_operation")
                        undo_target_id = meta.get("undo_target_id")
                except json.JSONDecodeError:
                    pass

        return ActionTokenRecord(
            token=token,
            alert_id=alert_id,
            action=decoded_action,
            expires_at=row["expires_at"],
            used_at=row["used_at"],
            used_by=row["used_by"],
            target_channel=target_channel,
            undo_operation=undo_operation,
            undo_target_id=undo_target_id,
        )

    def get_token(self, token: str) -> ActionTokenRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT token, alert_id, action, expires_at, used_at, used_by FROM ops_actions WHERE token = %s",
                (token,),
            ).fetchone()
            if row is None:
                return None
            return self._hydrate_record(conn, row)

    def consume_token(
        self,
        token: str,
        *,
        actor: str,
        now: datetime | None = None,
    ) -> tuple[ConsumeOutcome, ActionTokenRecord | None]:
        current = now or datetime.now(timezone.utc)
        with self._connect() as conn, conn.transaction():
            consumed = conn.execute(
                """
                UPDATE ops_actions
                   SET used_at = %s, used_by = %s
                 WHERE token = %s AND used_at IS NULL AND expires_at > %s
                RETURNING token, alert_id, action, expires_at, used_at, used_by
                """,
                (current, actor, token, current),
            ).fetchone()
            if consumed is not None:
                return ("consumed", self._hydrate_record(conn, consumed))

            existing = conn.execute(
                "SELECT token, alert_id, action, expires_at, used_at, used_by FROM ops_actions WHERE token = %s",
                (token,),
            ).fetchone()
            if existing is None:
                return ("not_found", None)
            record = self._hydrate_record(conn, existing)
            if existing["used_at"] is not None:
                return ("already_used", record)
            return ("expired", record)

    def mark_alert_tokens_used(
        self,
        alert_id: str,
        *,
        actor: str,
        now: datetime | None = None,
    ) -> None:
        current = now or datetime.now(timezone.utc)
        with self._connect() as conn, conn.transaction():
            conn.execute(
                """
                UPDATE ops_actions
                   SET used_at = %s, used_by = %s
                 WHERE alert_id = %s AND used_at IS NULL
                """,
                (current, actor, alert_id),
            )

    def ensure_alert_tokens(
        self,
        alert_id: str,
        actions: list[ActionKind],
        *,
        ttl_hours: int = 72,
    ) -> list[dict[str, str]]:
        """Return active unused tokens for an open alert, issuing any missing ones."""
        now = datetime.now(timezone.utc)
        with self._connect() as conn, conn.transaction():
            rows = conn.execute(
                """
                SELECT action, token
                  FROM ops_actions
                 WHERE alert_id = %s AND used_at IS NULL AND expires_at > %s
                   AND token NOT LIKE 'ck_%%' AND token NOT LIKE 'xk_%%'
                """,
                (alert_id, now),
            ).fetchall()
            by_action = {r["action"]: r["token"] for r in rows}
            result: list[dict[str, str]] = []
            for act in actions:
                tok = by_action.get(act)
                if tok is None:
                    tok = secrets.token_urlsafe(24)
                    conn.execute(
                        """
                        INSERT INTO ops_actions (token, alert_id, action, expires_at)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (tok, alert_id, act, now + timedelta(hours=ttl_hours)),
                    )
                result.append({"action": act, "token": tok})
            return result
