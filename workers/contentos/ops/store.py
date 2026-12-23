"""Single-use, time-bounded action token store for idempotent mobile taps."""

from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol

from contentos.ops.models import ActionKind

ConsumeOutcome = Literal["consumed", "already_used", "expired", "not_found"]


@dataclass
class ActionTokenRecord:
    """Mirrors the ops_actions table in ARCHITECTURE.md Appendix A."""

    token: str
    alert_id: str | None
    action: ActionKind | Literal["confirm_kill", "cancel_kill"]
    expires_at: datetime
    used_at: datetime | None = None
    used_by: str | None = None
    target_channel: str | None = None
    undo_operation: str | None = None
    undo_target_id: str | None = None


class OpsStore(Protocol):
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
        ...

    def get_token(self, token: str) -> ActionTokenRecord | None:
        ...

    def consume_token(
        self,
        token: str,
        *,
        actor: str,
        now: datetime | None = None,
    ) -> tuple[ConsumeOutcome, ActionTokenRecord | None]:
        ...

    def mark_alert_tokens_used(
        self,
        alert_id: str,
        *,
        actor: str,
        now: datetime | None = None,
    ) -> None:
        ...


class InMemoryOpsStore:
    """Thread-safe in-memory token store (seam for Postgres ops_actions)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, ActionTokenRecord] = {}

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
        # 24 random bytes -> 32 URL-safe chars: fits 16..48 contract and Telegram's 64-byte cap.
        token = secrets.token_urlsafe(24)
        record = ActionTokenRecord(
            token=token,
            alert_id=alert_id,
            action=action,
            expires_at=issued_at + timedelta(hours=ttl_hours),
            target_channel=target_channel,
            undo_operation=undo_operation,
            undo_target_id=undo_target_id,
        )
        with self._lock:
            self._tokens[token] = record
        return record

    def get_token(self, token: str) -> ActionTokenRecord | None:
        with self._lock:
            return self._tokens.get(token)

    def consume_token(
        self,
        token: str,
        *,
        actor: str,
        now: datetime | None = None,
    ) -> tuple[ConsumeOutcome, ActionTokenRecord | None]:
        current = now or datetime.now(timezone.utc)
        with self._lock:
            record = self._tokens.get(token)
            if record is None:
                return ("not_found", None)
            if record.used_at is not None:
                return ("already_used", record)
            if current > record.expires_at:
                return ("expired", record)
            record.used_at = current
            record.used_by = actor
            return ("consumed", record)

    def mark_alert_tokens_used(
        self,
        alert_id: str,
        *,
        actor: str,
        now: datetime | None = None,
    ) -> None:
        current = now or datetime.now(timezone.utc)
        with self._lock:
            for record in self._tokens.values():
                if record.alert_id == alert_id and record.used_at is None:
                    record.used_at = current
                    record.used_by = actor
