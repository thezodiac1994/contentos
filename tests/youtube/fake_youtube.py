"""A loopback stand-in for Google's token endpoint and the parts of YouTube the uploader calls."""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from contentos.youtube.api import READ_UPLOAD_SCOPES, Endpoints


class FakeYouTube:
    def __init__(self):
        self.channels: dict[str, list[dict]] = {}   # channel id -> videos
        self.refresh: dict[str, str] = {}           # refresh token -> channel id
        self.codes: dict[str, str] = {}             # auth code -> channel id
        self.access: dict[str, str] = {}            # access token -> channel id
        self.sessions: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.thumbnails: dict[str, list[bytes]] = {}
        self.challenge: str | None = None
        # faults
        self.drop_final_response = 0
        self.expire_after_drop = False
        self.stop_halfway: threading.Event | None = None   # set once half the file has arrived
        self.release = threading.Event()
        self.upload_limit: set[str] = set()
        self.quota_exceeded = False
        self.playlist_hides_unlisted = False
        self.processing_polls = 0
        self.upload_status = "uploaded"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.endpoints = endpoints_at(self.url)

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()

    def add_channel(self, channel_id: str) -> str:
        """Returns a refresh token for the new channel."""
        self.channels[channel_id] = []
        token = f"rt-secret-{uuid.uuid4().hex}"
        self.refresh[token] = channel_id
        return token

    @property
    def videos(self) -> list[dict]:
        return [v for videos in self.channels.values() for v in videos]

    def count(self, method: str, path: str) -> int:
        return sum(1 for m, p in self.calls if m == method and p.startswith(path))

    def expire_sessions(self):
        for s in self.sessions.values():
            s["expired"] = True

    def _handler(fake):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, payload=None, headers=None):
                body = json.dumps(payload).encode() if payload is not None else b""
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def error(self, status, reason):
                self.reply(status, {"error": {"code": status, "errors": [{"reason": reason}]}})

            def channel(self):
                return fake.access.get(self.headers.get("Authorization", "").removeprefix("Bearer "))

            def do_GET(self):
                self.route("GET")

            def do_POST(self):
                self.route("POST")

            def do_PUT(self):
                self.route("PUT")

            def route(self, method):
                parts = urlsplit(self.path)
                path, query = parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}
                fake.calls.append((method, path))
                length = int(self.headers.get("Content-Length") or 0)
                if method == "PUT":
                    return self.put(path, length)
                body = self.rfile.read(length)
                if path == "/token":
                    return self.token({k: v[0] for k, v in parse_qs(body.decode()).items()})
                channel = self.channel()
                if not channel:
                    return self.error(401, "authError")
                if fake.quota_exceeded:
                    return self.error(403, "quotaExceeded")
                if path == "/youtube/v3/channels":
                    return self.reply(200, {"items": [{"id": channel, "snippet": {"title": f"Title {channel}"},
                                                       "contentDetails": {"relatedPlaylists": {"uploads": "UU" + channel}}}]})
                if path == "/youtube/v3/playlistItems":
                    assert query["playlistId"] == "UU" + channel
                    items = [v for v in reversed(fake.channels[channel])
                             if not (fake.playlist_hides_unlisted and v["status"]["privacyStatus"] == "unlisted")]
                    start = int(query.get("pageToken", 0))
                    page = {"items": [{"contentDetails": {"videoId": v["id"]},
                                       "snippet": {"publishedAt": v["snippet"]["publishedAt"]}}
                                      for v in items[start:start + 2]]}       # tiny pages exercise paging
                    if start + 2 < len(items):
                        page["nextPageToken"] = str(start + 2)
                    return self.reply(200, page)
                if path == "/youtube/v3/videos" and method == "GET":
                    ids = query["id"].split(",")
                    found = [dict(v) for v in fake.channels[channel] if v["id"] in ids]
                    for v in found:
                        v["status"] = {**v["status"], "uploadStatus": fake.upload_status}
                        done = fake.processing_polls <= 0
                        v["processingDetails"] = {"processingStatus": "succeeded" if done else "processing"}
                    if "processingDetails" in query["part"]:
                        fake.processing_polls -= 1
                    return self.reply(200, {"items": found})
                if path == "/upload/youtube/v3/videos" and method == "POST":
                    if channel in fake.upload_limit:
                        return self.error(400, "uploadLimitExceeded")
                    sid = uuid.uuid4().hex
                    fake.sessions[sid] = {
                        "channel": channel, "body": json.loads(body), "data": bytearray(), "video": None,
                        "expired": False, "size": int(self.headers["X-Upload-Content-Length"]),
                        "slug": self.headers.get("Slug")}
                    return self.reply(200, headers={"Location": f"{fake.url}/upload/session/{sid}?upload_id=secret-{sid}"})
                if path == "/upload/youtube/v3/thumbnails/set":
                    fake.thumbnails.setdefault(query["videoId"], []).append(body)
                    return self.reply(200, {"items": []})
                self.error(404, "notFound")

            def token(self, form):
                if form["grant_type"] == "authorization_code":
                    digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                    if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != fake.challenge:
                        return self.reply(400, {"error": "invalid_grant"})
                    channel = fake.codes.pop(form["code"])
                    token = fake.add_channel(channel) if channel not in fake.channels else f"rt-{uuid.uuid4().hex}"
                    fake.refresh[token] = channel
                    extra = {"refresh_token": token, "scope": " ".join(READ_UPLOAD_SCOPES)}
                else:
                    channel, extra = fake.refresh.get(form["refresh_token"]), {}
                    if not channel:
                        return self.reply(400, {"error": "invalid_grant"})
                access = f"at-secret-{uuid.uuid4().hex}"
                fake.access[access] = channel
                self.reply(200, {"access_token": access, "expires_in": 3599, **extra})

            def put(self, path, length):
                session = fake.sessions.get(path.rsplit("/", 1)[1])
                channel = self.channel()
                if not channel:
                    self.rfile.read(length)
                    return self.error(401, "authError")
                if not session or session["expired"] or session["channel"] != channel:
                    self.rfile.read(length)
                    return self.error(404, "notFound")
                content_range = self.headers["Content-Range"].removeprefix("bytes ")
                span, size = content_range.split("/")
                assert int(size) == session["size"]
                if span != "*":
                    first, last = map(int, span.split("-"))
                    assert first == len(session["data"]), "non-contiguous upload"
                    assert length == last - first + 1
                    remaining = length
                    while remaining:
                        piece = self.rfile.read(min(remaining, 16 * 1024))
                        if not piece:
                            return
                        session["data"] += piece
                        remaining -= len(piece)
                        if fake.stop_halfway and len(session["data"]) >= session["size"] // 2:
                            event, fake.stop_halfway = fake.stop_halfway, None
                            event.set()
                            fake.release.wait(30)
                            self.close_connection = True     # the rest of this request never arrives
                            return
                if len(session["data"]) == session["size"]:
                    finished_now = session["video"] is None
                    if finished_now:
                        session["video"] = fake.create(session)
                    if finished_now and fake.drop_final_response:
                        fake.drop_final_response -= 1
                        session["expired"] = fake.expire_after_drop
                        self.close_connection = True
                        return
                    return self.reply(201, session["video"])
                have = len(session["data"])
                self.reply(308, headers={"Range": f"bytes=0-{have - 1}"} if have else {})

        return Handler

    def create(self, session) -> dict:
        body = session["body"]
        video = {
            "id": f"yt{uuid.uuid4().hex[:9]}",
            "snippet": {**body["snippet"], "channelId": session["channel"],
                        "publishedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
            "status": dict(body["status"]), "paidProductPlacementDetails": body["paidProductPlacementDetails"],
            "fileDetails": {"fileSize": str(session["size"]), "fileName": session["slug"]},
            "sha256": hashlib.sha256(bytes(session["data"])).hexdigest(),
        }
        self.channels[session["channel"]].append(video)
        return video


def endpoints_at(url: str) -> Endpoints:
    return Endpoints(api=f"{url}/youtube/v3", upload=f"{url}/upload/youtube/v3",
                     auth=f"{url}/auth", token=f"{url}/token")
