"""Word timings and transcripts from WhisperX on the CPU. Needs the `align` extra.

The script's own words are force-aligned to the audio (wav2vec2), so captions never show a recogniser's
spelling. The separate Whisper transcript is only used to catch misread words. With base.en the two
models peak at about 2 GB of memory and are loaded once per process.
"""
from __future__ import annotations

import os
import re
from functools import cached_property
from pathlib import Path

from .models import WordTiming

DEFAULT_MODEL = "base.en"


class WhisperXAligner:
    def __init__(self, model: str | None = None, threads: int = 4):
        self.model = model or os.environ.get("CONTENTOS_WHISPER_MODEL", DEFAULT_MODEL)
        self.threads = threads
        self.name = f"whisperx:{self.model}"

    @cached_property
    def _asr(self):
        import whisperx

        return whisperx.load_model(self.model, "cpu", compute_type="int8", language="en", threads=self.threads,
                                   vad_method="silero")

    @cached_property
    def _phonemes(self):
        import whisperx

        return whisperx.load_align_model(language_code="en", device="cpu")

    def transcribe(self, audio: Path) -> str:
        import whisperx

        result = self._asr.transcribe(whisperx.load_audio(str(audio)), batch_size=4)
        return " ".join(s["text"].strip() for s in result["segments"])

    def align(self, audio: Path, text: str) -> list[WordTiming]:
        import whisperx

        samples = whisperx.load_audio(str(audio))
        seconds = len(samples) / 16000
        model, metadata = self._phonemes
        result = whisperx.align([{"start": 0.0, "end": seconds, "text": text}], model, metadata, samples, "cpu")
        return timings(text, result["word_segments"], seconds)


def _plain(word: str) -> str:
    return re.sub(r"\W", "", word).lower()


def timings(text: str, found: list[dict], seconds: float) -> list[WordTiming]:
    """One timing per script word. Words the model could not place (digits, symbols) share the gap
    between their neighbours.
    """
    words = text.split()
    spans: list[tuple[float, float] | None] = []
    queue = [f for f in found if f.get("start") is not None and f.get("end") is not None]
    at = 0
    for word in words:
        match = next((i for i in range(at, min(at + 3, len(queue))) if _plain(queue[i]["word"]) == _plain(word)), None)
        if match is None:
            spans.append(None)
        else:
            spans.append((float(queue[match]["start"]), float(queue[match]["end"])))
            at = match + 1
    out: list[WordTiming] = []
    i, previous_end = 0, 0.0
    while i < len(words):
        if spans[i] is not None:
            start, end = spans[i]
            start = max(start, previous_end)
            end = min(max(end, start), seconds)
            out.append(WordTiming(words[i], round(start, 3), round(end, 3)))
            previous_end, i = end, i + 1
            continue
        j = next((k for k in range(i, len(words)) if spans[k] is not None), len(words))
        until = spans[j][0] if j < len(words) else seconds
        step = max(0.0, until - previous_end) / (j - i)
        for word in words[i:j]:
            out.append(WordTiming(word, round(previous_end, 3), round(previous_end + step, 3)))
            previous_end += step
        i = j
    return out
