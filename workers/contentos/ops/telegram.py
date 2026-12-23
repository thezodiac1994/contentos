"""Telegram Bot API adapter implementing OpsChannel."""

from __future__ import annotations

from typing import Any

import httpx

from contentos.ops.models import (
    ButtonTapAction,
    ChannelMessage,
    ParsedAction,
    SentMessage,
    SlashCommandAction,
    TelegramConfig,
    UnknownAction,
)


class TelegramApiError(RuntimeError):
    """Raised when the Telegram Bot API returns a non-ok response."""


class TelegramChannelAdapter:
    """Telegram implementation of OpsChannel.

    Uses a configurable api_base_url so tests can point directly at a fake
    local Telegram HTTP server without real bot tokens or network egress.
    """

    def __init__(
        self,
        config: TelegramConfig,
        *,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._config = config
        self._base = f"{config.api_base_url.rstrip('/')}/bot{config.bot_token}"
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._client.post(f"{self._base}/{method}", json=payload)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok"):
            raise TelegramApiError(f"Telegram {method} failed: {data}")
        return data

    @staticmethod
    def _build_reply_markup(message: ChannelMessage) -> dict[str, Any] | None:
        if not message.buttons:
            return None
        keyboard: list[list[dict[str, str]]] = []
        for row in message.buttons:
            row_items: list[dict[str, str]] = []
            for btn in row:
                if len(btn.callback_data.encode("utf-8")) > 64:
                    raise ValueError(
                        f"Telegram callback_data exceeds 64 bytes: {btn.callback_data!r}"
                    )
                row_items.append({"text": btn.label, "callback_data": btn.callback_data})
            if row_items:
                keyboard.append(row_items)
        return {"inline_keyboard": keyboard} if keyboard else None

    def send(self, chat_id: str, message: ChannelMessage) -> SentMessage:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": message.text,
        }
        markup = self._build_reply_markup(message)
        if markup is not None:
            payload["reply_markup"] = markup
        data = self._call("sendMessage", payload)
        result = data.get("result", {})
        return SentMessage(
            channel_type="telegram",
            chat_id=str(chat_id),
            message_id=str(result.get("message_id", "")),
        )

    def edit(self, chat_id: str, message_id: str, message: ChannelMessage) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": int(message_id) if message_id.isdigit() else message_id,
            "text": message.text,
        }
        markup = self._build_reply_markup(message)
        if markup is not None:
            payload["reply_markup"] = markup
        else:
            payload["reply_markup"] = {"inline_keyboard": []}
        self._call("editMessageText", payload)

    def answer_callback(self, callback_query_id: str, text: str) -> None:
        self._call(
            "answerCallbackQuery",
            {
                "callback_query_id": callback_query_id,
                "text": text[:200],
            },
        )

    def parse_action(self, payload: dict[str, Any]) -> ParsedAction:
        callback = payload.get("callback_query")
        if isinstance(callback, dict):
            msg = callback.get("message") or {}
            chat = msg.get("chat") or {}
            sender = callback.get("from") or {}
            chat_id = str(chat.get("id", ""))
            user_id = str(sender.get("id", ""))
            if chat_id and user_id and callback.get("id") and callback.get("data"):
                return ButtonTapAction(
                    chat_id=chat_id,
                    user_id=user_id,
                    username=sender.get("username"),
                    callback_query_id=str(callback["id"]),
                    callback_data=str(callback["data"]),
                    message_id=str(msg["message_id"]) if msg.get("message_id") is not None else None,
                )

        message = payload.get("message")
        if isinstance(message, dict):
            text = (message.get("text") or "").strip()
            chat = message.get("chat") or {}
            sender = message.get("from") or {}
            chat_id = str(chat.get("id", ""))
            user_id = str(sender.get("id", ""))
            if text.startswith("/") and chat_id and user_id:
                parts = text.split(None, 1)
                raw_cmd = parts[0].split("@", 1)[0].lower()
                args = parts[1].strip() if len(parts) > 1 else ""
                return SlashCommandAction(
                    chat_id=chat_id,
                    user_id=user_id,
                    username=sender.get("username"),
                    command=raw_cmd,
                    args=args,
                    message_id=(
                        str(message["message_id"])
                        if message.get("message_id") is not None
                        else None
                    ),
                )
            return UnknownAction(chat_id=chat_id or None, user_id=user_id or None)

        return UnknownAction()
