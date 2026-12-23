"""Sliding-window rate limiter for auth and one-time code endpoints, safe behind Caddy."""

from __future__ import annotations

import ipaddress
import math
import os
import threading
import time
from collections import deque
from typing import Iterable

from fastapi import Request

AUTH_RATE_LIMITED_PATHS = frozenset(
    {
        "/api/v1/auth/register/options",
        "/api/v1/auth/register/verify",
        "/api/v1/auth/login/options",
        "/api/v1/auth/login/verify",
        "/api/v1/auth/devices/code",
        "/api/v1/auth/invite",
    }
)

SETUP_CODE_PATHS = frozenset(
    {
        "/api/v1/auth/register/options",
        "/api/v1/auth/register/verify",
    }
)


def parse_trusted_proxies(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return nets


def resolve_client_ip(
    request: Request,
    trusted_proxies: Iterable[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> str:
    """Return the real client IP, ignoring forwarding headers unless the TCP peer is a trusted proxy.

    Behind Caddy, `header_up X-Real-Client-IP {remote_host}` overwrites any client-supplied value
    with the actual TCP peer IP. `X-Forwarded-For` is never trusted because clients can append/forge it.
    """
    peer = (request.client.host if request.client else "") or "unknown"
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer

    if any(peer_ip in net for net in trusted_proxies):
        forwarded = request.headers.get("x-real-client-ip", "").strip()
        if forwarded:
            try:
                return str(ipaddress.ip_address(forwarded))
            except ValueError:
                pass
    return str(peer_ip)


class AuthRateLimiter:
    """In-memory sliding-window limiter with per-IP and global setup-code buckets."""

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        max_per_ip: int = 15,
        max_setup_global: int = 30,
    ) -> None:
        self.window_seconds = window_seconds
        self.max_per_ip = max_per_ip
        self.max_setup_global = max_setup_global
        self._lock = threading.Lock()
        self._ip_hits: dict[str, deque[float]] = {}
        self._global_setup_hits: deque[float] = deque()

    def reset(self) -> None:
        with self._lock:
            self._ip_hits.clear()
            self._global_setup_hits.clear()

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check(self, request: Request, *, now: float | None = None) -> tuple[bool, int]:
        path = request.url.path
        if path not in AUTH_RATE_LIMITED_PATHS:
            return True, 0

        trusted = parse_trusted_proxies(os.environ.get("CONTENTOS_TRUSTED_PROXIES", ""))
        ip = resolve_client_ip(request, trusted)
        ts = now if now is not None else time.monotonic()
        cutoff = ts - self.window_seconds

        max_ip = int(os.environ.get("CONTENTOS_AUTH_RATE_LIMIT_PER_MIN", str(self.max_per_ip)))
        max_global = int(
            os.environ.get("CONTENTOS_SETUP_CODE_GLOBAL_LIMIT_PER_MIN", str(self.max_setup_global))
        )

        with self._lock:
            ip_bucket = self._ip_hits.setdefault(ip, deque())
            self._prune(ip_bucket, cutoff)
            if len(ip_bucket) >= max_ip:
                retry_after = max(1, math.ceil(self.window_seconds - (ts - ip_bucket[0])))
                return False, retry_after

            if path in SETUP_CODE_PATHS:
                self._prune(self._global_setup_hits, cutoff)
                if len(self._global_setup_hits) >= max_global:
                    retry_after = max(
                        1, math.ceil(self.window_seconds - (ts - self._global_setup_hits[0]))
                    )
                    return False, retry_after
                self._global_setup_hits.append(ts)

            ip_bucket.append(ts)
            return True, 0
