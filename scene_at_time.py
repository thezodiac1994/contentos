"""Which script scene covers a timestamp in the finished video."""
import sys
from contentos.db import connect


def main() -> None:
    if len(sys.argv) != 3:
        print("usage: python scene_at_time.py <video-id> <seconds>", file=sys.stderr)
        raise SystemExit(2)
    vid, t = sys.argv[1], float(sys.argv[2])
    with connect() as c:
        rev = c.execute(
            "SELECT max(revision) AS r FROM scenes WHERE video_id = %s", (vid,)
        ).fetchone()["r"]
        rows = c.execute(
            "SELECT scene_no, start_s, end_s, composition_id, left(narration, 80) AS narration "
            "FROM scenes WHERE video_id = %s AND revision = %s ORDER BY scene_no",
            (vid, rev),
        ).fetchall()
    for r in rows:
        if r["start_s"] <= t < r["end_s"]:
            print("time", t, "-> scene", r["scene_no"])
            print("  window:", r["start_s"], "-", r["end_s"], "s")
            print("  composition:", r["composition_id"])
            print("  narration:", r["narration"], "...")
            return
    print("no scene at", t, "s (rev", rev, ")")


if __name__ == "__main__":
    main()