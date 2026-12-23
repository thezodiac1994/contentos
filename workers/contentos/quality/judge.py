"""Judged checks. Every model judge goes through the ModelRouter, so it is capped and checkpointed."""
from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, Field

from contentos.router.router import ModelRouter


class Score(BaseModel):
    score: float = Field(ge=0, le=100)
    faults: list[str] = []


class Exit(BaseModel):
    at_s: float
    why: str


class GripReport(BaseModel):
    score: float = Field(ge=0, le=100)
    exits: list[Exit] = []


class UniquenessReport(BaseModel):
    score: float = Field(ge=0, le=100)
    closest: list[str] = Field(default=[], max_length=10)
    additions: list[str] = []


class PackagingReport(BaseModel):
    curiosity: float = Field(ge=0, le=100)
    distinctness: float = Field(ge=0, le=100)
    honesty: float = Field(ge=0, le=100)


class Judge(Protocol):
    """A model's opinion of one example. `payload` is data only."""

    model_id: str
    is_fake: bool

    def naturalness(self, payload: dict) -> Score: ...
    def grip(self, payload: dict) -> GripReport: ...
    def uniqueness(self, payload: dict) -> UniquenessReport: ...
    def packaging(self, payload: dict) -> PackagingReport: ...


class RouterJudge:
    def __init__(self, router: ModelRouter, video_id=None):
        self.router, self.video_id = router, video_id
        models = router.models_for("judge_naturalness")
        if not models:
            raise ValueError("the router has no provider for the judges")
        self.model_id = models[0]
        self.is_fake = router.provider_for(models[0]).is_fake

    def _run(self, task, payload, output):
        return self.router.run(task, payload, output=output, video_id=self.video_id)

    def naturalness(self, payload: dict) -> Score:
        return self._run("judge_naturalness", payload, Score)

    def grip(self, payload: dict) -> GripReport:
        return self._run("judge_grip", payload, GripReport)

    def uniqueness(self, payload: dict) -> UniquenessReport:
        return self._run("judge_uniqueness", payload, UniquenessReport)

    def packaging(self, payload: dict) -> PackagingReport:
        return self._run("judge_packaging", payload, PackagingReport)
