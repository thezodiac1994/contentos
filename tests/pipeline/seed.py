"""Synthetic rows and a fake end-to-end handler set. Nothing here is real content."""
import hashlib
import json
import uuid
from pathlib import Path

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from contentos.db import ROOT
from contentos.pipeline.critique import Verdict, decide, draft_position, position_of, record, revision_of
from contentos.pipeline.machine import Advance
from contentos.router.providers import FakeProvider
from contentos.router.router import ModelRouter

BIBLE = json.loads((ROOT / "shows/placeholder-show/show_bible.json").read_text())


class Titles(BaseModel):
    titles: list[str]


class Script(BaseModel):
    scenes: list[str]


class Score(BaseModel):
    score: float


def seed_video(conn, key="synthetic:1", kind="long_form"):
    with conn.transaction():
        channel = conn.execute(
            "INSERT INTO channels (brand_name, track) VALUES (%s,'niche') RETURNING id", (f"Synthetic {key}",)
        ).fetchone()["id"]
        bible = conn.execute("INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id", (channel,)).fetchone()["id"]
        version = conn.execute(
            "INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by) VALUES (%s,1,%s,'test') "
            "RETURNING id", (bible, Jsonb(BIBLE))).fetchone()["id"]
        series = conn.execute(
            "INSERT INTO series (channel_id, name, premise) VALUES (%s,'Synthetic series','test') RETURNING id",
            (channel,)).fetchone()["id"]
        return conn.execute(
            "INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind, title) "
            "VALUES (%s,%s,%s,%s,%s,'Synthetic test video') RETURNING id",
            (key, channel, series, version, kind)).fetchone()["id"]


def asset(conn, title):
    sha = hashlib.sha256(f"{title}:{uuid.uuid4()}".encode()).hexdigest()
    return conn.execute(
        "INSERT INTO asset_provenance (source_type, title, object_key, sha256, attribution_text, generator_ref, "
        "status, verified_by, verified_at) VALUES ('code_rendered',%s,%s,%s,'synthetic','test@Fake','verified',"
        "'test',now()) RETURNING id", (title, f"synthetic/{sha}", sha)).fetchone()["id"]


def fake_respond(scores):
    def respond(request):
        if request.task == "packaging_ideas":
            return {"titles": ["a", "b", "c"]}
        if request.task == "scene_script":
            return {"scenes": ["synthetic narration"]}
        return {"score": scores.get(request.task, 90)}
    return respond


def fake_router(conn, scores=None):
    provider = FakeProvider(fake_respond(scores if scores is not None else {}))
    return ModelRouter(conn, {"anthropic": provider}), provider


def packaging(ctx):
    vid = ctx.video["id"]
    position = draft_position(ctx.conn, vid, "packaging")
    rev = revision_of(position)
    titles = ctx.step("titles", {"rev": rev}, lambda: ctx.router.run(
        "packaging_ideas", {"rev": rev}, video_id=vid, output=Titles).model_dump())["titles"]
    with ctx.conn.transaction():
        for n, title in enumerate(titles, 1):
            exists = ctx.conn.execute(
                "SELECT 1 FROM packaging_variants WHERE video_id=%s AND revision=%s AND variant_no=%s",
                (vid, rev, n)).fetchone()
            if not exists:
                ctx.conn.execute(
                    "INSERT INTO packaging_variants (video_id, revision, variant_no, concept, title, thumbnail_text, "
                    "thumbnail_asset_id, width, height) VALUES (%s,%s,%s,'synthetic',%s,'x',%s,1280,720)",
                    (vid, rev, n, title, asset(ctx.conn, "thumb")))
    return Advance("packaging_critique")


def packaging_critique(ctx):
    vid = ctx.video["id"]
    rev = ctx.conn.execute("SELECT max(revision) AS r FROM packaging_variants WHERE video_id=%s", (vid,)).fetchone()["r"]
    score = ctx.router.run("judge_packaging", {"rev": rev}, video_id=vid, output=Score).score
    verdicts = [Verdict("packaging", score, 75, score >= 75, []), Verdict("uniqueness", 90, 70, True, [])]
    record(ctx.conn, vid, position_of(rev), verdicts)
    advance = decide(ctx.conn, position_of(rev), verdicts, on_pass="scripting", on_revise="packaging")
    if advance.to_state == "scripting":
        ctx.conn.execute("UPDATE packaging_variants SET is_selected = (revision=%s AND variant_no=1) "
                         "WHERE video_id=%s", (rev, vid))
    return advance


def scripting(ctx):
    vid = ctx.video["id"]
    rev = revision_of(draft_position(ctx.conn, vid, "script"))
    lines = ctx.step("script", {"rev": rev}, lambda: ctx.router.run(
        "scene_script", {"rev": rev}, video_id=vid, output=Script).model_dump())["scenes"]
    for n, line in enumerate(lines, 1):
        ctx.conn.execute(
            "INSERT INTO scenes (video_id, revision, scene_no, start_s, end_s, narration, composition_id, props) "
            "VALUES (%s,%s,%s,0,6,%s,'Timeline','{}') ON CONFLICT DO NOTHING", (vid, rev, n, line))
    return Advance("script_critique")


def script_critique(ctx):
    vid = ctx.video["id"]
    rev = ctx.conn.execute("SELECT max(revision) AS r FROM scenes WHERE video_id=%s", (vid,)).fetchone()["r"]
    natural = ctx.router.run("judge_naturalness", {"rev": rev}, video_id=vid, output=Score).score
    verdicts = [
        Verdict("script", 90, 78, True, []), Verdict("hook_alignment", 90, 80, True, []),
        Verdict("originality", 90, 0, True, [], max_cosine=0.2),
        Verdict("naturalness", natural, 75, natural >= 75, []), Verdict("grip", 90, 70, True, []),
    ]
    record(ctx.conn, vid, position_of(rev), verdicts)
    return decide(ctx.conn, position_of(rev), verdicts, on_pass="voicing", on_revise="scripting")


def provenance_check(ctx):
    vid = ctx.video["id"]
    scene = ctx.conn.execute("SELECT id FROM scenes WHERE video_id=%s ORDER BY revision DESC LIMIT 1",
                             (vid,)).fetchone()["id"]
    ctx.conn.execute("INSERT INTO video_assets VALUES (%s,%s,%s,'visual') ON CONFLICT DO NOTHING",
                     (vid, asset(ctx.conn, "scene art"), scene))
    return Advance("rendering")


def preflight(ctx):
    for gate in ("brand_safety", "preflight"):
        ctx.conn.execute("INSERT INTO compliance_audits (video_id, gate, verdict, rule_version) "
                         "VALUES (%s,%s,'pass','synthetic')", (ctx.video["id"], gate))
    return Advance("uploading", {"master_sha256": "9" * 64})


HANDLERS = {
    "queued": lambda ctx: Advance("packaging"),
    "packaging": packaging,
    "packaging_critique": packaging_critique,
    "scripting": scripting,
    "script_critique": script_critique,
    "voicing": lambda ctx: Advance("mastering"),
    "mastering": lambda ctx: Advance("provenance_check"),
    "provenance_check": provenance_check,
    "rendering": lambda ctx: Advance("preflight"),
    "preflight": preflight,
}
