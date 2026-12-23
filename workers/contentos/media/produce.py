"""Script manifest to finished file: voice, timing, silent Remotion render, stem mastering, audit."""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from . import audit, ffmpeg, mastering, synth
from .tts import FakeLocalTTS, ProportionalTimestamper, TTSAdapter, WordTimestamper
from .models import LEAD_IN_S, Scene, SceneManifest, Voice, timed

REMOTION_DIR = Path(__file__).resolve().parents[3] / "packages" / "remotion"


def voice_scene(
    scene: Scene,
    bible: dict[str, Any],
    public_dir: Path,
    tts: TTSAdapter | None = None,
    aligner: WordTimestamper | None = None,
) -> Scene:
    """Synthesize and align one scene. `audio_path` is stored relative to `public_dir`."""
    tts, aligner = tts or FakeLocalTTS(), aligner or ProportionalTimestamper()
    rel = f"voice/scene-{scene.scene_no:03d}-{scene.composition_id}.wav"
    speech = tts.synthesize(scene.narration, bible["voice_id"], public_dir / rel, target_wpm=bible["target_wpm"])
    words = aligner.align(speech.path, scene.narration)
    return replace(scene, voice=Voice(rel, round(speech.duration_s, 3), words))


def sfx_cues(manifest: SceneManifest) -> list[tuple[str, float]]:
    """A chime on the opening and closing cards, a soft whoosh on every other scene change."""
    return [
        ("chime" if i == 0 or s.composition_id in ("Outro", "ShortPayoff") else "whoosh", s.start_s)
        for i, s in enumerate(manifest.scenes)
    ]


def master_audio(manifest: SceneManifest, voice_dir: Path, work: Path) -> tuple[Path, mastering.MasterReport]:
    manifest = timed(manifest)
    total = manifest.scenes[-1].end_s
    clips = [mastering.Placement(voice_dir / s.voice.audio_path, s.start_s + LEAD_IN_S) for s in manifest.scenes]
    cues = [mastering.Placement(synth.sfx(n, work / f"{n}.wav"), at) for n, at in sfx_cues(manifest)]
    bed = synth.music_bed(work / "bed.wav")
    stems, duck_db = mastering.build_stems(clips, cues, bed, total, work / "stems")
    mastered = work / "master.m4a"
    lufs, peak = mastering.master(stems, mastered)
    return mastered, mastering.MasterReport(lufs, peak, round(duck_db, 2), round(total, 3))


def render_video(
    bible: dict[str, Any], manifest: SceneManifest, out_path: Path, *, concurrency: int = 2
) -> float:
    """Render picture only and return the wall-clock seconds it took."""
    props = out_path.with_suffix(".props.json")
    props.write_text(json.dumps({"bible": bible, "manifest": manifest.to_dict()}), encoding="utf-8")
    composition = "Short" if manifest.height > manifest.width else "LongForm"
    started = time.monotonic()
    subprocess.run(
        ["pnpm", "exec", "remotion", "render", "src/index.ts", composition, str(out_path.resolve()),
         f"--props={props.resolve()}", "--muted", f"--concurrency={concurrency}", "--log=error"],
        cwd=REMOTION_DIR, check=True,
    )
    return time.monotonic() - started


def produce(
    bible: dict[str, Any], manifest: SceneManifest, voice_dir: Path, out_path: Path, *, concurrency: int = 2
) -> dict[str, Any]:
    """Render and master a voiced manifest. Raises if loudness or the static-shot audit fails."""
    manifest = timed(manifest)
    work = out_path.parent / f"{out_path.stem}.work"
    work.mkdir(parents=True, exist_ok=True)
    (work / "manifest.json").write_text(json.dumps(manifest.to_dict(), indent=2), encoding="utf-8")

    silent = work / "picture.mp4"
    render_s = render_video(bible, manifest, silent, concurrency=concurrency)
    audio, report = master_audio(manifest, voice_dir, work)
    mastering.mux(silent, audio, out_path)

    final = ffmpeg.measure_loudness(out_path)
    if not mastering.in_spec(**final):
        raise mastering.MasteringError(f"{out_path.name} is out of spec: {final}")
    runs = audit.shot_runs(out_path)
    static = [asdict(r) for r in runs if r.duration_s > audit.MAX_STATIC_S]
    frames = round(report.duration_s * manifest.fps)
    result = {
        "file": out_path.name,
        **final,
        "duck_db": report.duck_db,
        "duration_s": report.duration_s,
        "render_s": round(render_s, 1),
        "render_fps": round(frames / render_s, 2),
        "render_s_per_video_s": round(render_s / report.duration_s, 2),
        "longest_static_s": round(max(r.duration_s for r in runs), 2),
        "static_shots": static,
        "concurrency": concurrency,
    }
    out_path.with_suffix(".report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if static:
        raise RuntimeError(f"{out_path.name} has static shots: {static}")
    return result
