"""Step handlers for packaging, packaging critique, scripting and script critique (spec 5.2, 5.3, 8).

Nothing here knows about a niche: a channel differs only by its show bible and its topics' sources.
"""
from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal, NamedTuple

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from contentos.pipeline import diagrams, gazetteer, manifest, thumbnails
from contentos.pipeline.critique import MAX_LOOP, Verdict, decide, draft_position, position_of, record, revision_of
from contentos.pipeline.machine import Advance, BrandSafetyBlock, Context, QualityFloor
from contentos.pipeline.retained import (
    draft_from_scenes, packet_script_accepted, previous_draft_from_retained, retained_script,
    store_accepted_script,
)
from contentos.quality import gold, lint, originality, script_rsi, text, thumbnail, visual
from contentos.storage import LocalObjectStore, ObjectStore
from contentos.quality.checks import NATURALNESS_PERCENTILE, PASS_MARKS
from contentos.quality.judge import GripReport, PackagingReport, Score, UniquenessReport

log = logging.getLogger("contentos.pipeline")
MIN_SOURCES = 5
MIN_FAMILIES = 5
SCRIPT_MARK = 78
HOOK_MARK, PROMISE_BY_S = 80, 15
TARGET_MINUTES = 10
SCRIPT_WEIGHTS = {"hook": 0.25, "pacing": 0.20, "insight": 0.25, "tv_readability": 0.15, "citations": 0.15}
CALCULATIONS = {"AnimatedChart", "NumberCounter", "ComparisonTable", "MapJourney", "RouteTrace"}
FAMILIES = {
    "story": ("ColdOpen", "ChapterCard", "QuoteReveal", "Outro"),
    "data": ("AnimatedChart", "NumberCounter", "ComparisonTable", "RankingLadder"),
    "place_and_time": ("MapJourney", "Timeline", "RouteTrace"),
    "explanation": ("DiagramBuild", "ProcessSteps", "AnnotatedIllustration", "SplitCompare"),
    "text": ("KineticType", "KeyTerm", "CitationStrip"),
    "shorts": ("ShortHook", "ShortCaptionTrack", "ShortPayoff"),
}
FAMILY = {composition: family for family, members in FAMILIES.items() for composition in members}
LongFormComposition = Literal[
    "ColdOpen", "ChapterCard", "QuoteReveal", "Outro", "AnimatedChart", "NumberCounter", "ComparisonTable",
    "Timeline", "ProcessSteps", "DiagramBuild", "MapJourney", "KeyTerm", "KineticType", "RouteTrace",
    "AnnotatedIllustration"]


class Concept(BaseModel):
    concept: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=100, pattern=r"^[^<>]*$")
    thumbnail_text: str = Field(min_length=1)

    @field_validator("thumbnail_text")
    @classmethod
    def few_words(cls, value: str) -> str:
        if len(value.split()) > 5:
            raise ValueError("at most five words")
        return value


class Concepts(BaseModel):
    concepts: list[Concept] = Field(min_length=3, max_length=3)


