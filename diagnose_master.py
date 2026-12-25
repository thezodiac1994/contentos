"""Compare DB master, on-disk MP4s, and audio.m4a for one video."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from contentos.db import connect
from contentos.pipeline.ledger import media_dir
from contentos.pipeline.thumbnails import object_dir


def main() -> None:
    if len(sys.argv) != 2:
        print("usage: python diagnose_master.py <video-id>", file=sys.stderr)
        raise SystemExit(2)
    vid = sys.argv[1]
    root = media_dir(vid)
    audio = root / "audio.m4a"

    with connect() as c:
        v = c.execute(
            "SELECT master_object_key, master_sha256, state::text, hold::text FROM videos WHERE id = %s",
            (vid,),
        ).fetchone()

    print("database:")
    print("  master_object_key:", v["master_object_key"])
    print("  master_sha256:", v["master_sha256"])
    print("  state / hold:", v["state"], v["hold"])

    if audio.is_file():
        print("audio.m4a:", audio, "size", audio.stat().st_size)
        print("  mtime:", datetime.fromtimestamp(audio.stat().st_mtime))
    else:
        print("audio.m4a: MISSING")

    render = root / "render"
    if not render.is_dir():
        print("no render/ dir")
        return

    mp4s = sorted(render.rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    print(f"\nrender mp4s ({len(mp4s)}), newest first:")
    for p in mp4s[:8]:
        if ".part." in p.name:
            continue
        print(f"  {p.name}")
        print(f"    mtime {datetime.fromtimestamp(p.stat().st_mtime)}  size {p.stat().st_size}")

    if v["master_sha256"]:
        match = [p for p in mp4s if p.stem == v["master_sha256"] or v["master_sha256"] in p.name]
        if match:
            print("\ncurrent master sha file on disk:", match[0])
        else:
            print("\nWARN: no render file matching master_sha256", v["master_sha256"])
            print("  Opening largest MP4 may be an OLD master.")

    biggest = max(
        (p for p in mp4s if ".part." not in p.name),
        key=lambda p: p.stat().st_size,
        default=None,
    )
    if biggest:
        print("\nlargest mp4 (often STALE — do not use for QC):", biggest)

    key = v["master_object_key"]
    if key:
        master_path = object_dir() / key
        if master_path.is_file():
            print("\nPLAY THIS MASTER:")
            print(" ", master_path.resolve())
            print("  mtime:", datetime.fromtimestamp(master_path.stat().st_mtime))
        else:
            print("\nWARN: master_object_key not on disk:", key)


if __name__ == "__main__":
    main()