"""The last script accepted for a video, kept across input-hash changes and rewrite rounds."""
from __future__ import annotations

import logging
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from contentos.pipeline import diagrams
from contentos.router.router import digest

log = logging.getLogger("contentos.pipeline")


def store_accepted_script(conn: psycopg.Connection, video_id, script: dict) -> None:
    """Keep the accepted draft on the video, keyed by video id rather than the Gemini input id."""
    conn.execute("UPDATE videos SET last_accepted_script = %s WHERE id = %s", (Jsonb(script), video_id))


def packet_script_accepted(conn: psycopg.Connection, video_id) -> bool:
    """True once a person has pasted a scene_script packet for this video."""
    return conn.execute(
        "SELECT 1 FROM gemini_packets WHERE video_id = %s AND step = 'scene_script' AND response IS NOT NULL LIMIT 1",
        (video_id,)).fetchone() is not None


def retained_script(conn: psycopg.Connection, video_id) -> dict | None:
    row = conn.execute("SELECT last_accepted_script FROM videos WHERE id = %s", (video_id,)).fetchone()
    script = row["last_accepted_script"] if row else None
    return script if isinstance(script, dict) and script.get("scenes") else None


def previous_draft_from_retained(script: dict) -> list[dict]:
    """Draft-shaped scenes the next rewrite must keep unless the new prompt changes them."""
    previous = []
    for scene in script["scenes"]:
        previous.append({
            "composition_id": scene["composition_id"],
            "narration": scene["narration"],
            "props": diagrams.as_draft(scene["composition_id"], scene.get("props") or {}),
            "citations": scene.get("citations") or [],
            "calculations": scene.get("calculations") or [],
            **({} if scene.get("sfx") is None else {"sfx": scene["sfx"]}),
        })
    return previous


def draft_from_scenes(conn: psycopg.Connection, video_id, revision: int) -> list[dict]:
    previous = conn.execute(
        "SELECT scene_no, composition_id, narration, props, citations, sfx FROM scenes "
        "WHERE video_id = %s AND revision = %s ORDER BY scene_no", (video_id, revision)).fetchall()
    calculations = conn.execute(
        "SELECT output FROM job_steps WHERE video_id = %s AND step = 'calculations' AND status = 'succeeded' "
        "AND input_hash IS NOT NULL ORDER BY finished_at DESC NULLS LAST LIMIT 1", (video_id,)).fetchone()
    by_scene = calculations["output"] if calculations and isinstance(calculations["output"], dict) else {}
    drafted = []
    for scene in previous:
        citations = [c["url"] if isinstance(c, dict) else c for c in (scene["citations"] or [])]
        drafted.append({
            "composition_id": scene["composition_id"],
            "narration": scene["narration"],
            "props": diagrams.as_draft(scene["composition_id"], scene["props"]),
            "citations": citations,
            "calculations": by_scene.get(str(scene["scene_no"]), []),
            **({} if scene["sfx"] is None else {"sfx": scene["sfx"]}),
        })
    return drafted


def materialize_retained_script(conn: psycopg.Connection, video: dict, places, target_wpm: float) -> bool:
    """Write the retained script into scenes so downstream stages read it as the active draft."""
    script = retained_script(conn, video["id"])
    if not script:
        return False
    revision = conn.execute(
        "SELECT COALESCE(max(revision), 0) AS r FROM scenes WHERE video_id = %s", (video["id"],)).fetchone()["r"]
    topic = conn.execute("SELECT sources FROM topics WHERE id = %s", (video["topic_id"],)).fetchone()
    sources = {s["url"]: s for s in (topic["sources"] if topic else []) if s.get("url")}
    clock = 0.0
    calculations: dict[str, Any] = {}
    with conn.transaction():
        conn.execute("DELETE FROM scenes WHERE video_id = %s AND revision = %s", (video["id"], revision))
        for number, scene in enumerate(script["scenes"], 1):
            narration = scene["narration"]
            end = clock + max(3.0, len(narration.split()) / target_wpm * 60)
            citations = [{"title": sources[u]["title"] if u in sources else "unknown source", "url": u}
                         if not isinstance(u, dict) else u
                         for u in (scene.get("citations") or [])]
            props, _ = diagrams.resolve(scene["composition_id"], scene.get("props") or {}, places)
            conn.execute(
                "INSERT INTO scenes (video_id, revision, scene_no, start_s, end_s, narration, composition_id, "
                "props, citations, sfx) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (video["id"], revision, number, round(clock, 2), round(end, 2), narration,
                 scene["composition_id"], Jsonb(props), Jsonb(citations),
                 None if scene.get("sfx") is None else Jsonb(scene["sfx"])))
            calculations[str(number)] = scene.get("calculations") or []
            clock = end
        step_hash = digest({"revision": revision})
        conn.execute(
            "INSERT INTO job_steps (video_id, step, input_hash, status, attempt, output, finished_at) "
            "VALUES (%s,'thesis',%s,'succeeded',1,%s,now()) "
            "ON CONFLICT (video_id, step, input_hash) DO UPDATE SET status = 'succeeded', output = EXCLUDED.output",
            (video["id"], step_hash, Jsonb({"thesis": script.get("thesis", "")})))
        conn.execute(
            "INSERT INTO job_steps (video_id, step, input_hash, status, attempt, output, finished_at) "
            "VALUES (%s,'calculations',%s,'succeeded',1,%s,now()) "
            "ON CONFLICT (video_id, step, input_hash) DO UPDATE SET status = 'succeeded', output = EXCLUDED.output",
            (video["id"], step_hash, Jsonb(calculations)))
    return True
