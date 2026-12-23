"""HTTP, per-channel access tokens and the quota ledger. Errors never carry headers, URLs or tokens."""
from __future__ import annotations

import http.client
import json
import os
import ssl
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import psycopg

from contentos.pipeline.machine import TransientError

from .vault import Vault

READ_UPLOAD_SCOPES = ("https://www.googleapis.com/auth/youtube.upload",
                      "https://www.googleapis.com/auth/youtube.readonly")

# method -> (bucket, units), from the official quota calculator.
QUOTA = {
    "videos.insert": ("videos_insert", 1),
    "search.list": ("search_list", 1),                      # never called; listed for completeness
    "videos.batchGetStats": ("videos_batch_get_stats", 1),
    "videos.list": ("general", 1),
    "channels.list": ("general", 1),
    "playlistItems.list": ("general", 1),
    "thumbnails.set": ("general", 50),
}


class ApiError(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(f"YouTube returned {status} {reason}")
        self.status, self.reason = status, reason


class AuthRequired(Exception):
    """The channel's authorization is expired, revoked or missing; only `connect` fixes it."""


class QuotaExhausted(Exception):
    """Wait for the midnight Pacific reset."""


@dataclass(frozen=True)
class Endpoints:
    api: str = "https://www.googleapis.com/youtube/v3"
    upload: str = "https://www.googleapis.com/upload/youtube/v3"
    auth: str = "https://accounts.google.com/o/oauth2/v2/auth"
    token: str = "https://oauth2.googleapis.com/token"


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    client_secret: str

    def __repr__(self) -> str:
        return "OAuthClient(...)"

    @classmethod
    def from_env(cls) -> "OAuthClient":
        path = os.environ.get("CONTENTOS_YT_CLIENT_SECRETS")
        if not path:
            raise SystemExit("set CONTENTOS_YT_CLIENT_SECRETS to the Desktop client JSON")
        data = json.loads(Path(path).read_text())["installed"]
        return cls(data["client_id"], data["client_secret"])


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> dict:
        return json.loads(self.body or b"{}")

    @property
    def reason(self) -> str:
        try:
            error = self.json()["error"]
            if isinstance(error, str):
                return error
            return (error.get("errors") or [{}])[0].get("reason") or error.get("status") or "unknown"
        except (ValueError, KeyError, TypeError, AttributeError):
            return "unknown"


def send(method: str, url: str, headers: dict, body: bytes = b"", timeout: float = 120) -> Response:
    """One request. http.client is used because it never follows the protocol's 308 as a redirect."""
    parts = urlsplit(url)
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(parts.netloc, timeout=timeout, context=ssl.create_default_context())
    elif parts.scheme == "http" and parts.hostname == "127.0.0.1":
        conn = http.client.HTTPConnection(parts.netloc, timeout=timeout)
    else:
        raise ValueError("only https (or the loopback fake) is allowed")
    try:
        conn.request(method, f"{parts.path}?{parts.query}" if parts.query else parts.path, body=body,
                     headers={**headers, "Content-Length": str(len(body))})
        reply = conn.getresponse()
        return Response(reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read())
    except (OSError, http.client.HTTPException) as e:
        raise TransientError(f"network error: {type(e).__name__}") from None
    finally:
        conn.close()


def token_request(endpoints: Endpoints, http_send, data: dict) -> Response:
    return http_send("POST", endpoints.token, {"Content-Type": "application/x-www-form-urlencoded"},
                     urlencode(data).encode())


def reserve_quota(conn: psycopg.Connection, method: str, video_id=None, project: str | None = None) -> None:
    """Record the units before calling. A failed call still costs quota, so nothing is refunded."""
    bucket, units = QUOTA[method]
    project = project or os.environ.get("CONTENTOS_GCP_PROJECT", "contentos-prod")
    try:
        conn.execute(
            "INSERT INTO youtube_quota_ledger (gcp_project, bucket, method, units, video_id, idempotency_key) "
            "VALUES (%s,%s,%s,%s,%s,%s)", (project, bucket, method, units, video_id, str(uuid.uuid4())))
    except psycopg.Error as e:
        if e.sqlstate == "CO004":
            raise QuotaExhausted(f"{bucket} quota is used up for today") from None
        raise


def auth_failed(conn: psycopg.Connection, channel_id, reason: str) -> None:
    with conn.transaction():
        conn.execute("UPDATE oauth_credentials SET is_healthy = false, last_error = %s WHERE channel_id = %s",
                     (reason, channel_id))
        conn.execute(
            "INSERT INTO alert_events (dedupe_key, channel_id, title, body) "
            "SELECT 'youtube-auth:' || id, id, 'Reconnect YouTube: ' || brand_name, %s FROM channels WHERE id = %s "
            "ON CONFLICT (dedupe_key) DO UPDATE SET status = 'open', delivered_at = NULL, body = EXCLUDED.body",
            (f"Uploads are waiting. {reason}. Run: python -m contentos.youtube connect", channel_id))


class Channel:
    """Calls made on behalf of exactly one channel. Access tokens stay in memory."""

    def __init__(self, conn, channel_id, endpoints: Endpoints, vault: Vault, client: OAuthClient, http=send):
        self.conn, self.id, self.endpoints, self.vault, self.client, self.http = (
            conn, channel_id, endpoints, vault, client, http)
        self._access: str | None = None

    def refresh(self) -> str:
        row = self.conn.execute("SELECT * FROM oauth_credentials WHERE channel_id = %s", (self.id,)).fetchone()
        if not row:
            raise AuthRequired("this channel was never connected")
        if not row["is_healthy"]:
            raise AuthRequired(row["last_error"] or "authorization is not healthy")
        if row["key_id"] != self.vault.key_id:
            raise ValueError(f"the token was sealed with key {row['key_id']}, not {self.vault.key_id}")
        reply = token_request(self.endpoints, self.http, {
            "client_id": self.client.client_id, "client_secret": self.client.client_secret,
            "refresh_token": self.vault.open(row["refresh_token_enc"], f"refresh:{self.id}"),
            "grant_type": "refresh_token"})
        if reply.status == 400 and reply.reason == "invalid_grant":
            auth_failed(self.conn, self.id, "Google rejected the refresh token (expired or revoked)")
            raise AuthRequired("refresh token expired or revoked")
        if reply.status != 200:
            if reply.status >= 500 or reply.status == 429:
                raise TransientError(f"token endpoint returned {reply.status}")
            raise ApiError(reply.status, reply.reason)
        self.conn.execute("UPDATE oauth_credentials SET authorization_verified_at = now(), last_error = NULL "
                          "WHERE channel_id = %s", (self.id,))
        self._access = reply.json()["access_token"]
        return self._access

    def request(self, method: str, url: str, headers: dict | None = None, body: bytes = b"",
                quota: str | None = None, video_id=None) -> Response:
        """Returns any answer the caller can act on; retryable and channel-wide failures raise."""
        for fresh in (False, True):
            token = self.refresh() if fresh or not self._access else self._access
            if quota:
                reserve_quota(self.conn, quota, video_id)
            reply = self.http(method, url, {**(headers or {}), "Authorization": f"Bearer {token}"}, body)
            if reply.status != 401:
                break
        if reply.status == 401:
            auth_failed(self.conn, self.id, "YouTube rejected a fresh access token")
            raise AuthRequired("access rejected")
        if reply.status == 403 and reply.reason in ("quotaExceeded", "dailyLimitExceeded"):
            raise QuotaExhausted("YouTube says the daily quota is used up")
        if reply.status >= 500 or (reply.status in (403, 429) and reply.reason in
                                   ("rateLimitExceeded", "userRateLimitExceeded", "userRequestsExceedRateLimit")):
            raise TransientError(f"YouTube returned {reply.status} {reply.reason}")
        return reply

    def get(self, resource: str, method: str, video_id=None, **params) -> dict:
        reply = self.request("GET", f"{self.endpoints.api}/{resource}?{urlencode(params)}",
                             quota=method, video_id=video_id)
        if reply.status != 200:
            raise ApiError(reply.status, reply.reason)
        return reply.json()

    def videos(self, ids: list[str], parts: str, video_id=None) -> list[dict]:
        return self.get("videos", "videos.list", video_id, part=parts, id=",".join(ids))["items"]

    def recent_uploads(self, since_iso: str, video_id=None, pages: int = 5) -> list[str]:
        """IDs from the channel's uploads playlist, newest first, back to `since_iso`. Never search.list."""
        mine = self.get("channels", "channels.list", video_id, part="contentDetails", mine="true")["items"]
        playlist = mine[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        ids, token = [], None
        for _ in range(pages):
            try:
                page = self.get("playlistItems", "playlistItems.list", video_id, part="contentDetails,snippet",
                                playlistId=playlist, maxResults=50, **({"pageToken": token} if token else {}))
            except ApiError as e:
                if e.reason == "playlistNotFound":      # a channel with no uploads yet
                    break
                raise
            ids += [i["contentDetails"]["videoId"] for i in page["items"]
                    if i["snippet"]["publishedAt"] >= since_iso]
            token = page.get("nextPageToken")
            if not token or any(i["snippet"]["publishedAt"] < since_iso for i in page["items"]):
                break
        return ids