class Sfx(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Literal["chime", "whoosh"]
    at_s: float = Field(ge=0, le=60)


class DraftScene(BaseModel):
    model_config = ConfigDict(extra="forbid")

    composition_id: LongFormComposition
    narration: str = Field(min_length=1)
    props: dict
    sfx: list[Sfx] | None = Field(default=None, description="sound effects, at_s from the start of this scene")
    citations: list[Annotated[str, Field(min_length=1)]] = Field(default=[], description="source URLs copied from the input")
    calculations: list[diagrams.Calculation] = Field(
        default=[], description="how each on-screen figure that no source states was worked out")

    @model_validator(mode="after")
    def typed_props(self):
        if errors := diagrams.draft_errors(self.composition_id, self.props):
            raise ValueError("; ".join(errors[:3]))
        return self


class Draft(BaseModel):
    thesis: str = Field(min_length=1)
    scenes: list[DraftScene] = Field(min_length=1)


class HookReport(BaseModel):
    score: float = Field(ge=0, le=100)
    promise_addressed_at_s: float = Field(ge=0)
    faults: list[str] = []


class ScriptReport(BaseModel):
    hook: float = Field(ge=0, le=100)
    pacing: float = Field(ge=0, le=100)
    insight: float = Field(ge=0, le=100)
    tv_readability: float = Field(ge=0, le=100)
    citations: float = Field(ge=0, le=100)
    faults: list[str] = []


class ModelInput(NamedTuple):
    task: str
    payload: dict
    output: type[BaseModel]


def _show(ctx: Context) -> dict:
    return ctx.conn.execute("SELECT bible FROM show_bible_versions WHERE id = %s",
                            (ctx.video["show_bible_version_id"],)).fetchone()["bible"]


def _topic(ctx: Context) -> dict:
    """The research a video is made from. Its sources are the only citations a script may use."""
    row = ctx.conn.execute("SELECT headline, sources FROM topics WHERE id = %s", (ctx.video["topic_id"],)).fetchone()
    if not row:
        raise QualityFloor("the video has no topic")
    sources = {s["url"]: s for s in row["sources"] if s.get("url") and s.get("title")}
    # Checked before the first paid call: without sources no script could ever pass.
    if ctx.video["kind"] != "derivative_short" and len(sources) < MIN_SOURCES:
        raise QualityFloor(f"the topic has {len(sources)} sources; a script needs {MIN_SOURCES}")
    return {"headline": row["headline"], "sources": sources}


def _faults(ctx: Context, lead: str, position: tuple[int, int]) -> list:
    """What the critics said about the draft before this one, so only the weak parts are rewritten."""
    if position == (0, 0):
        return []
    previous = position_of(revision_of(position) - 1) if position[1] else (position[0] - 1, MAX_LOOP)
    kinds = (["packaging", "uniqueness"] if lead == "packaging"
             else ["script", "hook_alignment", "originality", "naturalness", "grip"])
    rows = ctx.conn.execute(
        "SELECT kind::text AS kind, notes FROM critique_runs WHERE video_id = %s AND kind = ANY (%s::critique_kind[]) "
        "AND retry_round = %s AND loop_no = %s AND NOT passed ORDER BY kind", (ctx.video["id"], kinds, *previous))
    return [{"check": r["kind"], "notes": r["notes"]} for r in rows]


def _block_on_lint(ctx: Context, position: tuple[int, int], found: list[dict], lead: str,
                   threshold: float) -> None:
    """Fail the draft outright. After the last rewrite that is breaker 2, not a quality shortfall."""
    ctx.conn.execute(
        "INSERT INTO compliance_audits (video_id, gate, verdict, rule_version, findings) "
        "VALUES (%s,'brand_safety','fail',%s,%s)", (ctx.video["id"], lint.version(), Jsonb(found)))
    record(ctx.conn, ctx.video["id"], position, [Verdict(lead, 0, threshold, False, found)])
    if position[1] >= MAX_LOOP:
        terms = ", ".join(sorted({f["term"] for f in found}))
        raise BrandSafetyBlock(f"still blocked by the linter after {MAX_LOOP} rewrites: {terms}")


class Pipeline:
    """The handlers plus the things tests replace: the embedder, and where files go."""

    def __init__(self, embed: originality.Embedder = originality.minilm, gold_root: Path | None = None,
                 target_minutes: float = TARGET_MINUTES, places: gazetteer.Gazetteer | None = None,
                 store: ObjectStore | None = None):
        self.embed, self.gold_root, self.target_minutes = embed, gold_root, target_minutes
        self._places = places
        self._store = store

    @property
    def store(self) -> ObjectStore:
        return self._store or LocalObjectStore(thumbnails.object_dir())

    @property
    def places(self) -> gazetteer.Gazetteer:
        return self._places or gazetteer.natural_earth()

    def handlers(self) -> dict:
        return {"queued": lambda ctx: Advance("packaging"), "packaging": self.packaging,
                "packaging_critique": self.packaging_critique, "scripting": self.scripting,
                "script_critique": self.script_critique}

    # -- packaging -------------------------------------------------------------------------------

    def packaging_request(self, ctx: Context) -> ModelInput:
        """What the next packaging draft is written from. Reads only, so a paste can be checked against it."""
        bible, topic = _show(ctx), _topic(ctx)
        position = draft_position(ctx.conn, ctx.video["id"], "packaging")
        payload = {"show": bible["persona"], "topic": topic["headline"], "sources": list(topic["sources"].values()),
                   "faults": _faults(ctx, "packaging", position), "revision": revision_of(position)}
        short = ctx.video["kind"] == "derivative_short"
        return ModelInput("packaging_ideas_short" if short else "packaging_ideas", payload, Concepts)

    def packaging(self, ctx: Context) -> Advance:
        video_id, short = ctx.video["id"], ctx.video["kind"] == "derivative_short"
        bible = _show(ctx)
        request = self.packaging_request(ctx)
        revision = request.payload["revision"]
        concepts = ctx.router.run(request.task, request.payload, output=request.output, video_id=video_id,
                                  topic_id=ctx.video["topic_id"]).concepts
        size = thumbnails.PORTRAIT if short else thumbnails.LANDSCAPE
        for number, c in enumerate(concepts, 1):
            object_key, sha = thumbnails.render_to_store(
                self.store, c.thumbnail_text, bible["palette"], number, size
            )
            with ctx.conn.transaction():
                ctx.conn.execute(
                    "INSERT INTO asset_provenance (source_type, title, object_key, sha256, attribution_text, "
                    "generator_ref, status, verified_by, verified_at) VALUES ('code_rendered',%s,%s,%s,"
                    "'Rendered by ContentOS',%s,'verified','thumbnail renderer',now()) ON CONFLICT (sha256) DO NOTHING",
                    (f"Thumbnail: {c.thumbnail_text}", object_key, sha, thumbnails.GENERATOR_REF))
                ctx.conn.execute(
                    "INSERT INTO packaging_variants (video_id, revision, variant_no, concept, title, thumbnail_text, "
                    "thumbnail_asset_id, width, height) SELECT %s,%s,%s,%s,%s,%s,id,%s,%s FROM asset_provenance "
                    "WHERE sha256 = %s ON CONFLICT (video_id, revision, variant_no) DO NOTHING",
                    (video_id, revision, number, c.concept, c.title, c.thumbnail_text, *size, sha))
        return Advance("packaging_critique")

    def packaging_critique(self, ctx: Context) -> Advance:
        video_id, short = ctx.video["id"], ctx.video["kind"] == "derivative_short"
        topic = _topic(ctx)
        rows = ctx.conn.execute(
            "SELECT p.*, a.object_key FROM packaging_variants p JOIN asset_provenance a ON a.id = p.thumbnail_asset_id "
            "WHERE p.video_id = %s AND p.revision = (SELECT max(revision) FROM packaging_variants WHERE video_id = %s) "
            "ORDER BY p.variant_no", (video_id, video_id)).fetchall()
        revision, position = rows[0]["revision"], position_of(rows[0]["revision"])
        files = [self.store.local_path(r["object_key"], thumbnails.object_dir() / "cache") for r in rows]

        found = [{**hit, "variant": r["variant_no"]} for r in rows
                 for surface, words in (("title", r["title"]), ("thumbnail", r["thumbnail_text"]))
                 for hit in lint.hits(words, surface)]
        if found:
            _block_on_lint(ctx, position, found, "packaging", PASS_MARKS["packaging"])
            return Advance("packaging")  # not worth paying a judge for

        alike = max(thumbnail.similarity(a, b) for i, a in enumerate(files) for b in files[i + 1:])
        scored = []
        for r, path in zip(rows, files):
            measured = thumbnail.measure(path, r["thumbnail_text"])
            report = ctx.router.run(
                "judge_packaging", {"draft": f"{r['title']}\n{r['thumbnail_text']}", "topic": topic["headline"]},
                output=PackagingReport, video_id=video_id)
            total = round(0.30 * report.curiosity + 0.25 * measured["legibility"]
                          + 0.15 * min(100, 100 * measured["contrast"] / thumbnail.MIN_CONTRAST)
                          + 0.15 * report.distinctness + 0.15 * report.honesty, 2)
            problems = [message for failed, message in (
                (report.curiosity < 70, "curiosity below 70"),
                (measured["legibility"] < thumbnail.MIN_LEGIBILITY, f"legibility {measured['legibility']} below 80"),
                (measured["contrast"] < thumbnail.MIN_CONTRAST, f"contrast {measured['contrast']} below 4.5"),
                (total < PASS_MARKS["packaging"], f"weighted score {total} below 75")) if failed]
            scored.append((not problems, total, r, problems))
            ctx.conn.execute(
                "UPDATE packaging_variants SET scores = %s, weighted_score = %s, is_selected = false WHERE id = %s",
                (Jsonb({**report.model_dump(), **measured}), total, r["id"]))

        passing, total, winner, _ = max(scored, key=lambda s: (s[0], s[1], -s[2]["variant_no"]))
        notes = [] if passing else [{"variant": s[2]["variant_no"], "problems": s[3]} for s in scored]
        if alike > thumbnail.MAX_VARIANT_SIMILARITY:
            notes.append(f"two thumbnails are {alike:.2f} alike; the limit is 0.85")
        verdicts = [Verdict("packaging", total, PASS_MARKS["packaging"],
                            passing and alike <= thumbnail.MAX_VARIANT_SIMILARITY, notes)]

        # Uniqueness is checked before any script is written. A Short reuses its episode's angle.
        if not short and verdicts[0].passed:
            report = ctx.router.run(
                "judge_uniqueness", {"topic": topic["headline"], "angle": winner["concept"], "title": winner["title"]},
                output=UniquenessReport, video_id=video_id)
            passed = report.score >= PASS_MARKS["uniqueness"] and len(report.additions) >= 2
            verdicts.append(Verdict("uniqueness", report.score, PASS_MARKS["uniqueness"], passed,
                                    [] if passed else [{"closest": report.closest, "additions": report.additions}]))
        record(ctx.conn, video_id, position, verdicts)
        approved = ctx.video.get("quality_floor_approved_at") is not None
        if approved:
            failed = [f"{v.kind} {v.score:g}/{v.threshold:g}" for v in verdicts if not v.passed]
            log.info("video %s packaging checks advisory after Approve%s", video_id,
                     f": {', '.join(failed)}" if failed else "")
            advance = Advance("mastering" if short else "scripting")
        else:
            advance = decide(ctx.conn, position, verdicts, on_pass="mastering" if short else "scripting",
                             on_revise="packaging")
        if advance.to_state != "packaging":
            ctx.conn.execute("UPDATE packaging_variants SET is_selected = true WHERE id = %s AND revision = %s",
                             (winner["id"], revision))
            advance.updates["title"] = winner["title"]
        return advance

    # -- script ----------------------------------------------------------------------------------

    def script_request(self, ctx: Context) -> ModelInput:
        """What the next script draft is written from. Reads only, so a paste can be checked against it."""
        video_id = ctx.video["id"]
        bible, topic = _show(ctx), _topic(ctx)
        position = draft_position(ctx.conn, video_id, "script")
        revision = revision_of(position)
        chosen = ctx.conn.execute(
            "SELECT title, thumbnail_text, concept FROM packaging_variants WHERE video_id = %s AND is_selected",
            (video_id,)).fetchone()
        previous_revision = ctx.conn.execute(
            "SELECT max(revision) AS r FROM scenes WHERE video_id = %s AND revision < %s",
            (video_id, revision)).fetchone()["r"]
        retained = retained_script(ctx.conn, video_id)
        if retained and (revision > 0 or previous_revision is not None):
            previous_draft = previous_draft_from_retained(retained)
        elif previous_revision is not None:
            previous_draft = draft_from_scenes(ctx.conn, video_id, previous_revision)
        else:
            previous_draft = []
        allowed = list(LongFormComposition.__args__)
        payload = {
            "show": {**bible["persona"], "name": bible["show"]["name"],
                     "composition_weights": bible["visual_template"]["composition_weights"],
                     "max_words_on_screen": bible["visual_template"]["max_words_on_screen"]},
            "topic": topic["headline"], "sources": list(topic["sources"].values()),
            "promise": dict(chosen),
            "compositions": {c: {"family": FAMILY[c], "props": diagrams.draft_schema(c)} for c in allowed},
            "target_words": round(bible["target_wpm"] * self.target_minutes),
            "target_wpm": bible["target_wpm"],
            "faults": _faults(ctx, "script", position), "revision": revision,
            "previous_draft": previous_draft,
        }
        if previous_draft and retained and retained.get("thesis"):
            payload["previous_thesis"] = retained["thesis"]
        return ModelInput("scene_script", payload, Draft)

    def scripting(self, ctx: Context) -> Advance:
        video_id = ctx.video["id"]
        bible, topic = _show(ctx), _topic(ctx)
        request = self.script_request(ctx)
        revision = request.payload["revision"]
        if request.payload["previous_draft"] and retained_script(ctx.conn, video_id):
            log.info("video %s rewrite starts from retained base", video_id)
        draft = ctx.router.run(request.task, request.payload, output=request.output, video_id=video_id,
                               topic_id=ctx.video["topic_id"])
        with ctx.conn.transaction():
            clock = 0.0
            for number, scene in enumerate(draft.scenes, 1):
                # An estimate at the show's pace; voicing replaces it with measured audio.
                end = clock + max(3.0, len(scene.narration.split()) / bible["target_wpm"] * 60)
                citations = [{"title": topic["sources"][u]["title"] if u in topic["sources"] else "unknown source",
                              "url": u} for u in scene.citations]
                ctx.conn.execute(
                    "INSERT INTO scenes (video_id, revision, scene_no, start_s, end_s, narration, composition_id, "
                    "props, citations, sfx) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT (video_id, revision, scene_no) DO NOTHING",
                    (video_id, revision, number, round(clock, 2), round(end, 2), scene.narration,
                     scene.composition_id, Jsonb(diagrams.resolve(scene.composition_id, scene.props, self.places)[0]),
                     Jsonb(citations),
                     None if scene.sfx is None else Jsonb([c.model_dump() for c in scene.sfx])))
                clock = end
        ctx.step("thesis", {"revision": revision}, lambda: {"thesis": draft.thesis})
        ctx.step("calculations", {"revision": revision}, lambda: {
            str(n): [c.model_dump() for c in s.calculations] for n, s in enumerate(draft.scenes, 1)})
        # A pasted packet stays the retained base. A later model rewrite must not replace the cleanup.
        if not packet_script_accepted(ctx.conn, video_id):
            store_accepted_script(ctx.conn, video_id, draft.model_dump(mode="json"))
        return Advance("script_critique")

    def script_critique(self, ctx: Context) -> Advance:
        video_id = ctx.video["id"]
        bible, topic = _show(ctx), _topic(ctx)
        # An unplaced map is still in its draft shape here; the guard below turns it back.
        cut = manifest.load(ctx.conn, video_id, check=False)
        scenes, position = cut["scenes"], position_of(cut["revision"])
        script = " ".join(s["narration"] for s in scenes)
        opening = " ".join(script.split()[:bible["target_wpm"] // 2])
        promise = ctx.conn.execute(
            "SELECT title, thumbnail_text FROM packaging_variants WHERE video_id = %s AND is_selected",
            (video_id,)).fetchone()

        found = [{**hit, "scene": s["scene_no"]} for s in scenes
                 for surface, words in (("narration", s["narration"]),
                                        ("on_screen", " ".join(manifest.visible_text(s["composition_id"], s["props"]))))
                 for hit in lint.hits(words, surface)]
        approved = ctx.video.get("quality_floor_approved_at") is not None
        if found:
            _block_on_lint(ctx, position, found, "script", SCRIPT_MARK)
            return Advance("scripting")

        if untraced := self._diagram_faults(ctx, topic, scenes, cut["revision"]):
            record(ctx.conn, video_id, position, [Verdict("script", 0, SCRIPT_MARK, False, untraced)])
            if approved:
                log.info("video %s untraceable figures advisory after Approve: %s", video_id, untraced[:3])
            elif position[1] >= MAX_LOOP:
                raise QualityFloor(f"maps or figures still untraceable after {MAX_LOOP} rewrites: "
                                   f"{'; '.join(untraced[:3])}")
            else:
                return Advance("scripting")  # not worth paying a judge for

        def judge(task, payload, output):
            return ctx.router.run(task, payload, output=output, video_id=video_id)

        report = judge("judge_script", {"draft": [{k: s[k] for k in ("scene_no", "narration", "props", "citations")}
                                                  for s in scenes]}, ScriptReport)
        total = round(sum(getattr(report, k) * w for k, w in SCRIPT_WEIGHTS.items()), 2)
        broken = self._rules(ctx, bible, topic, scenes, script)
        hook = judge("judge_hook", {**promise, "opening": opening}, HookReport)
        cosine = round(self._max_cosine(ctx, script), 4)
        tells, limit, humans = self._tells(script, bible)
        natural = judge("judge_naturalness", {"draft": script, "human_narration": humans[:3]}, Score)
        grip = judge("judge_grip", {"draft": script}, GripReport)
        early = [e for e in grip.exits if e.at_s < 60]

        natural_notes = list(natural.faults)
        if limit is None:
            natural_notes.append("needs at least 3 human narration references; tells were not compared")
        elif tells["score"] > limit:
            natural_notes.append(f"tells {tells['score']} exceed the human 90th percentile {limit:.3f}: "
                                 f"{tells['stock_phrases'] + tells['vague_claims']}")
        verdicts = [
            Verdict("script", total, SCRIPT_MARK, total >= SCRIPT_MARK and not broken,
                    broken + (report.faults if total < SCRIPT_MARK or broken else [])),
            Verdict("hook_alignment", hook.score, HOOK_MARK,
                    hook.score >= HOOK_MARK and hook.promise_addressed_at_s <= PROMISE_BY_S,
                    hook.faults + ([f"the promise is first addressed at {hook.promise_addressed_at_s:g}s; "
                                    f"it must be by {PROMISE_BY_S}s"]
                                   if hook.promise_addressed_at_s > PROMISE_BY_S else [])),
            # Stored as distance so that, like every other row, passing means score >= threshold.
            Verdict("originality", round(100 * (1 - max(0.0, cosine)), 2), 25, cosine < originality.MAX_COSINE,
                    [] if cosine < originality.MAX_COSINE else [f"{cosine} similar to an earlier script"],
                    max_cosine=cosine),
            Verdict("naturalness", natural.score, PASS_MARKS["naturalness"],
                    natural.score >= PASS_MARKS["naturalness"] and limit is not None and tells["score"] <= limit,
                    natural_notes),
            Verdict("grip", grip.score, PASS_MARKS["grip"], grip.score >= PASS_MARKS["grip"] and not early,
                    [f"leaves at {e.at_s:g}s: {e.why}" for e in early]),
        ]
        record(ctx.conn, video_id, position, verdicts)
        if approved:
            failed = [f"{v.kind} {v.score:g}/{v.threshold:g}" for v in verdicts if not v.passed]
            log.info("video %s quality checks advisory after Approve%s", video_id,
                     f": {', '.join(failed)}" if failed else "")
            return Advance("voicing", {"script_embedding": str(
                originality.embed_document(script, self.embed).tolist())})
        advance = decide(ctx.conn, position, verdicts, on_pass="voicing", on_revise="scripting")
        if advance.to_state == "voicing":
            advance.updates["script_embedding"] = str(originality.embed_document(script, self.embed).tolist())
        return advance

    def _diagram_faults(self, ctx: Context, topic: dict, scenes: list[dict], revision: int) -> list[str]:
        calculations = ctx.step("calculations", {"revision": revision}, dict)
        faults = []
        for s in scenes:
            urls = [c["url"] for c in s["citations"] or []]
            found = diagrams.map_faults(s["composition_id"], s["props"], self.places)
            found += diagrams.figure_faults(s["composition_id"], s["props"], urls,
                                            calculations.get(str(s["scene_no"]), []), topic["sources"], self.places)
            faults += [f"scene {s['scene_no']} {s['composition_id']}: {f}" for f in found]
        return faults

    def _rules(self, ctx: Context, bible: dict, topic: dict, scenes: list[dict], script: str) -> list[str]:
        """The parts of the script gate that code can check, so no judge score can wave them through."""
        broken = []
        cited = Counter(c["url"] for s in scenes for c in s["citations"])
        if unknown := sorted(set(cited) - set(topic["sources"])):
            broken.append(f"cites sources that are not in the research: {unknown}")
        if len(set(cited) & set(topic["sources"])) < MIN_SOURCES:
            broken.append(f"cites fewer than {MIN_SOURCES} sources")
        if not CALCULATIONS & {s["composition_id"] for s in scenes}:
            broken.append("has no chart, map or calculation")
        families = {FAMILY[s["composition_id"]] for s in scenes}
        if len(families) < MIN_FAMILIES:
            broken.append(f"uses {len(families)} composition families; at least {MIN_FAMILIES} are needed")
        limit = bible["visual_template"]["max_words_on_screen"]
        broken += [f"scene {s['scene_no']} puts more than {limit} words on screen"
                   for s in scenes if manifest.words_on_screen(s["composition_id"], s["props"]) > limit]
        broken += [f"uses the show's banned phrase {p!r}"
                   for p in bible["persona"]["banned_phrases"] if p.lower() in script.lower()]
        previous = ctx.conn.execute(
            "SELECT s.composition_id FROM scenes s WHERE s.video_id = (SELECT id FROM videos WHERE channel_id = %s "
            "AND id <> %s AND script_embedding IS NOT NULL AND state <> 'killed' ORDER BY created_at DESC LIMIT 1) "
            "AND s.revision = (SELECT max(revision) FROM scenes WHERE video_id = s.video_id) ORDER BY s.scene_no",
            (ctx.video["channel_id"], ctx.video["id"])).fetchall()
        if previous:
            overlap = visual.sequence_overlap([s["composition_id"] for s in scenes],
                                              [r["composition_id"] for r in previous])
            if overlap > visual.MAX_OVERLAP:
                broken.append(f"{overlap:.0%} of the scene sequence repeats the previous episode")
        broken += script_rsi.draft_faults(scenes, target_wpm=float(bible["target_wpm"]))
        return broken

    def _max_cosine(self, ctx: Context, script: str) -> float:
        """Against this channel's last 50 scripts and the other channels' recent ones."""
        vector = str(originality.embed_document(script, self.embed).tolist())
        row = ctx.conn.execute(
            "SELECT max(1 - (e <=> %(v)s::vector)) AS top FROM ("
            " (SELECT script_embedding AS e FROM videos WHERE channel_id = %(c)s AND id <> %(id)s"
            "  AND script_embedding IS NOT NULL ORDER BY created_at DESC LIMIT 50) UNION ALL"
            " (SELECT script_embedding FROM videos WHERE channel_id <> %(c)s"
            "  AND script_embedding IS NOT NULL ORDER BY created_at DESC LIMIT 50)) recent",
            {"v": vector, "c": ctx.video["channel_id"], "id": ctx.video["id"]}).fetchone()
        return float(row["top"] or 0.0)

    def _tells(self, script: str, bible: dict) -> tuple[dict, float | None, list[str]]:
        folder = (self.gold_root or gold.gold_dir()) / "reference" / "narration"
        humans = [p.read_text() for p in sorted(folder.glob("*.txt"))] if folder.is_dir() else []
        banned = bible["persona"]["banned_phrases"]
        limit = None
        if len(humans) >= 3:
            limit = text.percentile([text.tells(h, banned)["score"] for h in humans], NATURALNESS_PERCENTILE)
        return text.tells(script, banned), limit, humans

