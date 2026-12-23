"""Code-generated music bed and sound effects, so samples need no third-party audio."""

from __future__ import annotations

import math
import random
from array import array
from pathlib import Path

from . import ffmpeg

_CHORDS = ((220.0, 261.63, 329.63), (174.61, 220.0, 261.63), (130.81, 196.0, 329.63), (196.0, 246.94, 293.66))


def music_bed(out_path: Path, seconds: float = 16.0, rate: int = ffmpeg.RATE) -> Path:
    """A soft four-chord pad that loops cleanly."""
    per_chord = seconds / len(_CHORDS)
    samples = array("h")
    for chord in _CHORDS:
        n = int(per_chord * rate)
        steps = [2 * math.pi * f / rate for f in chord]
        for i in range(n):
            swell = min(1.0, i / (0.6 * rate), (n - i) / (0.6 * rate))
            pulse = 0.85 + 0.15 * math.sin(2 * math.pi * 2 * i / rate)
            samples.append(int(4500 * swell * pulse * sum(math.sin(s * i) for s in steps)))
    ffmpeg.write_wav(out_path, samples, rate)
    return out_path


def sfx(name: str, out_path: Path, rate: int = ffmpeg.RATE) -> Path:
    rng = random.Random(name)
    samples = array("h")
    if name == "whoosh":
        n, low = int(0.45 * rate), 0.0
        for i in range(n):
            low += (rng.uniform(-1, 1) - low) * (0.02 + 0.2 * i / n)
            samples.append(int(14000 * math.sin(math.pi * i / n) ** 2 * low))
    elif name == "chime":
        for i in range(int(0.8 * rate)):
            t = i / rate
            tone = math.sin(2 * math.pi * 880 * t) + 0.5 * math.sin(2 * math.pi * 1320 * t)
            samples.append(int(7000 * min(1.0, t / 0.005) * math.exp(-5 * t) * tone))
    else:
        raise ValueError(f"unknown sfx {name!r}")
    ffmpeg.write_wav(out_path, samples, rate)
    return out_path
