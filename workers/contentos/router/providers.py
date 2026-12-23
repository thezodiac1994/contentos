"""Provider interface. Only fakes ship in this slice; no module here holds an API key."""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ModelRequest:
    task: str
    model: str
    system: str
    prefix: str
    prompt: str
    max_output_tokens: int
    max_searches: int = 0


@dataclass(frozen=True)
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    searches: int = 0


class ProviderUnavailable(Exception):
    """The call was refused before any work was billed, so the reservation can be released."""


class Provider(Protocol):
    name: str
    is_fake: bool

    def complete(self, request: ModelRequest) -> Completion: ...


@dataclass
class FakeProvider:
    """Answers from a callable. Token counts are derived from text length."""

    respond: Callable[[ModelRequest], Any]
    name: str = "fake"
    is_fake: bool = True
    calls: list[ModelRequest] = field(default_factory=list)

    def complete(self, request: ModelRequest) -> Completion:
        self.calls.append(request)
        reply = self.respond(request)
        if isinstance(reply, Completion):
            return reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return Completion(text, input_tokens=len(request.prompt) // 4, output_tokens=len(text) // 4,
                          searches=request.max_searches)
