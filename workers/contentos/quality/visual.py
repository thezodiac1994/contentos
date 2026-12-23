"""Do the visuals look templated? Scene-sequence overlap, AI image share and static shots."""
from __future__ import annotations

import subprocess
from collections.abc import Sequence
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

MAX_OVERLAP, MAX_AI_SHARE, MAX_STATIC_S = 0.60, 0.15, 6.0


def sequence_overlap(current: Sequence[str], previous: Sequence[str]) -> float:
    """Share of this episode's scenes that repeat the previous episode's order."""
    blocks = SequenceMatcher(None, current, previous, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) / max(len(current), 1)


def longest_static_s(video: Path, fps: int = 2, threshold: float = 1.0) -> float:
    """Longest run of near-identical sampled frames (mean pixel change below `threshold` of 255)."""
    w, h = 160, 90
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps={fps},scale={w}:{h},format=gray",
         "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    longest = run = 0
    previous = None
    while len(raw := proc.stdout.read(w * h)) == w * h:
        frame = np.frombuffer(raw, dtype=np.uint8).astype(np.int16)
        run = run + 1 if previous is not None and np.abs(frame - previous).mean() < threshold else 1
        longest = max(longest, run)
        previous = frame
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg could not read {video}")
    return longest / fps


def check(current: Sequence[str], recent: Sequence[Sequence[str]], ai_images: int, images: int,
          static_s: float) -> dict:
    overlap = max((sequence_overlap(current, p) for p in recent[-5:]), default=0.0)
    share = ai_images / images if images else 0.0
    problems = []
    if overlap > MAX_OVERLAP:
        problems.append(f"{overlap:.0%} of the scene sequence repeats a recent episode")
    if share > MAX_AI_SHARE:
        problems.append(f"{share:.0%} of images are AI-generated")
    if static_s > MAX_STATIC_S:
        problems.append(f"a shot is static for {static_s:.1f}s")
    return {"overlap": round(overlap, 3), "ai_share": round(share, 3), "static_s": static_s,
            "problems": problems, "passed": not problems}
