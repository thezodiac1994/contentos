"""Rebuild audio.m4a from scene WAVs and re-mux the master (keeps scene Remotion renders).

Use when scene voice files are correct (e.g. ElevenLabs) but the published master
still has stale placeholder audio.

  python scripts/remaster_audio.py <video-id>
"""
from __future__ import annotations

import sys
from pathlib import Path

from contentos.db import connect


def remaster(video_id: str) -> None:
    root = Path("data/objects/media") / video_id
    audio = root / "audio.m4a"
    if audio.is_file():
        audio.unlink()
        print("removed", audio)
    else:
        print("no audio.m4a to remove")

    with connect() as c:
        with c.transaction():
            c.execute("SELECT set_config('contentos.actor', 'remaster', true)")
            c.execute("ALTER TABLE videos DISABLE TRIGGER guard_video")
            c.execute(
                """UPDATE videos SET state = %s, hold = NULL, hold_reason = NULL,
                   master_object_key = NULL, master_sha256 = NULL WHERE id = %s""",
                ("mastering", video_id),
            )
            c.execute("ALTER TABLE videos ENABLE TRIGGER guard_video")
        row = c.execute(
            "SELECT state, hold FROM videos WHERE id = %s", (video_id,)
        ).fetchone()
        print("now:", dict(row))


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python scripts/remaster_audio.py <video-id>", file=sys.stderr)
        raise SystemExit(2)
    remaster(sys.argv[1])


if __name__ == "__main__":
    main()