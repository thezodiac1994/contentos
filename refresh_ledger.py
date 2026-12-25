"""Re-register asset ledger rows after Remotion/renderer changes (no re-voice or re-mux).

When packages/remotion/src changes, Picture recipe hashes change. rerun_rendering skips
mastering, so video_assets can miss rows until this runs.

  python refresh_ledger.py <video-id>
"""
from __future__ import annotations

import sys

from contentos.db import connect
from contentos.pipeline import ledger
from contentos.pipeline.machine import retry, wake_backoff


def refresh(video_id: str) -> None:
    with connect() as c:
        items = ledger.needs(c, video_id)
        ledger.register(c, video_id, items)
        print("registered", len(items), "ledger needs (recipes, voice, fonts, …)")
        retry(c, video_id)
        wake_backoff(c, video_id)
        c.execute(
            "UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE id = %s",
            (video_id,),
        )
        row = c.execute(
            "SELECT state::text, hold::text, hold_reason FROM videos WHERE id = %s",
            (video_id,),
        ).fetchone()
        print("now:", dict(row))


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python refresh_ledger.py <video-id>", file=sys.stderr)
        raise SystemExit(2)
    refresh(sys.argv[1])


if __name__ == "__main__":
    main()