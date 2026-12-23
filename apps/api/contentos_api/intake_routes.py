"""FastAPI router for channel, topic, and video intake."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from contentos.intake import IntakeError, IntakeService


class PrepareChannelRequest(BaseModel):
    show_bible: dict[str, Any]
    track: Literal["niche", "trends"] = "niche"


class ConfirmChannelRequest(BaseModel):
    show_bible: dict[str, Any]
    track: Literal["niche", "trends"] = "niche"
    confirmed: bool = False
    confirmation_token: str = Field(default="", max_length=256)


class SourceLink(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    title: str = Field(default="", max_length=240)
    excerpt: str = Field(default="", max_length=4000)


class AddTopicRequest(BaseModel):
    channel_id: str = Field(min_length=1, max_length=64)
    headline: str = Field(min_length=1, max_length=240)
    sources: list[SourceLink] = Field(min_length=1, max_length=20)


class QueueVideoRequest(BaseModel):
    channel_id: str = Field(min_length=1, max_length=64)
    topic_id: str = Field(min_length=1, max_length=64)
    kind: Literal["long_form", "derivative_short", "trending_short"] = "long_form"
    title: str | None = Field(default=None, max_length=240)
    idempotency_key: str | None = Field(default=None, max_length=180)


def create_intake_router(db_url: str | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/intake", tags=["intake"])

    def _service() -> IntakeService:
        return IntakeService(db_url=db_url)

    def _actor(request: Request) -> str:
        return str(getattr(request.state, "actor", "owner"))

    @router.get("/overview")
    def get_overview() -> dict[str, Any]:
        return _service().get_overview()

    @router.post("/channels/prepare")
    def prepare_channel(body: PrepareChannelRequest) -> dict[str, Any]:
        try:
            return _service().prepare_channel_from_bible(body.show_bible, track=body.track)
        except IntakeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/channels")
    def create_channel(request: Request, body: ConfirmChannelRequest) -> dict[str, Any]:
        try:
            created = _service().confirm_create_channel(
                body.show_bible,
                track=body.track,
                confirmed=body.confirmed,
                confirmation_token=body.confirmation_token,
                actor=_actor(request),
            )
            return {"channel": created, "overview": _service().get_overview()}
        except IntakeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/topics")
    def add_topic(request: Request, body: AddTopicRequest) -> dict[str, Any]:
        try:
            created = _service().add_topic(
                channel_id=body.channel_id,
                headline=body.headline,
                sources=[s.model_dump() for s in body.sources],
                actor=_actor(request),
            )
            return {"topic": created, "overview": _service().get_overview()}
        except IntakeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/videos")
    def queue_video(request: Request, body: QueueVideoRequest) -> dict[str, Any]:
        try:
            queued = _service().queue_video(
                channel_id=body.channel_id,
                topic_id=body.topic_id,
                kind=body.kind,
                title=body.title,
                idempotency_key=body.idempotency_key,
                actor=_actor(request),
            )
            return {"video": queued, "overview": _service().get_overview()}
        except IntakeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
