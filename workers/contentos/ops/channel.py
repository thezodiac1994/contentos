"""Channel-agnostic alert and command interface (ARCHITECTURE.md section 11.1)."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from contentos.ops.models import ChannelMessage, ParsedAction, SentMessage


@runtime_checkable
class OpsChannel(Protocol):
    """Unified interface for Telegram, Web Push, WhatsApp, or Slack adapters."""

    def send(self, chat_id: str, message: ChannelMessage) -> SentMessage:
        """Send a new message with optional inline action buttons."""
        ...

    def edit(self, chat_id: str, message_id: str, message: ChannelMessage) -> None:
        """Edit an existing message in place (e.g. after an action is handled)."""
        ...

    def parse_action(self, payload: dict[str, Any]) -> ParsedAction:
        """Parse an incoming webhook payload into a typed command or button tap."""
        ...

    def answer_callback(self, callback_query_id: str, text: str) -> None:
        """Acknowledge an interactive button tap (no-op for channels without callbacks)."""
        ...
