"""One verdict per judged kind, combining the free checks with the judge."""
from __future__ import annotations

from dataclasses import dataclass, field

from contentos.quality import text, thumbnail, voice
from contentos.quality.gold import Example
from contentos.quality.judge import Judge

PASS_MARKS = {"naturalness": 75, "grip": 70, "uniqueness": 70, "packaging": 75}
NATURALNESS_PERCENTILE = 0.90


class CheckUnavailable(Exception):
    """Something the check needs is missing, so it cannot give a verdict."""


@dataclass
class Result:
    passed: bool
    score: float | None
    notes: list[str] = field(default_factory=list)


@dataclass
class Lab:
    """Inputs shared by every example of one run."""

    judge: Judge | None = None
    human_narration: list[str] = field(default_factory=list)
    voice_references: list[dict] = field(default_factory=list)
    prompt_examples: list[dict] = field(default_factory=list)  # never includes held-out labels
    banned_phrases: list[str] = field(default_factory=list)
    transcriber: object = voice.transcribe

    def _judge(self) -> Judge:
        if self.judge is None:
            raise CheckUnavailable("no judge model is configured")
        return self.judge

    def check(self, example: Example) -> Result:
        return getattr(self, f"_{example.kind}")(example)

    def _payload(self, draft: str, **extra) -> dict:
        return {"draft": draft, "labelled_examples": self.prompt_examples, **extra}

    def _naturalness(self, example: Example) -> Result:
        if len(self.human_narration) < 3:
            raise CheckUnavailable("needs at least 3 human narration references")
        draft = example.path.read_text()
        found = text.tells(draft, self.banned_phrases)
        limit = text.percentile([text.tells(h, self.banned_phrases)["score"] for h in self.human_narration],
                                NATURALNESS_PERCENTILE)
        verdict = self._judge().naturalness(self._payload(draft, human_narration=self.human_narration[:3]))
        notes = list(verdict.faults)
        if found["score"] > limit:
            notes.append(f"tells {found['score']} exceed the human 90th percentile {limit:.3f}: "
                         f"{found['stock_phrases'] + found['vague_claims']}")
        return Result(found["score"] <= limit and verdict.score >= PASS_MARKS["naturalness"], verdict.score, notes)

    def _grip(self, example: Example) -> Result:
        report = self._judge().grip(self._payload(example.path.read_text()))
        early = [e for e in report.exits if e.at_s < 60]
        return Result(report.score >= PASS_MARKS["grip"] and not early, report.score,
                      [f"leaves at {e.at_s:g}s: {e.why}" for e in early])

    def _uniqueness(self, example: Example) -> Result:
        report = self._judge().uniqueness(self._payload(example.path.read_text()))
        notes = [] if len(report.additions) >= 2 else ["fewer than 2 things the closest pieces lack"]
        return Result(report.score >= PASS_MARKS["uniqueness"] and not notes, report.score, notes)

    def _packaging(self, example: Example) -> Result:
        title = example.meta.get("title")
        words = example.meta.get("thumbnail_text")
        if not title or not words:
            raise CheckUnavailable(f"{example.path.name} needs title and thumbnail_text in its .json file")
        measured = thumbnail.measure(example.path, words)
        report = self._judge().packaging(self._payload(f"{title}\n{words}"))
        # Spec 5.3 weights. Legibility is measured; contrast scores full marks at the 4.5:1 floor.
        score = (0.30 * report.curiosity + 0.25 * measured["legibility"]
                 + 0.15 * min(100, 100 * measured["contrast"] / thumbnail.MIN_CONTRAST)
                 + 0.15 * report.distinctness + 0.15 * report.honesty)
        notes = []
        if report.curiosity < 70:
            notes.append("curiosity below 70")
        if measured["legibility"] < thumbnail.MIN_LEGIBILITY:
            notes.append(f"legibility {measured['legibility']} below 80")
        if measured["contrast"] < thumbnail.MIN_CONTRAST:
            notes.append(f"contrast {measured['contrast']}:1 below 4.5:1")
        return Result(score >= PASS_MARKS["packaging"] and not notes, round(score, 1), notes)

    def _voice(self, example: Example) -> Result:
        ranges = voice.human_range(self.voice_references)
        if ranges is None:
            raise CheckUnavailable(f"needs at least {voice.MIN_REFERENCES} human narration clips")
        script = example.meta.get("transcript")
        if not script:
            raise CheckUnavailable(f"{example.path.name} needs a transcript in its .json file")
        out = voice.check(example.path, script, ranges, self.transcriber)
        return Result(out["passed"], None, out["problems"])
