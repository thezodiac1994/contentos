"""Anthropic Messages API adapter.

https://platform.claude.com/docs/en/api/messages (request and response shapes, checked 2026-12-22)
"""
from __future__ import annotations

import httpx

from contentos.router.http import post
from contentos.router.providers import Completion, ModelRequest

URL = "https://api.anthropic.com/v1/messages"
VERSION = "2026-10-21"


class AnthropicProvider:
    name = "anthropic"
    is_fake = False

    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self._key = api_key
        self._client = client or httpx.Client()

    def complete(self, request: ModelRequest) -> Completion:
        system = [{"type": "text", "text": request.system}]
        if request.prefix:
            system.insert(0, {"type": "text", "text": request.prefix,
                              "cache_control": {"type": "ephemeral", "ttl": "1h"}})
        body = {"model": request.model, "max_tokens": request.max_output_tokens, "system": system,
                "messages": [{"role": "user", "content": request.prompt}],
                "output_config": {"effort": request.effort}}
        if request.max_searches:
            body["tools"] = [{"type": "web_search_20250305", "name": "web_search", "max_uses": request.max_searches}]
        data = post(self._client, URL, {"x-api-key": self._key, "anthropic-version": VERSION}, body)

        # With web search, earlier text blocks are commentary; the answer follows the last result.
        blocks = data.get("content", [])
        last_result = max((i for i, b in enumerate(blocks) if b["type"] == "web_search_tool_result"), default=-1)
        text = "".join(b.get("text", "") for b in blocks[last_result + 1:] if b["type"] == "text")
        usage = data["usage"]
        return Completion(
            text,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            cached_tokens=usage.get("cache_read_input_tokens") or 0,
            cache_write_tokens=usage.get("cache_creation_input_tokens") or 0,
            searches=(usage.get("server_tool_use") or {}).get("web_search_requests", 0),
            refused=data.get("stop_reason") == "refusal",
        )
