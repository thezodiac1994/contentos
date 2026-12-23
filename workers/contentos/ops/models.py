"""Pydantic models for ContentOS mobile ops, aligned with @contentos/contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

BreakerCode = Literal[
    "provenance",
    "brand_safety_or_claim",
    "spend_cap",
    "quality_floor",
    "structural_approval",
]

ActionKind = Literal["approve", "retry", "kill", "pause_channel", "undo"]

AlertStatus = Literal["open", "actioned", "expired"]

VideoKind = Literal["long_form", "derivative_short", "trending_short"]

VideoState = Literal[
    "queued",
    "packaging",
    "packaging_critique",
    "scripting",
    "script_critique",
    "voicing",
    "mastering",
    "provenance_check",
    "rendering",
    "preflight",
    "uploading",
    "processing",
    "soaking",
    "ready",
    "published",
    "measured",
    "killed",
]

VideoStage = Literal[
    "Packaging",
    "Scripted",
    "Self-Critiqued",
    "Audio/Mastered",
    "Provenance Verified",
    "Rendered",
    "Pre-Flight",
    "Unlisted Soak",
    "Auto-Published",
    "Killed",
]

PrivacyState = Literal["not_uploaded", "unlisted", "public", "private"]


class AlertActionContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ActionKind
    token: str = Field(min_length=16, max_length=48)


class AlertContract(BaseModel):
    """Mirrors packages/contracts/schemas/alert.schema.json."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    dedupe_key: str = Field(min_length=1)
    breaker: BreakerCode | None
    channel_id: UUID | None
    channel_name: str | None
    video_id: UUID | None
    title: str = Field(min_length=1)
    body: str
    status: AlertStatus
    actions: list[AlertActionContract]
    created_at: datetime
    delivered_at: datetime | None


class VideoStatusContract(BaseModel):
    """Mirrors packages/contracts/schemas/video_status.schema.json."""

    model_config = ConfigDict(extra="forbid")

    video_id: UUID
    channel_id: UUID
    channel_name: str = Field(min_length=1)
    kind: VideoKind
    title: str | None
    state: VideoState
    stage: VideoStage
    hold: BreakerCode | None
    hold_reason: str | None
    privacy: PrivacyState
    publish_slot_at: datetime | None
    updated_at: datetime
    cost_usd: float = Field(ge=0)


class ActionButton(BaseModel):
    """Single inline button rendered by a channel adapter."""

    label: str
    callback_data: str = Field(min_length=1, max_length=64)


class ChannelMessage(BaseModel):
    """Channel-agnostic outgoing message payload."""

    text: str
    buttons: list[list[ActionButton]] = Field(default_factory=list)


class SentMessage(BaseModel):
    """Identifier returned when a channel adapter sends a message."""

    channel_type: str
    chat_id: str
    message_id: str


class SlashCommandAction(BaseModel):
    kind: Literal["command"] = "command"
    chat_id: str
    user_id: str
    username: str | None = None
    command: str
    args: str = ""
    message_id: str | None = None


class ButtonTapAction(BaseModel):
    kind: Literal["button"] = "button"
    chat_id: str
    user_id: str
    username: str | None = None
    callback_query_id: str
    callback_data: str
    message_id: str | None = None


class UnknownAction(BaseModel):
    kind: Literal["unknown"] = "unknown"
    chat_id: str | None = None
    user_id: str | None = None


ParsedAction = SlashCommandAction | ButtonTapAction | UnknownAction


class TelegramConfig(BaseModel):
    """Runtime config for the Telegram adapter and webhook router."""

    bot_token: str = Field(min_length=1)
    webhook_secret: str = Field(min_length=8)
    allowed_chat_ids: frozenset[str] = Field(default_factory=frozenset)
    allowed_user_ids: frozenset[str] | None = None
    api_base_url: str = "https://api.telegram.org"
    token_ttl_hours: int = 72


def allowed_actions_for_breaker(
    breaker: BreakerCode | None,
    *,
    is_strike_freeze: bool = False,
) -> list[ActionKind]:
    """Return allowed buttons per ARCHITECTURE.md section 5.4.

    Provenance has no Approve button because a missing licence cannot be waved through.
    A strike freeze also has no Approve button.
    """
    if breaker is None:
        return []
    if breaker == "provenance":
        return ["retry", "kill"]
    if breaker == "brand_safety_or_claim":
        if is_strike_freeze:
            return ["retry", "kill", "pause_channel"]
        return ["approve", "retry", "kill", "pause_channel"]
    if breaker == "spend_cap":
        return ["approve", "kill"]
    if breaker == "quality_floor":
        return ["approve", "retry", "kill"]
    if breaker == "structural_approval":
        return ["approve", "kill"]
    return []


ACTION_LABELS: dict[ActionKind, str] = {
    "approve": "Approve",
    "retry": "Retry",
    "kill": "Kill",
    "pause_channel": "Pause channel",
    "undo": "Undo",
}
