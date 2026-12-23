"""TTS and word-timestamp interfaces, with offline fakes. No network and no paid calls."""

from __future__ import annotations

import hashlib
import math
import re
import subprocess
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import ffmpeg
from .models import WordTiming


@dataclass(frozen=True)
class Speech:
    path: Path
    duration_s: float
    source: dict = field(default_factory=dict)  # asset ledger columns: who made it and under what licence


class TTSAdapter(Protocol):
    name: str

    def synthesize(self, text: str, voice_id: str, out_path: Path, *, target_wpm: int,
                   take: int = 0) -> Speech:
        """Write a mono 48 kHz WAV of `text` and return its measured duration.

        `take` above zero asks for a fresh reading because the last one was wrong.
        """
        ...


class WordTimestamper(Protocol):
    def align(self, audio: Path, text: str) -> list[WordTiming]:
        """Word timings for `text` as spoken in `audio` (WhisperX in production)."""
        ...


def has_flite() -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return " flite " in out


class FakeLocalTTS:
    """Robotic placeholder speech: FFmpeg's bundled libflite, or voiced tones when it is absent.

    `voice_id` selects a flite voice as "fake:<name>"; anything else maps to "slt".
    """

    name = "fake-local"
    FLITE_VOICES = ("slt", "rms", "awb", "kal16")

    def __init__(self, engine: str | None = None) -> None:
        self.engine = engine or ("flite" if has_flite() else "tone")

    def synthesize(self, text: str, voice_id: str, out_path: Path, *, target_wpm: int, take: int = 0) -> Speech:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if self.engine == "flite":
            self._flite(text, voice_id, out_path, target_wpm)
        else:
            self._tone(text, out_path, target_wpm)
        return Speech(out_path, ffmpeg.wav_duration_s(out_path), {
            "source_type": "code_rendered", "generator_ref": "workers/contentos/media/tts.py:fake-local",
            "attribution_text": "Placeholder voice", "ai_provider": self.name, "ai_model": self.engine})

    def _flite(self, text: str, voice_id: str, out_path: Path, target_wpm: int) -> None:
        voice = voice_id.removeprefix("fake:")
        voice = voice if voice in self.FLITE_VOICES else "slt"
        text_file = out_path.with_suffix(".txt")
        text_file.write_text(text, encoding="utf-8")
        raw = out_path.with_suffix(".raw.wav")
        ffmpeg.run("-f", "lavfi", "-i", f"flite=textfile='{text_file}':voice={voice}", raw)
        trim_and_fit(raw, text, out_path, target_wpm, 0.6, 1.25)  # flite can run past 210 wpm
        for temp in (text_file, raw):
            temp.unlink()

    def _tone(self, text: str, out_path: Path, target_wpm: int) -> None:
        samples = array("h")
        for word, seconds in _word_spans(text, len(text.split()) / target_wpm * 60):
            digest = hashlib.sha256(word.encode()).digest()
            pitch = 140 + digest[0] % 90
            voiced = int(seconds * 0.82 * ffmpeg.RATE)
            for i in range(voiced):
                t = i / ffmpeg.RATE
                envelope = min(1.0, t / 0.02, (voiced - i) / ffmpeg.RATE / 0.03)
                tone = sum(math.sin(2 * math.pi * pitch * h * t) / h for h in (1, 2, 3, 5))
                samples.append(int(6000 * envelope * tone))
            samples.extend([0] * (int(seconds * ffmpeg.RATE) - voiced))
        ffmpeg.write_wav(out_path, samples)


def trim_and_fit(raw: Path, text: str, out_path: Path, target_wpm: int, slowest: float, fastest: float) -> None:
    """Cut the silent edges, move the pace toward the show's within [slowest, fastest], write mono 48 kHz."""
    trimmed = out_path.with_suffix(".trim.wav")
    edge = "silenceremove=start_periods=1:start_threshold=-50dB"
    ffmpeg.run("-i", raw, "-af", f"{edge},areverse,{edge},areverse", trimmed)
    natural_wpm = len(text.split()) / ffmpeg.wav_duration_s(trimmed) * 60
    tempo = min(fastest, max(slowest, target_wpm / natural_wpm))
    ffmpeg.run("-i", trimmed, "-af", f"atempo={tempo:.3f}", "-ar", str(ffmpeg.RATE), "-ac", "1", out_path)
    trimmed.unlink()


def _word_spans(text: str, total_s: float) -> list[tuple[str, float]]:
    words = text.split()
    weights = [len(re.sub(r"\W", "", w)) + 2 + (3 if w[-1] in ".?!" else 0) for w in words]
    return [(w, total_s * weight / sum(weights)) for w, weight in zip(words, weights)]


class ProportionalTimestamper:
    """Fake aligner: splits the voiced part of the file in proportion to word length."""

    def align(self, audio: Path, text: str) -> list[WordTiming]:
        start, spans = 0.0, []
        for word, seconds in _word_spans(text, ffmpeg.wav_duration_s(audio)):
            spans.append(WordTiming(word, round(start, 3), round(start + seconds, 3)))
            start += seconds
        return spans
