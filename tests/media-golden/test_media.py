import hashlib
import json
import math
from array import array
from pathlib import Path

import jsonschema
import pytest

from contentos.media import audit, ffmpeg, mastering, synth
from contentos.media.models import Scene, SceneManifest, SfxCue, Voice, scene_frames, timed
from contentos.media.produce import master_audio, sfx_cues, voice_scene
from contentos.media.sample import build_manifests
from contentos.media.shorts import select_shorts
from contentos.media.tts import FakeLocalTTS, ProportionalTimestamper

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    out = tmp_path_factory.mktemp("sample")
    _, episode, short = build_manifests(out)
    return out, episode, short


def test_manifests_follow_the_shared_schema(sample):
    schema = json.loads((ROOT / "packages/contracts/schemas/scene_manifest.schema.json").read_text())
    _, episode, short = sample
    for manifest in (episode, short):
        jsonschema.validate(manifest.to_dict(), schema)
        assert SceneManifest.from_dict(manifest.to_dict()) == manifest
    assert (short.kind, short.width, short.height) == ("derivative_short", 1080, 1920)
    assert [short.scenes[0].composition_id, short.scenes[-1].composition_id] == ["ShortHook", "ShortPayoff"]
    assert 20 <= short.scenes[-1].end_s <= 59


def test_duration_comes_from_voice_audio():
    assert scene_frames(5.45, 30) == 180
    assert scene_frames(5.46, 30) == 181


def test_master_is_in_spec_with_music_ducked_18_db(sample):
    out, episode, _ = sample
    audio, report = master_audio(episode, out / "public", out / "work")
    assert mastering.in_spec(**ffmpeg.measure_loudness(audio))
    assert report.duck_db == pytest.approx(mastering.DUCK_DB, abs=1.0)
    assert {p.name for p in (out / "work/stems").iterdir()} == {"voice.wav", "music.ducked.wav", "sfx.wav"}


def test_fake_tts_and_timestamps_work_without_flite(tmp_path, bible):
    text = "Nobody wrote the reason down."
    speech = FakeLocalTTS(engine="tone").synthesize(text, bible["voice_id"], tmp_path / "a.wav", target_wpm=150)
    assert speech.duration_s == pytest.approx(5 / 150 * 60, abs=0.05)
    words = ProportionalTimestamper().align(speech.path, text)
    assert [w.word for w in words] == text.split()
    assert all(a.end_s <= b.start_s + 1e-3 for a, b in zip(words, words[1:]))
    assert words[-1].end_s == pytest.approx(speech.duration_s, abs=0.01)


def test_voice_scene_stores_a_relative_path(tmp_path, bible):
    scene = voice_scene(Scene(1, "ColdOpen", "One clock."), bible, tmp_path, tts=FakeLocalTTS(engine="tone"))
    assert not Path(scene.voice.audio_path).is_absolute()
    assert (tmp_path / scene.voice.audio_path).is_file()


def test_short_selection_prefers_a_standalone_hook_and_skips_the_outro():
    lines = [
        ("ColdOpen", "So that is the background."),
        ("KeyTerm", "Why did nobody ever wind it?"),
        ("Timeline", "The bell cracked first."),
        ("Outro", "Goodbye."),
    ]
    scenes = [Scene(i, c, text, voice=Voice("x.wav", 11.0)) for i, (c, text) in enumerate(lines, 1)]
    manifest = timed(SceneManifest("5f0d6c1e-3b0a-4f5e-9a57-0c2f6d1b7e01", "s", scenes))
    (best,) = select_shorts(manifest, 1)
    assert (best.first, best.last) == (1, 2)
    picks = select_shorts(manifest, 3)
    assert all(c.last < 3 and 20 <= c.duration_s <= 59 for c in picks)


def _clip(path: Path, source: str) -> Path:
    ffmpeg.run("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", path)
    return path


def test_audit_flags_a_shot_static_for_over_six_seconds(tmp_path):
    video = _clip(tmp_path / "static.mp4", "color=c=0x101418:s=320x180:d=8:r=30")
    (shot,) = audit.audit_static_shots(video)
    assert shot.duration_s == pytest.approx(8, abs=0.3)


def test_audit_accepts_a_change_every_four_seconds(tmp_path):
    graph = (
        "color=c=0x101418:s=320x180:d=12:r=30[bg];color=c=0xffb000:s=100x100:d=12:r=30[box];"
        "[bg][box]overlay=x='mod(floor(t/4),3)*100':y=40"
    )
    video = _clip(tmp_path / "moving.mp4", graph)
    assert audit.audit_static_shots(video) == []


def test_true_peak_ceiling_holds_for_a_hot_input(tmp_path):
    loud = array("h", (int(32000 * math.sin(2 * math.pi * 997 * i / ffmpeg.RATE)) for i in range(ffmpeg.RATE * 6)))
    ffmpeg.write_wav(tmp_path / "hot.wav", loud)
    bed = synth.music_bed(tmp_path / "bed.wav", seconds=4)
    stems = mastering.Stems(tmp_path / "hot.wav", bed, synth.sfx("chime", tmp_path / "c.wav"))
    lufs, peak = mastering.master(stems, tmp_path / "out.m4a")
    assert mastering.in_spec(lufs, peak)


@pytest.mark.parametrize("show", ["route", "blueprint"])
def test_sample_shows_follow_the_shared_schema(show):
    schema = json.loads((ROOT / "packages/contracts/schemas/show_bible.schema.json").read_text())
    path = ROOT / f"workers/contentos/media/samples/{show}/show_bible.json"
    jsonschema.validate(json.loads(path.read_text(encoding="utf-8")), schema)


def test_map_data_matches_its_provenance_record():
    folder = ROOT / "packages/remotion/src/mapdata"
    record = json.loads((folder / "world.provenance.json").read_text())
    assert hashlib.sha256((ROOT / record["object_key"]).read_bytes()).hexdigest() == record["sha256"]
    assert (ROOT / record["receipt_object_key"]).is_file()
    assert record["license_url"].startswith("https://www.naturalearthdata.com/")
    assert record["attribution_text"] == "Made with Natural Earth."


def test_manifest_sfx_cues_are_placed_in_the_sfx_stem(tmp_path, bible):
    scenes = [
        voice_scene(Scene(1, "ColdOpen", "One clock."), bible, tmp_path, tts=FakeLocalTTS(engine="tone")),
        voice_scene(Scene(2, "Outro", "It stopped."), bible, tmp_path, tts=FakeLocalTTS(engine="tone")),
    ]
    scenes[1].sfx = [SfxCue("chime", 0.5)]
    manifest = timed(SceneManifest("5f0d6c1e-3b0a-4f5e-9a57-0c2f6d1b7e01", "s", scenes))
    assert SceneManifest.from_dict(manifest.to_dict()) == manifest
    at = manifest.scenes[1].start_s + 0.5
    assert sfx_cues(manifest) == [("chime", pytest.approx(at))]
    master_audio(manifest, tmp_path, tmp_path / "work")
    stem = ffmpeg.read_mono(tmp_path / "work/stems/sfx.wav")
    onset = next(i for i, v in enumerate(stem) if abs(v) > 100) / ffmpeg.RATE
    assert onset == pytest.approx(at, abs=0.01)
