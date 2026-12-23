"""Voice, music and SFX stay separate stems until this final mix.

voice ─┐
music ─┼─ duck under voice ─ mix ─ two-pass loudnorm ─ AAC 384k ─ re-measure
sfx  ──┘
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import ffmpeg

TARGET_LUFS = -14.0
LUFS_TOLERANCE = 0.5
MAX_TRUE_PEAK = -1.0
DUCK_DB = 18.0  # music level below the narration while someone speaks
PAUSE_LIFT_DB = 8.0  # music rises this much in pauses
SFX_BELOW_VOICE_DB = 8.0

_BLOCK_S = 0.01


@dataclass(frozen=True)
class Placement:
    path: Path
    at_s: float


@dataclass(frozen=True)
class Stems:
    voice: Path
    music: Path  # ducked
    sfx: Path


@dataclass(frozen=True)
class MasterReport:
    integrated_lufs: float
    true_peak_dbtp: float
    duck_db: float
    duration_s: float

    def to_dict(self) -> dict:
        return asdict(self)


class MasteringError(RuntimeError):
    pass


def _read(path: Path) -> np.ndarray:
    return np.frombuffer(ffmpeg.read_mono(path).tobytes(), dtype=np.int16)


def _write(path: Path, samples: np.ndarray) -> Path:
    ffmpeg.write_wav(path, np.clip(samples, -32768, 32767).astype(np.int16))
    return path


def place(clips: list[Placement], total_s: float, out_path: Path) -> Path:
    track = np.zeros(int(round(total_s * ffmpeg.RATE)), dtype=np.int32)
    for clip in clips:
        start = int(round(clip.at_s * ffmpeg.RATE))
        samples = _read(clip.path)[: max(0, len(track) - start)]
        track[start : start + len(samples)] += samples
    return _write(out_path, track)


def speech_blocks(voice: Path, threshold_db: float = -45.0, hold_s: float = 0.25) -> np.ndarray:
    """True for every 10 ms block where the narrator is talking, bridging gaps between words."""
    size = int(_BLOCK_S * ffmpeg.RATE)
    samples = _read(voice).astype(np.float64)
    samples = np.pad(samples, (0, -len(samples) % size)).reshape(-1, size)
    loud = np.sqrt((samples**2).mean(axis=1)) > 32768 * ffmpeg.db_to_gain(threshold_db)
    hold = int(hold_s / _BLOCK_S)
    on = np.flatnonzero(loud)
    for a, b in zip(on, on[1:]):
        if b - a <= hold:
            loud[a:b] = True
    return loud


def duck_envelope(speech: np.ndarray, out_path: Path, attack_s: float = 0.15, release_s: float = 0.4) -> Path:
    """Gain track: 1.0 in pauses, -PAUSE_LIFT_DB under speech. Ramps down before speech starts."""
    low = ffmpeg.db_to_gain(-PAUSE_LIFT_DB)
    down = (1 - low) / (attack_s / _BLOCK_S)
    up = (1 - low) / (release_s / _BLOCK_S)
    gains = np.where(speech, low, 1.0)
    for i in range(1, len(gains)):
        gains[i] = min(gains[i], gains[i - 1] + up)
    for i in range(len(gains) - 2, -1, -1):
        gains[i] = min(gains[i], gains[i + 1] + down)
    return _write(out_path, np.repeat(gains * 32767, int(_BLOCK_S * ffmpeg.RATE)))


def build_stems(
    voice_clips: list[Placement], sfx_clips: list[Placement], music_loop: Path, total_s: float, out_dir: Path
) -> tuple[Stems, float]:
    """Write three stems at mix level and return them with the measured duck depth in dB."""
    out_dir.mkdir(parents=True, exist_ok=True)
    voice = place(voice_clips, total_s, out_dir / "voice.wav")
    sfx = place(sfx_clips, total_s, out_dir / "sfx.wav")
    voice_lufs = ffmpeg.measure_loudness(voice)["integrated_lufs"]

    looped = out_dir / "music.loop.wav"
    ffmpeg.run("-stream_loop", "-1", "-i", music_loop, "-t", f"{total_s:.3f}", "-ac", "1", "-ar", str(ffmpeg.RATE), looped)
    bed_gain = voice_lufs - DUCK_DB + PAUSE_LIFT_DB - ffmpeg.measure_loudness(looped)["integrated_lufs"]
    speech = speech_blocks(voice)
    envelope = duck_envelope(speech, out_dir / "music.envelope.wav")
    music = out_dir / "music.ducked.wav"
    ffmpeg.run(
        "-i", looped, "-i", envelope, "-filter_complex",
        f"[0:a]volume={bed_gain:.2f}dB,aformat=sample_fmts=fltp[m];[1:a]aformat=sample_fmts=fltp[e];"
        f"[m][e]amultiply,afade=t=out:st={max(0.0, total_s - 1.5):.3f}:d=1.5",
        "-t", f"{total_s:.3f}", music,
    )
    duck_db = voice_lufs - _loudness_during(music, speech, out_dir / "music.speech-only.wav")

    if sfx_clips:
        loudest = max(1, int(np.abs(_read(sfx).astype(np.int32)).max()))
        voice_peak = max(1, int(np.abs(_read(voice).astype(np.int32)).max()))
        gain = voice_peak * ffmpeg.db_to_gain(-SFX_BELOW_VOICE_DB) / loudest
        scaled = out_dir / "sfx.scaled.wav"
        ffmpeg.run("-i", sfx, "-af", f"volume={gain:.4f}", scaled)
        scaled.replace(sfx)
    looped.unlink()
    envelope.unlink()
    return Stems(voice, music, sfx), duck_db


def _loudness_during(path: Path, speech: np.ndarray, temp: Path) -> float:
    samples = _read(path)
    mask = np.repeat(speech, int(_BLOCK_S * ffmpeg.RATE))[: len(samples)]
    _write(temp, samples[: len(mask)][mask])
    value = ffmpeg.measure_loudness(temp)["integrated_lufs"]
    temp.unlink()
    return value


def master(stems: Stems, out_path: Path) -> tuple[float, float]:
    """Mix and normalise to AAC. Raises unless the encoded file itself is within spec."""
    mix = out_path.with_suffix(".premix.wav")
    ffmpeg.run(
        "-i", stems.voice, "-i", stems.music, "-i", stems.sfx, "-filter_complex",
        # The limiter trims speech peaks so loudnorm can stay linear instead of pumping.
        "amix=inputs=3:normalize=0,alimiter=limit=0.5:level=false:attack=3:release=60,aformat=channel_layouts=stereo",
        "-ar", str(ffmpeg.RATE), "-c:a", "pcm_f32le", mix,
    )
    ceiling = MAX_TRUE_PEAK - 0.5
    measured: dict[str, float] = {}
    try:
        for _ in range(3):
            base = f"loudnorm=I={TARGET_LUFS}:TP={ceiling}:LRA=11"
            log = ffmpeg.run("-i", mix, "-af", f"{base}:print_format=json", "-f", "null", "-").stderr.decode()
            first = json.loads(log[log.rindex("{") : log.rindex("}") + 1])
            second = (
                f"{base}:linear=true:measured_I={first['input_i']}:measured_TP={first['input_tp']}"
                f":measured_LRA={first['input_lra']}:measured_thresh={first['input_thresh']}"
                f":offset={first['target_offset']}"
            )
            ffmpeg.run("-i", mix, "-af", second, "-ar", str(ffmpeg.RATE), "-c:a", "aac", "-b:a", "384k", out_path)
            measured = ffmpeg.measure_loudness(out_path)
            if in_spec(**measured):
                return measured["integrated_lufs"], measured["true_peak_dbtp"]
            ceiling -= 0.5
    finally:
        mix.unlink(missing_ok=True)
    raise MasteringError(f"cannot reach loudness spec: {measured}")


def in_spec(integrated_lufs: float, true_peak_dbtp: float) -> bool:
    return abs(integrated_lufs - TARGET_LUFS) <= LUFS_TOLERANCE and true_peak_dbtp <= MAX_TRUE_PEAK


def mux(video: Path, audio: Path, out_path: Path) -> Path:
    ffmpeg.run(
        "-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", out_path
    )
    return out_path
