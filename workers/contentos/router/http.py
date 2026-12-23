"""Shared HTTP handling: which failures were certainly not billed."""
from __future__ import annotations

import httpx

from contentos.router.providers import ProviderRejected, ProviderUncertain, ProviderUnavailable

# Refused before the model ran.
NOT_BILLED = {429, 500, 503, 529}
TIMEOUT_S = 600


def post(client: httpx.Client, url: str, headers: dict, body: dict) -> dict:
    try:
        response = client.post(url, headers=headers, json=body, timeout=TIMEOUT_S)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        raise ProviderUnavailable(f"could not connect: {type(e).__name__}") from e
    except httpx.HTTPError as e:
        raise ProviderUncertain(f"no answer: {type(e).__name__}") from e
    if response.status_code == 200:
        try:
            return response.json()
        except ValueError as e:
            raise ProviderUncertain("unreadable answer") from e
    try:
        kind = response.json()["error"]["type"]
    except (ValueError, KeyError, TypeError):
        kind = "unknown"
    detail = f"HTTP {response.status_code} ({kind})"  # never the body: it can echo the request
    if response.status_code in NOT_BILLED:
        raise ProviderUnavailable(detail)
    if 400 <= response.status_code < 500:
        raise ProviderRejected(detail)
    raise ProviderUncertain(detail)
