"""Re-render and re-mux after Remotion changes (keeps voice / mastering)."""
from __future__ import annotations

import sys

from contentos.db import connect


def rerun(video_id: str) -> None:
    with connect() as c:
        with c.transaction():
            c.execute("SELECT set_config('contentos.actor', 'rerender', true)")
            c.execute(
                """UPDATE videos SET state = 'rendering', hold = NULL, hold_reason = NULL,
                   master_object_key = NULL, master_sha256 = NULL WHERE id = %s""",
                (video_id,),
            )
        row = c.execute(
            "SELECT state::text, hold FROM videos WHERE id = %s", (video_id,)
        ).fetchone()
        print("now:", dict(row))


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python scripts/rerun_rendering.py <video-id>", file=sys.stderr)
        raise SystemExit(2)
    rerun(sys.argv[1])


if __name__ == "__main__":
    main()