#!/usr/bin/env python3
"""Export a video revision from Postgres into eval_episode_delta JSON shape.

Requires DATABASE_URL (and CONTENTOS_DB_SCHEMA when using Supabase).

Examples:
    python scripts/export_eval_manifest.py 877c549c-00ea-4eae-9abe-45ba483ae357 \\
        --revision 17 -o out/eval/pilot_877_rev17.json
    python scripts/export_eval_manifest.py 877c549c-00ea-4eae-9abe-45ba483ae357 \\
        --latest -o out/eval/pilot_877_latest.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "workers") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "workers"))

from contentos.db import connect  # noqa: E402
from contentos.pipeline.pipeline_wiring import cut_scenes_to_wiring  # noqa: E402


def _target_wpm(conn, video_id: str) -> float:
    row = conn.execute(
        "SELECT sbv.bible FROM videos v "
        "JOIN show_bible_versions sbv ON sbv.id = v.show_bible_version_id "
        "WHERE v.id = %s",
        (video_id,),
    ).fetchone()
    bible = (row["bible"] if row else None) or {}
    return float(bible.get("target_wpm") or 160.0)


def export_revision(video_id: str, revision: int) -> dict:
    with connect() as conn:
        wpm = _target_wpm(conn, video_id)
        rows = conn.execute(
            "SELECT scene_no, start_s, end_s, composition_id, narration, sfx, citations "
            "FROM scenes WHERE video_id = %s AND revision = %s ORDER BY scene_no",
            (video_id, revision),
        ).fetchall()
    if not rows:
        raise SystemExit(f"No scenes for video {video_id} revision {revision}")
    return {
        "episode_id": f"{video_id}-rev{revision}",
        "revision": revision,
        "scenes": cut_scenes_to_wiring([dict(r) for r in rows], target_wpm=wpm),
    }


def latest_revision(video_id: str) -> int:
    with connect() as conn:
        return int(
            conn.execute(
                "SELECT coalesce(max(revision), 0) AS r FROM scenes WHERE video_id = %s",
                (video_id,),
            ).fetchone()["r"]
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video_id", help="Video UUID")
    rev = parser.add_mutually_exclusive_group(required=True)
    rev.add_argument("--revision", type=int, help="Exact scene revision to export")
    rev.add_argument("--latest", action="store_true", help="Use max(revision) in scenes")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output JSON path (e.g. out/eval/pilot_877_rev17.json)",
    )
    args = parser.parse_args(argv)
    revision = latest_revision(args.video_id) if args.latest else int(args.revision)
    manifest = export_revision(args.video_id, revision)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"wrote {args.output} ({len(manifest['scenes'])} scenes, revision {revision})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())