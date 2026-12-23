"""Paste intake for Gemini packets. Sign-in and the Origin check are applied by the app's guard."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from contentos.pipeline.gemini import MAX_PACKET_CHARS, GeminiIntake, PacketError


class PastePacketRequest(BaseModel):
    video_id: UUID
    step: Literal["packaging_ideas", "scene_script"]
    packet: str = Field(min_length=1, max_length=MAX_PACKET_CHARS)


def create_gemini_router(db_url: str | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/gemini", tags=["gemini"])

    @router.get("/requests")
    def list_requests() -> dict[str, Any]:
        return {"requests": GeminiIntake(db_url).requests()}

    @router.post("/packets")
    def paste_packet(request: Request, body: PastePacketRequest) -> dict[str, Any]:
        actor = str(getattr(request.state, "actor", "owner"))
        try:
            return GeminiIntake(db_url).submit(body.video_id, body.step, body.packet, actor=actor)
        except PacketError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

    return router
