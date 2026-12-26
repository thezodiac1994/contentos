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
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "workers") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "workers"))

from contentos.db import connect  # noqa: E402
from contentos.pipeline.pipeline_wiring import cut_scenes_to_wiring  # noqa: E402


def visual_cue_count(composition_id: str, props: dict[str, Any] | None) -> int:
    """Heuristic count of distinct visual beats in a scene (for static-hold estimation)."""
    p = props or {}
    cid = composition_id or ""
    if cid == "ProcessSteps":
        return max(1, len(p.get("steps") or []))
    if cid == "ComparisonTable":
        rows = p.get("rows") or []
        cols = p.get("columns") or []
        return max(1, len(rows), len(cols))
    if cid == "MapJourney":
        return max(1, len(p.get("stops") or p.get("nodes") or []))
    if cid in ("DiagramBuild", "AnnotatedIllustration"):
        n = len(p.get("callouts") or p.get("layers") or p.get("parts") or p.get("elements") or [])
        return max(1, n, len(p.get("readouts") or []))
    if cid == "KineticType":
        return max(1, len(p.get("lines") or p.get("events") or []))
    if cid == "RouteTrace":
        return max(1, len(p.get("places") or []))
    for key in ("bullets", "beats", "events", "nodes"):
        items = p.get(key) or []
        if items:
            return max(1, len(items))
    return 1


def estimate_max_static_hold_s(duration_s: float, visual_cue_count: int) -> float:
    """Upper-bound static segment length when cues are evenly spread across the scene."""
    if duration_s <= 0:
        return 0.0
    return round(duration_s / max(1, visual_cue_count), 2)


def enrich_scene_for_eval(
    scene: dict[str, Any],
    *,
    composition_id: str,
    props: dict[str, Any] | None,
) -> None:
    cues = visual_cue_count(composition_id, props)
    duration = float(scene.get("duration_s") or 0.0)
    scene["max_static_hold_s"] = estimate_max_static_hold_s(duration, cues)
    scene["state_changes"] = max(0, cues - 1)
    scene["remotion_props"] = dict(props or {})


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
            "SELECT scene_no, start_s, end_s, composition_id, narration, sfx, citations, props "
            "FROM scenes WHERE video_id = %s AND revision = %s ORDER BY scene_no",
            (video_id, revision),
        ).fetchall()
    if not rows:
        raise SystemExit(f"No scenes for video {video_id} revision {revision}")
    raw = [dict(r) for r in rows]
    wired = cut_scenes_to_wiring(raw, target_wpm=wpm)
    by_no = {int(r["scene_no"]): r for r in raw}
    for scene in wired:
        row = by_no[int(scene["scene_no"])]
        enrich_scene_for_eval(
            scene,
            composition_id=str(row.get("composition_id") or ""),
            props=row.get("props"),
        )
    return {
        "episode_id": f"{video_id}-rev{revision}",
        "revision": revision,
        "scenes": wired,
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