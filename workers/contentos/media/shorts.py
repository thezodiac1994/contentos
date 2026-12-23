"""Tier 0 Shorts pre-ranking: pick 20 to 59 second runs of scenes and slice them into a new manifest."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, replace

from .models import Scene, SceneManifest, timed

MIN_S = 20.0
MAX_S = 59.0

_DANGLING = {"and", "but", "so", "because", "this", "that", "these", "those", "it", "they", "he", "she", "then",
             "also", "however", "which", "instead", "next", "finally"}
_TENSION = {"never", "nobody", "no", "why", "how", "only", "first", "last", "secret", "wrong", "mistake", "vanished",
            "until", "but", "stopped", "lost", "impossible"}
_EXCLUDED = {"Outro", "ChapterCard"}


@dataclass(frozen=True)
class ShortCandidate:
    first: int  # index into manifest.scenes
    last: int  # inclusive
    duration_s: float
    score: float


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def score_window(scenes: list[Scene]) -> float:
    opening = _words(re.split(r"(?<=[.?!])\s", scenes[0].narration.strip())[0])
    if not opening:
        return 0.0
    hook = (
        (2.0 if any(w.isdigit() for w in opening) else 0.0)
        + (2.0 if scenes[0].narration.split(".")[0].rstrip().endswith("?") or "?" in scenes[0].narration[:120] else 0.0)
        + min(3.0, sum(w in _TENSION for w in opening))
        + (1.0 if len(opening) <= 14 else 0.0)
    )
    standalone = -4.0 if opening[0] in _DANGLING else 2.0
    ending = scenes[-1].narration.rstrip()
    payoff = 1.0 if ending.endswith((".", "!")) else 0.0
    return hook + standalone + payoff


def select_shorts(
    manifest: SceneManifest, count: int = 3, *, reserve_s: float = 0.0, min_s: float = MIN_S, max_s: float = MAX_S
) -> list[ShortCandidate]:
    """Best non-overlapping windows. `reserve_s` leaves room for the new hook and payoff."""
    scenes = timed(manifest).scenes
    candidates = []
    for first in range(len(manifest.scenes)):
        for last in range(first, len(manifest.scenes)):
            if manifest.scenes[last].composition_id in _EXCLUDED:
                break
            duration = scenes[last].end_s - scenes[first].start_s + reserve_s
            if duration > max_s:
                break
            if duration >= min_s:
                score = score_window(manifest.scenes[first : last + 1])
                candidates.append(ShortCandidate(first, last, round(duration, 3), score))
    chosen: list[ShortCandidate] = []
    for cand in sorted(candidates, key=lambda c: (-c.score, c.duration_s, c.first)):
        if len(chosen) < count and all(cand.last < c.first or cand.first > c.last for c in chosen):
            chosen.append(cand)
    return chosen


def slice_short(
    manifest: SceneManifest, candidate: ShortCandidate, hook: Scene, payoff: Scene | None = None
) -> SceneManifest:
    """A new 9:16 manifest: the new opening line, the selected scenes, then the payoff."""
    picked = manifest.scenes[candidate.first : candidate.last + 1]
    scenes = [hook, *picked, *([payoff] if payoff else [])]
    return timed(
        replace(
            manifest,
            video_id=str(uuid.uuid5(uuid.UUID(manifest.video_id), f"short-{candidate.first}-{candidate.last}")),
            kind="derivative_short",
            width=1080,
            height=1920,
            scenes=[replace(s, scene_no=i, is_midroll_marker=None) for i, s in enumerate(scenes, 1)],
        )
    )
