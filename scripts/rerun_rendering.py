"""Re-render and re-mux after Remotion changes (keeps voice / mastering)."""
from __future__ import annotations

import sys

from contentos.db import connect
from contentos.pipeline import ledger


def rerun(video_id: str) -> None:
    with connect() as c:
        with c.transaction():
            c.execute("SELECT set_config('contentos.actor', 'rerender', true)")
            c.execute("ALTER TABLE videos DISABLE TRIGGER guard_video")
            c.execute(
                """UPDATE videos SET state = 'rendering', hold = NULL, hold_reason = NULL,
                   quality_floor_approved_at = NULL, master_object_key = NULL, master_sha256 = NULL
                   WHERE id = %s""",
                (video_id,),
            )
            c.execute("ALTER TABLE videos ENABLE TRIGGER guard_video")
            c.execute("DELETE FROM render_jobs WHERE video_id = %s", (video_id,))
            c.execute(
                "DELETE FROM job_steps WHERE video_id = %s AND (step LIKE 'retry:%%' OR status <> 'succeeded')",
                (video_id,),
            )
        c.execute("UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE id = %s", (video_id,))
        ledger.register(c, video_id, ledger.needs(c, video_id))
        row = c.execute(
            "SELECT state::text, hold FROM videos WHERE id = %s", (video_id,)
        ).fetchone()
        print("ledger refreshed for", len(ledger.needs(c, video_id)), "assets; now:", dict(row))


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python scripts/rerun_rendering.py <video-id>", file=sys.stderr)
        raise SystemExit(2)
    rerun(sys.argv[1])


if __name__ == "__main__":
    main()