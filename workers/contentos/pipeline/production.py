"""Step handlers for voicing, mastering, provenance check, rendering and pre-flight (spec 5.2).

The media work is done by contentos.media; this module decides what to run, records it, and keeps
every step safe to repeat after the process is killed.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from contentos.media import audit, ffmpeg, mastering
from contentos.media.models import LEAD_IN_S, Scene, SceneManifest, SfxCue, timed
from contentos.media.produce import bundle, master_audio, render_video, voice_scene
from contentos.media.shorts import MAX_S, select_shorts, slice_short
from contentos.media.transcript import misreads
from contentos.media.tts import FakeLocalTTS, ProportionalTimestamper
from contentos.numbers import numbers
from contentos.pipeline import diagrams, gazetteer, ledger, manifest, thumbnails
from contentos.pipeline.ledger import file_sha, key_of, media_dir
from contentos.pipeline.machine import Advance, BrandSafetyBlock, Context, ProvenanceError, QualityFloor
from contentos.pipeline.voices import is_fake_youtube, stand_in_voices
from contentos.quality import lint
from contentos.router.router import digest
from contentos.storage import LocalObjectStore, ObjectStore

MAX_REVOICE = 2
MAX_READINGS = 2  # one paid second reading when a scene is misread, then a person
WPM_TOLERANCE = 0.10
MAX_RENDER_ATTEMPTS = 3
HOOK_RESERVE_S = 18.0  # room kept for a new opening and closing line of at most MAX_LINE_WORDS each
MAX_LINE_WORDS = 20

log = logging.getLogger("contentos.pipeline")


class Line(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    narration: str = Field(min_length=1)


class ShortLines(BaseModel):
    hook: Line
    payoff: Line


def _bible(ctx: Context) -> dict:
    return ctx.conn.execute("SELECT bible FROM show_bible_versions WHERE id = %s",
                            (ctx.video["show_bible_version_id"],)).fetchone()["bible"]


def _cut(ctx: Context, video_id=None) -> SceneManifest:
    return SceneManifest.from_dict(manifest.load(ctx.conn, video_id or ctx.video["id"]))


def _probe(path: Path) -> tuple[int, int, float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    stream = data["streams"][0]
    return stream["width"], stream["height"], float(data["format"]["duration"])


class Production:
    def __init__(self, tts=None, aligner=None, concurrency: int = 2, youtube=None, places=None, store=None):
        """`youtube` is where finished videos will be sent (the uploader's Endpoints). Unless it is the fake
        server, pre-flight refuses a placeholder voice. `store` is where masters go (the uploader and the API
        read the same one); the local object directory unless given.
        """
        self.tts = tts or FakeLocalTTS()
        self.aligner = aligner or ProportionalTimestamper()
        self.concurrency = concurrency
        self.youtube = youtube
        self._places = places
        self._store = store

    @property
    def store(self) -> ObjectStore:
        return self._store or LocalObjectStore(thumbnails.object_dir())

    @property
    def places(self) -> gazetteer.Gazetteer:
        return self._places or gazetteer.natural_earth()

    def handlers(self) -> dict:
        return {"voicing": self.voicing, "mastering": self.mastering, "provenance_check": self.provenance_check,
                "rendering": self.rendering, "preflight": self.preflight}

    # -- voice and sound -------------------------------------------------------------------------

    def _voice(self, ctx: Context, scene: Scene, bible: dict, take: int = 0) -> Scene:
        def speak():
            root = media_dir(ctx.video["id"])
            tts = self.tts.bound(ctx.router, ctx.video["id"]) if hasattr(self.tts, "bound") else self.tts
            for reading in range(MAX_READINGS):
                done = voice_scene(scene, bible, root, tts, self.aligner, take=reading)
                wrong = self._misread(root / done.voice.audio_path, scene.narration)
                if not wrong:
                    break
            else:
                raise QualityFloor(f"scene {scene.scene_no} was misread {MAX_READINGS} times: {'; '.join(wrong[:4])}")
            voice = replace(done.voice, audio_path=key_of(root / done.voice.audio_path))
            return replace(done, voice=voice).to_dict()["voice"]

        inputs = [scene.scene_no, scene.composition_id, scene.narration, bible["voice_id"], self.tts.name,
                  getattr(self.aligner, "name", "proportional"), take]
        voice = ctx.step(f"voice:{scene.scene_no}", inputs, speak)
        if not (thumbnails.object_dir() / voice["audio_path"]).is_file():
            voice = speak()
        return Scene.from_dict({**scene.to_dict(), "voice": voice})

    def _misread(self, audio: Path, script: str) -> list[str]:
        if not hasattr(self.aligner, "transcribe"):
            return []
        return misreads(script, self.aligner.transcribe(audio))

    def _takes(self, ctx: Context) -> int:
        """How often mastering has already sent this video back to be voiced again."""
        return ctx.conn.execute(
            "SELECT count(*) AS n FROM video_events WHERE video_id = %s AND from_state = 'mastering' "
            "AND to_state = 'voicing'", (ctx.video["id"],)).fetchone()["n"]

    def voicing(self, ctx: Context) -> Advance:
        bible, cut, take = _bible(ctx), _cut(ctx), self._takes(ctx)
        from contentos.pipeline.pipeline_wiring import (
            cut_scenes_to_wiring,
            make_script_rsi_gate,
            pipeline_wiring_enabled,
            run_pre_tts_preflight,
            wiring_scenes_to_manifest_updates,
        )

        if pipeline_wiring_enabled():
            rows = ctx.conn.execute(
                "SELECT scene_no, composition_id, narration, props, citations, sfx, start_s, end_s "
                "FROM scenes WHERE video_id = %s AND revision = %s ORDER BY scene_no",
                (ctx.video["id"], cut.revision),
            ).fetchall()
            wired = cut_scenes_to_wiring([dict(r) for r in rows], target_wpm=float(bible["target_wpm"]))
            pre = run_pre_tts_preflight(
                wired,
                script_rsi_gate=make_script_rsi_gate(target_wpm=float(bible["target_wpm"])),
            )
            if not pre.passed:
                raise QualityFloor("pre-TTS wiring: " + (pre.prompt_feedback or "script gates failed")[:4000])
            for scene_no, patch in wiring_scenes_to_manifest_updates(pre.scenes).items():
                ctx.conn.execute(
                    "UPDATE scenes SET narration = %s, sfx = %s WHERE video_id = %s AND revision = %s AND scene_no = %s",
                    (patch["narration"], Jsonb(patch["sfx"]), ctx.video["id"], cut.revision, scene_no),
                )
            cut = timed(_cut(ctx))
        for scene in cut.scenes:
            voiced = self._voice(ctx, scene, bible, take)
            ctx.conn.execute("UPDATE scenes SET voice = %s WHERE video_id = %s AND revision = %s AND scene_no = %s",
                             (Jsonb(voiced.to_dict()["voice"]), ctx.video["id"], cut.revision, scene.scene_no))
        return Advance("mastering")

    def mastering(self, ctx: Context) -> Advance:
        video_id, bible = ctx.video["id"], _bible(ctx)
        short = ctx.video["kind"] == "derivative_short"
        if short and not ctx.conn.execute("SELECT 1 FROM scenes WHERE video_id = %s", (video_id,)).fetchone():
            self._cut_short(ctx, bible)
        cut = timed(_cut(ctx))
        root = media_dir(video_id)
        _, report = master_audio(cut, thumbnails.object_dir(), root / "work")
        words = sum(len(s.narration.split()) for s in cut.scenes)
        wpm = words / sum(s.voice.duration_s for s in cut.scenes) * 60
        # A Short reuses narration that already passed; its two new lines are too little to measure.
        if not short and abs(wpm / bible["target_wpm"] - 1) > WPM_TOLERANCE:
            if self._takes(ctx) >= MAX_REVOICE:
                raise QualityFloor(f"narration runs at {wpm:.0f} words a minute; the show asks {bible['target_wpm']}")
            return Advance("voicing")
        os.replace(root / "work" / "master.m4a", root / "audio.m4a")
        (root / "mastering.json").write_text(json.dumps({**report.to_dict(), "wpm": round(wpm, 1)}, indent=2))
        for s in cut.scenes:
            ctx.conn.execute(
                "UPDATE scenes SET start_s = %s, end_s = %s WHERE video_id = %s AND revision = %s AND scene_no = %s",
                (round(s.start_s, 2), round(s.end_s, 2), video_id, cut.revision, s.scene_no))
        ledger.register(ctx.conn, video_id, ledger.needs(ctx.conn, video_id))
        return Advance("provenance_check")

    def _cut_short(self, ctx: Context, bible: dict) -> None:
        """One Short from the parent episode: its best window, with a new opening and closing line."""
        episode = _cut(ctx, ctx.video["parent_video_id"])
        picks = (select_shorts(episode, 1, reserve_s=HOOK_RESERVE_S, min_s=35)
                 or select_shorts(episode, 1, reserve_s=HOOK_RESERVE_S))
        if not picks:
            raise QualityFloor(f"no part of the episode makes a Short of at most {MAX_S:.0f} seconds")
        window = picks[0]
        excerpt = [s.narration for s in episode.scenes[window.first:window.last + 1]]
        # The new lines may only repeat figures the episode already states, which the guard has traced.
        stated = {n for s in episode.scenes
                  for n in numbers(" . ".join([s.narration, *manifest.visible_text(s.composition_id, s.props)]))}
        faults: list = []
        for _ in range(3):
            payload = {"show": bible["persona"], "title": ctx.video["title"], "excerpt": excerpt,
                       "max_words_per_line": MAX_LINE_WORDS, "faults": faults}
            lines = ctx.router.run("short_lines", payload, output=ShortLines, video_id=ctx.video["id"],
                                   topic_id=ctx.video["topic_id"])
            faults = [f"{hit['term']!r} is not allowed" for line in (lines.hook, lines.payoff)
                      for text, surface in ((line.title, "title"), (line.narration, "narration"))
                      for hit in lint.hits(text, surface)]
            faults += [f"a line is longer than {MAX_LINE_WORDS} words" for line in (lines.hook, lines.payoff)
                       if len(line.narration.split()) > MAX_LINE_WORDS]
            faults += [f"the figure {n:g} is not in the episode" for line in (lines.hook, lines.payoff)
                       for n in numbers(f"{line.title} . {line.narration}") if n not in stated]
            if not faults:
                break
        else:
            raise BrandSafetyBlock(f"the Short's new lines are still not usable: {'; '.join(faults[:3])}")

        hook = self._voice(ctx, Scene(1, "ShortHook", lines.hook.narration, {"title": lines.hook.title}), bible)
        payoff = self._voice(ctx, Scene(window.last - window.first + 3, "ShortPayoff", lines.payoff.narration,
                                        {"title": lines.payoff.title}, sfx=[SfxCue("chime", LEAD_IN_S)]), bible)
        short = slice_short(episode, window, hook, payoff)
        if short.scenes[-1].end_s > MAX_S:
            raise QualityFloor(f"the Short came out {short.scenes[-1].end_s:.0f} seconds long")
        with ctx.conn.transaction():
            for s in short.scenes:
                data = s.to_dict()
                ctx.conn.execute(
                    "INSERT INTO scenes (video_id, revision, scene_no, start_s, end_s, narration, composition_id, "
                    "props, citations, sfx, voice) VALUES (%s,0,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (ctx.video["id"], s.scene_no, round(s.start_s, 2), round(s.end_s, 2), s.narration,
                     s.composition_id, Jsonb(s.props), Jsonb(s.citations or []),
                     Jsonb(data["sfx"]) if "sfx" in data else None, Jsonb(data["voice"])))

    # -- picture ---------------------------------------------------------------------------------

    def provenance_check(self, ctx: Context) -> Advance:
        ledger.verify(ctx.conn, ctx.video["id"])
        return Advance("rendering")

    def _bundle(self) -> Path:
        target = thumbnails.object_dir() / "bundles" / ledger.renderer_version()
        if not (target / "index.html").is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                bundle(Path(tmp) / "site")
                shutil.rmtree(target, ignore_errors=True)
                os.replace(Path(tmp) / "site", target)
        return target

    def rendering(self, ctx: Context) -> Advance:
        video_id, bible = ctx.video["id"], _bible(ctx)
        ledger.verify(ctx.conn, video_id)
        cut = timed(_cut(ctx))
        from contentos.pipeline.pipeline_wiring import pipeline_wiring_enabled, run_pre_render_visual_hook

        if pipeline_wiring_enabled():
            storyboard = [
                {
                    "scene_id": f"scene_{s.scene_no:02d}",
                    "composition": s.composition_id,
                    "remotion_props": s.props,
                    "still": {"clipped_text": False, "slide_deck_look": False},
                }
                for s in cut.scenes
            ]
            vis = run_pre_render_visual_hook(storyboard)
            if not vis.passed:
                log.warning(
                    "PR6 visual judge on video %s: %s",
                    video_id,
                    [f.rule_id for f in vis.faults],
                )
        root = media_dir(video_id) / "render"
        root.mkdir(parents=True, exist_ok=True)
        ids = {r["scene_no"]: r["id"] for r in ctx.conn.execute(
            "SELECT id, scene_no FROM scenes WHERE video_id = %s AND revision = %s", (video_id, cut.revision))}

        # One render job per scene, so a restart or a failure only repeats the scenes that are not done.
        chunks, hashes = [], []
        for s in cut.scenes:
            props = {**s.to_dict(), "voice": s.to_dict()["voice"]["words"]}
            props_hash = digest([props, bible, ledger.renderer_version(), cut.width, cut.height])
            span = (round(s.start_s * cut.fps), round(s.end_s * cut.fps) - 1)

            def draw(out: Path, span=span):
                ledger.verify(ctx.conn, video_id)  # a licence may be withdrawn mid-render
                render_video(bible, cut, out, concurrency=self.concurrency, frames=span,
                             serve_url=str(self._bundle()))

            chunks.append(self._job(ctx, "scene", ids[s.scene_no], s.composition_id, props_hash,
                                    root / f"{props_hash}.mp4", draw)[0])
            hashes.append(props_hash)

        audio = media_dir(video_id) / "audio.m4a"
        if not audio.is_file():
            raise QualityFloor("the mastered audio is gone")

        def assemble(out: Path):
            listing, picture = root / "chunks.txt", root / "picture.mp4"
            listing.write_text("".join(f"file '{c.resolve()}'\n" for c in chunks))
            ffmpeg.run("-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", picture)
            mastering.mux(picture, audio, out)
            picture.unlink()

        composition = "Short" if cut.height > cut.width else "LongForm"
        whole = digest([hashes, file_sha(audio)])
        master, sha = self._job(ctx, "full", None, composition, whole, root / f"{whole}.mp4", assemble)
        key = f"masters/{sha}.mp4"
        self.store.put_file(key, master, content_type="video/mp4")
        loudness = ffmpeg.measure_loudness(master)
        seconds = ctx.conn.execute("SELECT sum(render_seconds) AS s FROM render_jobs WHERE video_id = %s AND "
                                   "kind = 'scene'", (video_id,)).fetchone()["s"]
        ctx.conn.execute(
            "UPDATE render_jobs SET integrated_lufs = %s, true_peak_dbtp = %s, max_static_s = %s, "
            "render_seconds = %s WHERE video_id = %s AND kind = 'full' AND props_hash = %s",
            (loudness["integrated_lufs"], loudness["true_peak_dbtp"],
             max(r.duration_s for r in audit.shot_runs(master)), seconds, video_id, whole))
        return Advance("preflight", {"master_object_key": key, "duration_s": round(_probe(master)[2], 2)})

    def _job(self, ctx: Context, kind: str, scene_id, composition: str, props_hash: str, out: Path,
             make) -> tuple[Path, str]:
        """Run one render job once. A finished output that is still on disk and unchanged is reused."""
        key = (ctx.video["id"], kind, composition, props_hash)
        where = "video_id = %s AND kind = %s AND composition_id = %s AND props_hash = %s"
        row = ctx.conn.execute(f"SELECT * FROM render_jobs WHERE {where}", key).fetchone()
        if row and row["status"] == "succeeded" and out.is_file() and file_sha(out) == row["output_sha256"]:
            return out, row["output_sha256"]
        if row and row["status"] != "succeeded" and row["attempt"] >= MAX_RENDER_ATTEMPTS:
            raise QualityFloor(f"{composition}: {MAX_RENDER_ATTEMPTS} renders failed")
        ctx.conn.execute(
            "INSERT INTO render_jobs (video_id, kind, composition_id, props_hash, scene_id, status, attempt) "
            "VALUES (%s,%s,%s,%s,%s,'running',1) ON CONFLICT (video_id, kind, composition_id, props_hash) "
            "DO UPDATE SET status = 'running', attempt = least(render_jobs.attempt + 1, 3)", (*key, scene_id))
        partial = out.with_name(f"{out.stem}.part.mp4")
        partial.unlink(missing_ok=True)
        started = os.times()
        try:
            make(partial)
        except Exception:
            ctx.conn.execute(f"UPDATE render_jobs SET status = 'failed' WHERE {where}", key)
            raise
        os.replace(partial, out)
        sha = file_sha(out)
        ctx.conn.execute(
            f"UPDATE render_jobs SET status = 'succeeded', output_object_key = %s, output_sha256 = %s, "
            f"render_seconds = %s WHERE {where}",
            (key_of(out), sha, round(os.times().elapsed - started.elapsed, 1), *key))
        return out, sha

    # -- pre-flight ------------------------------------------------------------------------------

    def preflight(self, ctx: Context) -> Advance:
        video, video_id = ctx.video, ctx.video["id"]
        short = video["kind"] == "derivative_short"
        ledger.verify(ctx.conn, video_id)
        if not is_fake_youtube(self.youtube) and (stand_ins := stand_in_voices(ctx.conn, video_id)):
            fault = f"the narration is a placeholder voice ({', '.join(stand_ins)}), which cannot be published"
            ctx.conn.execute("INSERT INTO compliance_audits (video_id, gate, verdict, rule_version, findings) "
                             "VALUES (%s,'preflight','fail','preflight@1',%s)", (video_id, Jsonb([{"faults": [fault]}])))
            raise ProvenanceError(f"pre-flight: {fault}")
        cut = timed(_cut(ctx))
        try:
            master = self.store.local_path(video["master_object_key"], thumbnails.object_dir() / "cache")
        except FileNotFoundError:
            master = None
        sha = file_sha(master) if master and master.is_file() else None
        if sha is None or master.stem != sha:
            raise QualityFloor("the master file is missing or has changed since it was rendered")

        topic = ctx.conn.execute("SELECT headline, sources FROM topics WHERE id = %s",
                                 (video["topic_id"],)).fetchone()
        cited = {c["url"]: c["title"] for s in cut.scenes for c in s.citations or []}
        description = "\n".join([topic["headline"], "", "Sources:", *(f"{t}: {u}" for u, t in cited.items())])
        thumbnail = ctx.conn.execute("SELECT thumbnail_text FROM packaging_variants WHERE video_id = %s "
                                     "AND is_selected", (video_id,)).fetchone()
        texts = [("title", video["title"]), ("thumbnail", thumbnail["thumbnail_text"]), ("narration", description)]
        for s in cut.scenes:
            texts += [("narration", s.narration),
                      ("on_screen", " ".join(manifest.visible_text(s.composition_id, s.props)))]
        found = [hit for surface, text in texts for hit in lint.hits(text, surface)]
        ctx.conn.execute("INSERT INTO compliance_audits (video_id, gate, verdict, rule_version, findings) "
                         "VALUES (%s,'brand_safety',%s,%s,%s)",
                         (video_id, "fail" if found else "pass", lint.version(), Jsonb(found)))
        if found:
            raise BrandSafetyBlock(f"the linter blocks the finished video ({len(found)} hits)")

        loudness = ffmpeg.measure_loudness(master)
        width, height, seconds = _probe(master)
        static = max(r.duration_s for r in audit.shot_runs(master))
        measured = {**loudness, "width": width, "height": height, "duration_s": seconds,
                    "longest_static_s": round(static, 2)}
        faults = [message for failed, message in (
            (not mastering.in_spec(**loudness), f"loudness out of spec: {loudness}"),
            (static > audit.MAX_STATIC_S, f"static shot of {static:.1f}s"),
            ((width, height) != (cut.width, cut.height), f"resolution is {width}x{height}"),
            (abs(seconds - cut.scenes[-1].end_s) > 0.5, f"duration {seconds:.1f}s differs from the script"),
            (short and seconds > MAX_S, f"a Short of {seconds:.0f}s is over {MAX_S:.0f}s")) if failed]
        faults += [f"scene {s.scene_no}: {f}" for s in cut.scenes
                   for f in diagrams.map_faults(s.composition_id, s.props, self.places)]
        from contentos.pipeline.pipeline_wiring import pipeline_wiring_enabled, run_post_render_production_hook

        if pipeline_wiring_enabled():
            sfx_events = []
            for s in cut.scenes:
                for cue in s.sfx or []:
                    sfx_events.append(
                        {"scene_id": f"scene_{s.scene_no:02d}", "cue_id": str(cue.name or "none").lower()}
                    )
            prod = run_post_render_production_hook(
                {
                    "keyframes": [
                        {
                            "scene_id": f"scene_{s.scene_no:02d}",
                            "t_s": round(s.start_s, 2),
                            "static_hold_s": round(static, 2),
                        }
                        for s in cut.scenes[:1]
                    ],
                    "sfx_events": sfx_events,
                    "duration_s": seconds,
                }
            )
            if not prod.passed:
                from contentos.quality.faults import FaultSeverity

                for f in prod.faults:
                    if f.severity in (FaultSeverity.BLOCKER, FaultSeverity.ERROR):
                        faults.append(f"production judge {f.rule_id}: {f.evidence}")
        ctx.conn.execute("INSERT INTO compliance_audits (video_id, gate, verdict, rule_version, findings) "
                         "VALUES (%s,'preflight',%s,%s,%s)",
                         (video_id, "fail" if faults else "pass", "preflight@1",
                          Jsonb([{"faults": faults, **measured}])))
        if faults:
            # Rendering the same inputs again gives the same file, so a person has to look.
            raise QualityFloor("pre-flight: " + "; ".join(faults))
        if not short:
            ctx.conn.execute(
                "INSERT INTO videos (idempotency_key, channel_id, topic_id, parent_video_id, show_bible_version_id, "
                "kind) VALUES (%s,%s,%s,%s,%s,'derivative_short') ON CONFLICT (idempotency_key) DO NOTHING",
                (f"short:{video_id}:1", video["channel_id"], video["topic_id"], video_id,
                 video["show_bible_version_id"]))
        return Advance("uploading", {"master_sha256": sha, "description": description})
