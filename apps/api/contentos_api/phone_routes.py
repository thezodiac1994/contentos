"""Live API routes for the Mobile Command Center, signed media playback, and Telegram webhook."""

from __future__ import annotations

import mimetypes
import os
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from contentos import db
from contentos.ops import (
    ActionKind,
    OpsService,
    PostgresOpsBackend,
    PostgresOpsStore,
    TelegramChannelAdapter,
    TelegramConfig,
    create_telegram_router,
)
from contentos.storage import LocalObjectStore, object_store_from_env


class BreakerActionRequest(BaseModel):
    action: ActionKind
    token: str = Field(min_length=16, max_length=48)


class ChannelAutopilotRequest(BaseModel):
    action: str = Field(pattern="^(pause|resume)$")


def create_phone_api_router(db_url: str | None = None) -> APIRouter:
    """Create the Postgres-backed `/api/v1/*` router for the Mobile Command Center."""
    router = APIRouter(prefix="/api/v1", tags=["phone-control"])

    def _deps() -> tuple[PostgresOpsBackend, PostgresOpsStore]:
        return PostgresOpsBackend(db_url), PostgresOpsStore(db_url)

    def _actor(request: Request) -> str:
        return str(getattr(request.state, "actor", os.environ.get("LABELLER", "owner")))

    @router.get("/home")
    def get_home() -> dict[str, Any]:
        backend, store = _deps()
        return backend.get_home_data(store, object_store=object_store_from_env())

    @router.get("/videos/{video_id}/preview-url")
    def get_video_preview_url(
        video_id: str, ttl_seconds: int = Query(default=300, ge=30, le=900)
    ) -> dict[str, Any]:
        with db.connect(db_url) as conn:
            row = conn.execute(
                "SELECT id::text AS id, master_object_key FROM videos WHERE id = %s",
                (video_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Video not found")
        raw_key = str(row["master_object_key"] or "").strip()
        if not raw_key:
            raise HTTPException(status_code=404, detail="No rendered master video stored yet")
        if raw_key.startswith("/demo/"):
            return {"video_id": row["id"], "url": raw_key, "ttl_seconds": ttl_seconds}
        obj_store = object_store_from_env()
        url = obj_store.signed_get_url(raw_key, ttl_seconds=ttl_seconds)
        return {"video_id": row["id"], "url": url, "ttl_seconds": ttl_seconds}

    @router.get("/media/signed")
    def serve_signed_media(
        key: str = Query(min_length=1, max_length=512),
        exp: int = Query(...),
        sig: str = Query(min_length=32, max_length=128),
    ) -> FileResponse:
        obj_store = object_store_from_env()
        if not isinstance(obj_store, LocalObjectStore):
            raise HTTPException(
                status_code=400, detail="Signed local media endpoint is only active for local storage"
            )
        try:
            target = obj_store.verify_signed_params(key=key, exp=exp, sig=sig)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        ctype, _ = mimetypes.guess_type(target.name)
        return FileResponse(
            target,
            media_type=ctype or "application/octet-stream",
            headers={"Cache-Control": "private, max-age=60"},
        )

    @router.post("/alerts/{alert_id}/actions")
    def apply_alert_action(
        request: Request, alert_id: str, body: BreakerActionRequest
    ) -> dict[str, Any]:
        backend, store = _deps()
        actor = _actor(request)
        outcome, record = store.consume_token(body.token, actor=actor)
        if outcome == "not_found":
            raise HTTPException(status_code=404, detail="Action token not found")
        if outcome == "expired":
            raise HTTPException(status_code=410, detail="Action token expired")
        if outcome == "already_used":
            return {
                "status": "already_handled",
                "message": "Already handled.",
                "data": backend.get_home_data(store, object_store=object_store_from_env()),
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
            "data": backend.get_home_data(store, object_store=object_store_from_env()),
        }

    @router.post("/mutations/{mutation_id}/undo")
    def undo_mutation(request: Request, mutation_id: str) -> dict[str, Any]:
        backend, store = _deps()
        try:
            message = backend.undo_rsi_mutation(mutation_id, actor=_actor(request))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        status = "already_handled" if message.startswith("Already rolled back") else "handled"
        return {
            "status": status,
            "message": message,
            "data": backend.get_home_data(store, object_store=object_store_from_env()),
        }

    @router.post("/factory/toggle")
    def toggle_factory(request: Request) -> dict[str, Any]:
        backend, store = _deps()
        backend.toggle_factory(actor=_actor(request))
        return backend.get_home_data(store, object_store=object_store_from_env())

    @router.post("/channels/{channel_id}/autopilot")
    def set_channel_autopilot(
        request: Request, channel_id: str, body: ChannelAutopilotRequest
    ) -> dict[str, Any]:
        backend, store = _deps()
        try:
            message = backend.set_channel_autopilot(
                channel_id, body.action, actor=_actor(request)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "status": "handled",
            "message": message,
            "data": backend.get_home_data(store, object_store=object_store_from_env()),
        }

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
