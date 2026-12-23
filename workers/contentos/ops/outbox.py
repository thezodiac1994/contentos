"""Alert outbox sweeper: delivers undelivered DB alert_events to the configured OpsChannel."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

import psycopg

from contentos import db
from contentos.ops.models import AlertContract
from contentos.ops.service import OpsService


def deliver_pending_alerts(
    conn: psycopg.Connection,
    service: OpsService,
    chat_id: str,
    *,
    limit: int = 20,
) -> int:
    """Deliver all open, undelivered breaker alerts from `alert_events` and stamp `delivered_at`."""
    delivered = 0
    with conn.transaction():
        rows = conn.execute(
            """
            SELECT ae.id, ae.dedupe_key, ae.breaker, ae.channel_id, c.brand_name AS channel_name,
                   ae.video_id, ae.title, ae.body, ae.status, ae.created_at, ae.delivered_at
              FROM alert_events ae
              LEFT JOIN channels c ON c.id = ae.channel_id
             WHERE ae.delivered_at IS NULL
               AND ae.status = 'open'
               AND ae.breaker IS NOT NULL
             ORDER BY ae.created_at ASC
             LIMIT %s
             FOR NO KEY UPDATE OF ae SKIP LOCKED
            """,
            (limit,),
        ).fetchall()

        is_strike_freeze = (
            conn.execute(
                """
                SELECT 1
                  FROM channel_incidents
                 WHERE resolved_at IS NULL
                   AND (frozen_until IS NULL OR frozen_until > now())
                 LIMIT 1
                """
            ).fetchone()
            is not None
        )

        for r in rows:
            alert = AlertContract(
                id=r["id"],
                dedupe_key=r["dedupe_key"],
                breaker=r["breaker"],
                channel_id=r["channel_id"],
                channel_name=r["channel_name"],
                video_id=r["video_id"],
                title=r["title"],
                body=r["body"],
                status=r["status"],
                actions=[],
                created_at=r["created_at"],
                delivered_at=r["delivered_at"],
            )
            service.send_breaker_alert(
                chat_id,
                alert,
                is_strike_freeze=is_strike_freeze,
            )
            conn.execute(
                "UPDATE alert_events SET delivered_at = %s WHERE id = %s",
                (datetime.now(timezone.utc), r["id"]),
            )
            delivered += 1
    return delivered


log = logging.getLogger("contentos.ops")


class AlertOutboxWorker:
    """Background sweeper polling `alert_events` for undelivered holds."""

    def __init__(
        self,
        db_url: str | None,
        service: OpsService,
        chat_id: str,
        *,
        poll_interval_s: float = 1.0,
    ) -> None:
        self._db_url = db_url
        self._service = service
        self._chat_id = chat_id
        self._poll_interval_s = poll_interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                with db.connect(self._db_url) as conn:
                    deliver_pending_alerts(conn, self._service, self._chat_id)
            except Exception:
                log.exception("alert delivery failed; will retry")
            self._stop.wait(self._poll_interval_s)
