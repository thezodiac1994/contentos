"""Live API routes for the Mobile Command Center and Telegram webhook mounting."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel, Field

from contentos.ops import (
    ActionKind,
    OpsService,
    PostgresOpsBackend,
    PostgresOpsStore,
    TelegramChannelAdapter,
    TelegramConfig,
    create_telegram_router,
)


class BreakerActionRequest(BaseModel):
    action: ActionKind
    token: str = Field(min_length=16, max_length=48)


def create_phone_api_router(db_url: str | None = None) -> APIRouter:
    """Create the Postgres-backed `/api/v1/*` router for the Mobile Command Center."""
    router = APIRouter(prefix="/api/v1", tags=["phone-control"])

    def _deps() -> tuple[PostgresOpsBackend, PostgresOpsStore]:
        return PostgresOpsBackend(db_url), PostgresOpsStore(db_url)

    def _actor() -> str:
        return os.environ.get("LABELLER", "owner")

    @router.get("/home")
    def get_home() -> dict[str, Any]:
        backend, store = _deps()
        return backend.get_home_data(store)

    @router.post("/alerts/{alert_id}/actions")
    def apply_alert_action(alert_id: str, body: BreakerActionRequest) -> dict[str, Any]:
        backend, store = _deps()
        actor = _actor()
        outcome, record = store.consume_token(body.token, actor=actor)
        if outcome == "not_found":
            raise HTTPException(status_code=404, detail="Action token not found")
        if outcome == "expired":
            raise HTTPException(status_code=410, detail="Action token expired")
        if outcome == "already_used":
            return {
                "status": "already_handled",
                "message": "Already handled.",
                "data": backend.get_home_data(store),
            }
        assert record is not None
        if record.alert_id != alert_id or record.action != body.action:
            raise HTTPException(status_code=400, detail="Token does not match alert or action")
        try:
            message = backend.apply_alert_action(alert_id, body.action, actor=actor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        store.mark_alert_tokens_used(alert_id, actor=actor)
        return {
            "status": "handled",
            "message": message,
            "data": backend.get_home_data(store),
        }

    @router.post("/mutations/{mutation_id}/undo")
    def undo_mutation(mutation_id: str) -> dict[str, Any]:
        backend, store = _deps()
        try:
            message = backend.undo_rsi_mutation(mutation_id, actor=_actor())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        status = "already_handled" if message.startswith("Already rolled back") else "handled"
        return {
            "status": status,
            "message": message,
            "data": backend.get_home_data(store),
        }

    @router.post("/factory/toggle")
    def toggle_factory() -> dict[str, Any]:
        backend, store = _deps()
        backend.toggle_factory(actor=_actor())
        return backend.get_home_data(store)

    return router


def mount_telegram_from_env(app: FastAPI, *, db_url: str | None = None) -> OpsService | None:
    """Mount the Telegram webhook router if TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET are set."""
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    webhook_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not bot_token or not webhook_secret:
        return None
    raw_chats = os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")
    allowed_chats = frozenset(c.strip() for c in raw_chats.split(",") if c.strip())
    raw_users = os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "")
    allowed_users = (
        frozenset(u.strip() for u in raw_users.split(",") if u.strip())
        if raw_users.strip()
        else None
    )
    config = TelegramConfig(
        bot_token=bot_token,
        webhook_secret=webhook_secret,
        allowed_chat_ids=allowed_chats,
        allowed_user_ids=allowed_users,
        api_base_url=os.environ.get("TELEGRAM_API_BASE_URL", "https://api.telegram.org"),
    )
    adapter = TelegramChannelAdapter(config)
    backend = PostgresOpsBackend(db_url)
    store = PostgresOpsStore(db_url)
    service = OpsService(channel=adapter, backend=backend, store=store)
    app.include_router(create_telegram_router(service, config))
    return service
