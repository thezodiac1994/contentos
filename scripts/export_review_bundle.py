"""Export review_manifest.json for Gemini (master metadata, script, scene times) and upload to Drive.

Local use (needs DATABASE_URL and object store paths):

  set GDRIVE_SA_JSON=... & set GDRIVE_FOLDER_ID=...
  python scripts/export_review_bundle.py <video-id>

Writes ./review_manifest.json and uploads it to the Drive folder root (overwrites in place).
"""
from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

# Allow `python scripts/export_review_bundle.py` without installing scripts as a package.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gemini_review_staging import CODE_SUBDIR  # noqa: E402

from contentos.db import connect  # noqa: E402
from contentos.pipeline.ledger import media_dir  # noqa: E402
from contentos.pipeline.thumbnails import object_dir  # noqa: E402
from contentos.quality import script_rsi  # noqa: E402


def _master_metadata(conn, video_id: str) -> dict:
    v = conn.execute(
        "SELECT title, state::text, hold::text, master_object_key, master_sha256, duration_s "
        "FROM videos WHERE id = %s",
        (video_id,),
    ).fetchone()
    if not v:
        raise SystemExit(f"video not found: {video_id}")
    out = {
        "title": v["title"],
        "state": v["state"],
        "hold": v["hold"],
        "master_object_key": v["master_object_key"],
        "master_sha256": v["master_sha256"],
        "duration_s": float(v["duration_s"]) if v["duration_s"] is not None else None,
        "canonical_master_path": None,
        "canonical_master_exists": False,
        "audio_m4a_path": str((media_dir(video_id) / "audio.m4a").resolve()),
    }
    if v["master_object_key"]:
        path = object_dir() / v["master_object_key"]
        out["canonical_master_path"] = str(path.resolve())
        out["canonical_master_exists"] = path.is_file()
    return out


def _scene_script(conn, video_id: str) -> dict:
    rev = conn.execute(
        "SELECT coalesce(max(revision), 0) AS r FROM scenes WHERE video_id = %s", (video_id,)
    ).fetchone()["r"]
    rows = conn.execute(
        "SELECT scene_no, start_s, end_s, composition_id, narration, props, citations "
        "FROM scenes WHERE video_id = %s AND revision = %s ORDER BY scene_no",
        (video_id, rev),
    ).fetchall()
    scenes = []
    for r in rows:
        scenes.append(
            {
                "scene_no": r["scene_no"],
                "start_s": float(r["start_s"]),
                "end_s": float(r["end_s"]),
                "composition_id": r["composition_id"],
                "narration": r["narration"],
                "props": r["props"],
                "citations": r["citations"],
            }
        )
    packet = conn.execute(
        "SELECT prompt, response, received_at FROM gemini_packets "
        "WHERE video_id = %s AND step = 'scene_script' AND response IS NOT NULL "
        "ORDER BY received_at DESC NULLS LAST LIMIT 1",
        (video_id,),
    ).fetchone()
    gemini_response = None
    if packet and packet["response"] is not None:
        gemini_response = packet["response"]
        if isinstance(gemini_response, str):
            try:
                gemini_response = json.loads(gemini_response)
            except json.JSONDecodeError:
                pass
    return {
        "revision": rev,
        "scenes": scenes,
        "gemini_scene_script_packet": gemini_response,
        "gemini_packet_at": packet["received_at"].isoformat() if packet and packet["received_at"] else None,
    }


def _key_timestamps(scenes: list[dict]) -> list[dict]:
    out = [{"label": "hook_window_end", "t_s": 30.0, "note": "Title/thumbnail promise check"}]
    for s in scenes:
        out.append(
            {
                "label": f"scene_{s['scene_no']}_{s['composition_id']}_start",
                "t_s": s["start_s"],
                "scene_no": s["scene_no"],
                "composition_id": s["composition_id"],
            }
        )
    return out


def build_manifest(video_id: str) -> dict:
    with connect() as conn:
        channel = conn.execute(
            "SELECT c.brand_name FROM videos v JOIN channels c ON c.id = v.channel_id WHERE v.id = %s",
            (video_id,),
        ).fetchone()
        master = _master_metadata(conn, video_id)
        script = _scene_script(conn, video_id)
        bible = conn.execute(
            "SELECT c.bible FROM videos v JOIN show_bible_versions c ON c.id = v.show_bible_version_id "
            "WHERE v.id = %s",
            (video_id,),
        ).fetchone()
    target_wpm = float((bible["bible"] if bible else {}).get("target_wpm") or 160)
    scorecard = script_rsi.scorecard_from_manifest(
        {"video_id": video_id, "revision": script["revision"], "scenes": script["scenes"]},
        target_wpm=target_wpm,
    )
    return {
        "video_id": video_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "channel": channel["brand_name"] if channel else None,
        "drive_code_subdirectory": CODE_SUBDIR,
        "gemini_review_doc": "docs/gemini-video-review.md",
        "master": master,
        "scene_script": script,
        "key_timestamps": _key_timestamps(script["scenes"]),
        "rsi_scorecard": scorecard,
        "qc_notes": (
            "Open canonical_master_path for QC, not the largest file under render/. "
            "Code sync lives in the Drive subfolder named in drive_code_subdirectory."
        ),
    }


def main() -> None:
    argv = sys.argv[1:]
    local_only = False
    if argv and argv[-1] in ("--local-only", "--no-upload"):
        local_only = True
        argv = argv[:-1]
    if len(argv) != 1:
        print(
            "usage: python scripts/export_review_bundle.py <video-id> [--local-only]",
            file=sys.stderr,
        )
        print("  --local-only  write review_manifest.json only (no GDRIVE_* env)", file=sys.stderr)
        raise SystemExit(2)
    video_id = argv[0]
    manifest = build_manifest(video_id)
    payload = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
    out = Path("review_manifest.json")
    out.write_bytes(payload)
    print("wrote", out.resolve())
    if local_only:
        print("(skipped Drive upload; set GDRIVE_SA_JSON + GDRIVE_FOLDER_ID to upload)")
        return
    from gdrive_review import drive_service, folder_id, upload_bytes

    service = drive_service()
    fid = folder_id()
    upload_bytes(service, fid, "review_manifest.json", payload)
    print("uploaded review_manifest.json to Drive folder", fid)


if __name__ == "__main__":
    main()