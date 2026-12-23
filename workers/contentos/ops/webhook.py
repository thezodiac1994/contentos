"""FastAPI router for Telegram webhooks, mountable by apps/api/contentos_api."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Header, HTTPException, status

from contentos.ops.models import TelegramConfig, UnknownAction
from contentos.ops.service import OpsService


def create_telegram_router(
    service: OpsService,
    config: TelegramConfig,
    *,
    prefix: str = "/webhooks/telegram",
) -> APIRouter:
    """Create a FastAPI APIRouter for Telegram Bot API webhook delivery.

    Security checks:
    1. Constant-time verification of X-Telegram-Bot-Api-Secret-Token.
    2. Strict allowlist on chat_id (and optional user_id).
    """
    router = APIRouter(prefix=prefix, tags=["ops-telegram"])

    @router.post("", status_code=status.HTTP_200_OK)
    def telegram_webhook(
        payload: dict[str, Any],
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> dict[str, str]:
        if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
            x_telegram_bot_api_secret_token, config.webhook_secret
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Telegram webhook secret",
            )

        parsed = service.channel.parse_action(payload)
        if isinstance(parsed, UnknownAction):
            if parsed.chat_id and parsed.chat_id not in config.allowed_chat_ids:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Chat ID is not allowed",
                )
            return {"status": "ignored"}

        if parsed.chat_id not in config.allowed_chat_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Chat ID is not allowed",
            )

        if (
            config.allowed_user_ids is not None
            and parsed.user_id not in config.allowed_user_ids
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User ID is not allowed",
            )

        return service.handle_action(parsed)

    return router
