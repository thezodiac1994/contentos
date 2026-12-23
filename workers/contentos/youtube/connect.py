"""One-time consent per channel: OAuth for desktop apps with a loopback redirect and PKCE."""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import psycopg

from .api import READ_UPLOAD_SCOPES, Endpoints, OAuthClient, reserve_quota, send, token_request
from .vault import Vault


class ConnectError(Exception):
    pass


def loopback_code(auth_url: Callable[[str], str], state: str, port: int = 0, timeout: float = 300) -> tuple[str, str]:
    """Show the consent URL and wait for Google to redirect the browser back. Returns (code, redirect_uri)."""
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            ours = secrets.compare_digest(query.get("state", "").encode(), state.encode())
            if ours:
                result.update(query)
            self.send_response(200 if ours else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. Return to the terminal." if ours else b"Unexpected request.")

        def log_message(self, *args):      # the default logger would print the authorization code
            pass

    with HTTPServer(("127.0.0.1", port), Handler) as server:
        redirect = f"http://127.0.0.1:{server.server_port}"
        print("Open this URL in a browser signed in to the channel's Google account:\n\n"
              f"{auth_url(redirect)}\n", flush=True)
        server.timeout = 1
        deadline = time.monotonic() + timeout
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if "code" not in result:
        raise ConnectError(f"no authorization: {result.get('error', 'timed out')}")
    return result["code"], redirect


def connect_channel(conn: psycopg.Connection, brand: str, google_account: str, vault: Vault, client: OAuthClient,
                    endpoints: Endpoints = Endpoints(), *, confirm: Callable[[str], bool],
                    get_code=loopback_code, http=send, track: str = "niche") -> str:
    """Bind `brand` to the YouTube channel the person authorizes. Returns the channel ID."""
    google_account = google_account.strip().lower()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    code, redirect = get_code(lambda uri: endpoints.auth + "?" + urlencode({
        "client_id": client.client_id, "redirect_uri": uri, "response_type": "code",
        "scope": " ".join(READ_UPLOAD_SCOPES), "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "access_type": "offline", "prompt": "select_account consent",
        "login_hint": google_account}), state)

    reply = token_request(endpoints, http, {
        "client_id": client.client_id, "client_secret": client.client_secret, "code": code,
        "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect})
    if reply.status != 200:
        raise ConnectError(f"Google refused the code: {reply.reason}")
    tokens = reply.json()
    if not tokens.get("refresh_token"):
        raise ConnectError("Google returned no refresh token")
    if missing := set(READ_UPLOAD_SCOPES) - set(tokens.get("scope", "").split()):
        raise ConnectError(f"a permission was left unticked: {', '.join(sorted(missing))}")
    if tokens.get("refresh_token_expires_in"):
        print(f"WARNING: this authorization expires in {tokens['refresh_token_expires_in'] // 86400} days. "
              "Publish the OAuth app 'In production' and connect again (docs/youtube-setup.md).")

    reserve_quota(conn, "channels.list")
    mine = http("GET", f"{endpoints.api}/channels?part=id,snippet&mine=true",
                {"Authorization": f"Bearer {tokens['access_token']}"})
    if mine.status != 200 or len(items := mine.json().get("items", [])) != 1:
        raise ConnectError("that account has no single YouTube channel; pick the channel on Google's screen")
    youtube_id, title = items[0]["id"], items[0]["snippet"]["title"]

    row = conn.execute("SELECT id, youtube_channel_id FROM channels WHERE brand_name = %s", (brand,)).fetchone()
    if row and row["youtube_channel_id"] not in (None, youtube_id):
        raise ConnectError(f"'{brand}' is bound to {row['youtube_channel_id']}, but you authorized {youtube_id}")
    other = conn.execute(
        "SELECT c.brand_name FROM channels c LEFT JOIN oauth_credentials o ON o.channel_id = c.id "
        "WHERE c.brand_name <> %s AND (c.youtube_channel_id = %s OR o.google_account = %s)",
        (brand, youtube_id, google_account)).fetchone()
    if other:
        raise ConnectError(f"that YouTube channel or Google account already belongs to '{other['brand_name']}'")
    if not confirm(f"Connect YouTube channel '{title}' ({youtube_id}) to '{brand}', and allow ContentOS to "
                   "upload videos to it as unlisted and set their thumbnails automatically?"):
        raise ConnectError("cancelled; nothing was saved")

    with conn.transaction():
        if row:
            channel_id = row["id"]
            conn.execute("UPDATE channels SET youtube_channel_id = %s, "
                         "autopilot_consent_at = COALESCE(autopilot_consent_at, now()) WHERE id = %s",
                         (youtube_id, channel_id))
        else:
            channel_id = conn.execute(
                "INSERT INTO channels (brand_name, track, youtube_channel_id, autopilot_consent_at) "
                "VALUES (%s,%s,%s,now()) RETURNING id", (brand, track, youtube_id)).fetchone()["id"]
        conn.execute(
            "INSERT INTO oauth_credentials (channel_id, google_account, refresh_token_enc, key_id, scopes) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (channel_id) DO UPDATE SET google_account = EXCLUDED.google_account, "
            "refresh_token_enc = EXCLUDED.refresh_token_enc, key_id = EXCLUDED.key_id, scopes = EXCLUDED.scopes, "
            "is_healthy = true, last_error = NULL, authorization_verified_at = now()",
            (channel_id, google_account, vault.seal(tokens["refresh_token"], f"refresh:{channel_id}"),
             vault.key_id, list(READ_UPLOAD_SCOPES)))
        conn.execute("UPDATE alert_events SET status = 'expired' WHERE dedupe_key = %s",
                     (f"youtube-auth:{channel_id}",))
    return youtube_id
