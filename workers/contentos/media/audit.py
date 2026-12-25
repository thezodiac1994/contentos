"""Static-shot audit by pixel differencing on the rendered file."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import ffmpeg

MAX_STATIC_S = float(os.environ.get("CONTENTOS_MAX_STATIC_S", "6"))
SAMPLE_FPS = 5
# A visual change is this share of pixels moving by this many grey levels since the last change.
# Comparing with the last change, not the previous frame, lets slow reveals add up while
# encoder noise and faint background drift never do.
CHANGED_SHARE = 0.02
PIXEL_DELTA = 24


@dataclass(frozen=True)
class StaticShot:
    start_s: float
    end_s: float

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


def static_runs(frames: Iterable[bytes], fps: float) -> Iterator[StaticShot]:
    reference, start, index = None, 0, 0
    for index, frame in enumerate(frames, 1):
        if reference is None:
            reference = frame
            continue
        moved = sum(abs(a - b) > PIXEL_DELTA for a, b in zip(frame, reference))
        if moved >= CHANGED_SHARE * len(frame):
            yield StaticShot(start / fps, (index - 1) / fps)
            reference, start = frame, index - 1
    if reference is not None:
        yield StaticShot(start / fps, index / fps)


def _gray_frames(video: Path) -> tuple[list[bytes], int]:
    width, height = 96, 96
    raw = ffmpeg.run(
        "-i", video, "-map", "0:v:0", "-vf", f"fps={SAMPLE_FPS},scale={width}:{height}:flags=area,format=gray",
        "-f", "rawvideo", "-", capture_stdout=True,
    ).stdout
    size = width * height
    return [raw[i : i + size] for i in range(0, len(raw), size)], size


def shot_runs(video: Path) -> list[StaticShot]:
    frames, _ = _gray_frames(video)
    return list(static_runs(frames, SAMPLE_FPS))


def audit_static_shots(video: Path, max_static_s: float = MAX_STATIC_S) -> list[StaticShot]:
    """Every stretch longer than `max_static_s` with no visual change. Empty means pass."""
    return [shot for shot in shot_runs(video) if shot.duration_s > max_static_s + 1e-9]
