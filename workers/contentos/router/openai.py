"""OpenAI Responses API adapter, the tier 1 failover.

https://developers.openai.com/api/docs/guides/tools-web-search and /guides/prompt-caching (checked 2026-12-22)
"""
from __future__ import annotations

import httpx

from contentos.router.http import post
from contentos.router.providers import Completion, ModelRequest

URL = "https://api.openai.com/v1/responses"


class OpenAIProvider:
    name = "openai"
    is_fake = False

    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self._key = api_key
        self._client = client or httpx.Client()

    def complete(self, request: ModelRequest) -> Completion:
        body = {"model": request.model, "max_output_tokens": request.max_output_tokens, "store": False,
                "instructions": f"{request.prefix}\n\n{request.system}".strip(), "input": request.prompt,
                "reasoning": {"effort": request.effort}}
        if request.max_searches:
            body["tools"] = [{"type": "web_search"}]
            body["max_tool_calls"] = request.max_searches
        data = post(self._client, URL, {"Authorization": f"Bearer {self._key}"}, body)

        output = data.get("output", [])
        parts = [c for item in output if item["type"] == "message" for c in item.get("content", [])]
        usage = data["usage"]
        details = usage.get("input_tokens_details") or {}
        cached = details.get("cached_tokens") or 0
        written = details.get("cache_write_tokens") or 0
        return Completion(
            "".join(c.get("text", "") for c in parts if c["type"] == "output_text"),
            input_tokens=max(usage["input_tokens"] - cached - written, 0),
            output_tokens=usage["output_tokens"],
            cached_tokens=cached,
            cache_write_tokens=written,
            searches=sum(item["type"] == "web_search_call" for item in output),
            refused=any(c["type"] == "refusal" for c in parts),
        )
