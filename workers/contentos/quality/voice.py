"""Does the voice sound robotic? Pitch range, pause variety, pace changes and transcription word error."""
from __future__ import annotations

import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np

from contentos.db import ROOT

SR = 16_000
MAX_WER = 0.03
MIN_REFERENCES = 3
FEATURES = ("pitch_range_st", "pause_variety_s", "pace_variation")


def decode(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768


def _frames(x: np.ndarray, size: int, hop: int) -> np.ndarray:
    if len(x) < size:
        x = np.pad(x, (0, size - len(x)))
    return np.lib.stride_tricks.sliding_window_view(x, size)[::hop]


def features(x: np.ndarray) -> dict:
    hop = SR // 100
    frames = _frames(x, SR // 25, hop)
    rms = np.sqrt((frames**2).mean(axis=1))
    speech = rms > max(0.1 * np.percentile(rms, 95), 1e-4)

    # Autocorrelation pitch for voiced frames, 60-400 Hz.
    lo, hi = SR // 400, SR // 60
    pitches = []
    for frame in frames[speech][::3]:
        frame = frame - frame.mean()
        spec = np.fft.rfft(frame, 2048)
        ac = np.fft.irfft(spec * np.conj(spec))[:hi + 1]
        if ac[0] <= 0:
            continue
        lag = lo + int(np.argmax(ac[lo:hi + 1]))
        if ac[lag] / ac[0] > 0.35:
            pitches.append(SR / lag)
    pitch_range = 0.0
    if len(pitches) > 5:
        low, high = np.percentile(pitches, [10, 90])
        pitch_range = float(12 * np.log2(high / low))

    pauses, run, started = [], 0, False
    for is_speech in speech:
        if not is_speech:
            run += 1
            continue
        if started and run >= 15:  # 150 ms or longer between words
            pauses.append(run / 100)
        run, started = 0, True

    # Pace: how much the syllable-like energy-peak rate moves between 3-second windows.
    envelope = np.convolve(rms, np.ones(7) / 7, mode="same")
    peaks = np.zeros(len(envelope), dtype=bool)
    peaks[1:-1] = (envelope[1:-1] > envelope[:-2]) & (envelope[1:-1] >= envelope[2:]) & speech[1:-1]
    rates = []
    for i in range(0, max(len(peaks) - 299, 1), 150):
        window = speech[i:i + 300]
        if window.sum() >= 100:
            rates.append(peaks[i:i + 300].sum() / (window.sum() / 100))
    pace = float(np.std(rates) / np.mean(rates)) if len(rates) > 1 and np.mean(rates) else 0.0

    return {"pitch_range_st": round(pitch_range, 3),
            "pause_variety_s": round(float(np.std(pauses)), 3) if pauses else 0.0,
            "pace_variation": round(pace, 3)}


def human_range(references: list[dict]) -> dict | None:
    if len(references) < MIN_REFERENCES:
        return None
    return {k: (min(r[k] for r in references), max(r[k] for r in references)) for k in FEATURES}


def word_error_rate(expected: str, heard: str) -> float:
    a, b = (re.findall(r"[a-z0-9']+", s.lower()) for s in (expected, heard))
    previous = list(range(len(b) + 1))
    for i, wa in enumerate(a, 1):
        current = [i]
        for j, wb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (wa != wb)))
        previous = current
    return previous[-1] / max(len(a), 1)


@lru_cache(maxsize=1)
def _whisper():
    from faster_whisper import WhisperModel

    return WhisperModel(os.environ.get("CONTENTOS_WHISPER_MODEL", "base.en"), device="cpu", compute_type="int8",
                        cpu_threads=2, download_root=os.environ.get("CONTENTOS_MODEL_DIR", str(ROOT / ".models")))


def transcribe(path: Path) -> str:
    # Passing samples keeps decoding in ffmpeg; faster-whisper's own decoder breaks on newer PyAV.
    segments, _ = _whisper().transcribe(decode(path), language="en", beam_size=5)
    return " ".join(s.text for s in segments)


def check(path: Path, script: str, ranges: dict, transcriber=transcribe) -> dict:
    measured = features(decode(path))
    wer = word_error_rate(script, transcriber(path))
    problems = [f"{k} {measured[k]} is outside the human range {lo}-{hi}"
                for k, (lo, hi) in ranges.items() if not lo <= measured[k] <= hi]
    if wer > MAX_WER:
        problems.append(f"word error {wer:.1%} is above {MAX_WER:.0%}")
    return {**measured, "wer": round(wer, 4), "problems": problems, "passed": not problems}
