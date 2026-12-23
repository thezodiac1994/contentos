"""Tests for unified ObjectStore: LocalObjectStore + S3ObjectStore against a local S3 server."""

from __future__ import annotations

import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import psycopg
import pytest
from fastapi.testclient import TestClient

from contentos import db
from contentos.ops import PostgresOpsBackend, PostgresOpsStore
from contentos.storage import LocalObjectStore, S3ObjectStore
from contentos_api.app import app


class _LocalS3Server:
    """Minimal in-memory S3-compatible HTTP server for testing S3ObjectStore + presigned URLs."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        store = self.objects

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def _key(self) -> str:
                return urlparse(self.path).path.lstrip("/")

            def do_PUT(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length else b""
                ctype = self.headers.get("Content-Type", "application/octet-stream")
                store[self._key()] = (body, ctype)
                self.send_response(200)
                self.send_header("ETag", '"local-etag"')
                self.end_headers()

            def do_HEAD(self):
                key = self._key()
                if key not in store:
                    self.send_response(404)
                    self.end_headers()
                    return
                data, ctype = store[key]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Type", ctype)
                self.end_headers()

            def do_GET(self):
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                # If presigned query params are present, verify SigV4 params exist.
                if "X-Amz-Signature" in qs:
                    assert "X-Amz-Expires" in qs
                    assert "X-Amz-Credential" in qs
                key = parsed.path.lstrip("/")
                if key not in store:
                    self.send_response(404)
                    self.end_headers()
                    return
                data, ctype = store[key]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write(data)

            def do_DELETE(self):
                store.pop(self._key(), None)
                self.send_response(204)
                self.end_headers()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _LocalS3Server:
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_local_object_store_and_signed_media_route(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CONTENTOS_OBJECT_DIR", str(tmp_path))
    monkeypatch.setenv("CONTENTOS_SIGNING_SECRET", "test-signing-secret-123")

    store = LocalObjectStore(tmp_path, signing_secret="test-signing-secret-123")
    key = store.put_bytes("videos/demo-clip.mp4", b"fake-mp4-bytes-12345", content_type="video/mp4")
    assert key == "videos/demo-clip.mp4"
    assert store.exists(key)
    assert store.get_bytes(key) == b"fake-mp4-bytes-12345"
    meta = store.stat(key)
    assert meta.size_bytes == len(b"fake-mp4-bytes-12345")

    with pytest.raises(ValueError):
        store.put_bytes("../escape.mp4", b"nope")

    signed_url = store.signed_get_url(key, ttl_seconds=120)
    assert signed_url.startswith("/api/v1/media/signed?")

    client = TestClient(app)
    ok = client.get(signed_url)
    assert ok.status_code == 200
    assert ok.content == b"fake-mp4-bytes-12345"

    # Tampered signature is refused with 403
    bad = client.get(signed_url[:-4] + "0000")
    assert bad.status_code == 403

    # Expired link is refused with 403
    expired_url = store.signed_get_url(key, ttl_seconds=60, now_ts=1_000_000)
    assert client.get(expired_url).status_code == 403

    store.delete(key)
    assert not store.exists(key)


def test_s3_object_store_against_local_s3_server(tmp_path: Path):
    with _LocalS3Server() as s3:
        store = S3ObjectStore(
            endpoint_url=s3.url,
            bucket="contentos-media",
            access_key_id="test-r2-key",
            secret_access_key="test-r2-secret",
            region_name="auto",
        )
        sample = tmp_path / "master.mp4"
        sample.write_bytes(b"r2-video-master-payload")
        key = store.put_file("renders/ep01/master.mp4", sample, content_type="video/mp4")
        assert store.exists(key)
        assert store.get_bytes(key) == b"r2-video-master-payload"
        meta = store.stat(key)
        assert meta.size_bytes == len(b"r2-video-master-payload")
        assert meta.content_type == "video/mp4"

        presigned = store.signed_get_url(key, ttl_seconds=180)
        assert "X-Amz-Signature=" in presigned
        assert "X-Amz-Expires=180" in presigned
        with urllib.request.urlopen(presigned, timeout=5) as resp:
            assert resp.status == 200
            assert resp.read() == b"r2-video-master-payload"

        store.delete(key)
        assert not store.exists(key)


def test_home_screen_returns_short_lived_signed_video_links(tmp_path: Path, monkeypatch):
    db_name = f"contentos_store_{uuid.uuid4().hex[:10]}"
    admin_url = "postgresql:///postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_name}"')
    url = f"postgresql:///{db_name}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("CONTENTOS_OBJECT_DIR", str(tmp_path))
    monkeypatch.setenv("CONTENTOS_SIGNING_SECRET", "home-signing-secret")
    monkeypatch.setenv("CONTENTOS_CLI_TOKEN", "cli-test-token-0123456")
    db.migrate(url)

    try:
        store = LocalObjectStore(tmp_path, signing_secret="home-signing-secret")
        obj_key = store.put_bytes("renders/fin-01.mp4", b"rendered-mp4-stream", content_type="video/mp4")

        with db.connect(url) as conn, conn.transaction():
            ch = conn.execute(
                "INSERT INTO channels (brand_name, track) VALUES ('Sky Lab', 'niche') RETURNING id"
            ).fetchone()
            ser = conn.execute(
                "INSERT INTO series (channel_id, name, premise) VALUES (%s, 'Main', 'Space explainers') RETURNING id",
                (ch["id"],),
            ).fetchone()
            sb = conn.execute(
                "INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id",
                (ch["id"],),
            ).fetchone()
            minimal_bible = (
                '{"voice_id":"v","target_wpm":150,"palette":{},"typography":{},'
                '"motifs":{},"persona":{},"music_stems":[],"visual_template":{}}'
            )
            vb = conn.execute(
                "INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by) VALUES (%s, 1, %s::jsonb, 'test') RETURNING id",
                (sb["id"], minimal_bible),
            ).fetchone()
            conn.execute(
                "UPDATE show_bibles SET active_version_id = %s WHERE id = %s",
                (vb["id"], sb["id"]),
            )
            vid = conn.execute(
                """
                INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind, title, master_object_key)
                VALUES ('vid-signed-1', %s, %s, %s, 'long_form', 'Finished Master', %s)
                RETURNING id::text AS id
                """,
                (ch["id"], ser["id"], vb["id"], obj_key),
            ).fetchone()

        backend = PostgresOpsBackend(url)
        ops_store = PostgresOpsStore(url)
        home = backend.get_home_data(ops_store, object_store=store, signed_url_ttl_seconds=180)
        preview_url = home["todays_videos"][0]["preview_url"]
        assert preview_url.startswith("/api/v1/media/signed?")

        client = TestClient(app)
        media_resp = client.get(preview_url)
        assert media_resp.status_code == 200
        assert media_resp.content == b"rendered-mp4-stream"

        # Authenticated preview-url refresh endpoint works too
        refresh = client.get(
            f"/api/v1/videos/{vid['id']}/preview-url?ttl_seconds=120",
            headers={"Authorization": "Bearer cli-test-token-0123456"},
        )
        assert refresh.status_code == 200
        assert refresh.json()["url"].startswith("/api/v1/media/signed?")
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')


def test_thumbnails_stored_through_object_store_and_signed_on_home_screen(tmp_path: Path, monkeypatch):
    import hashlib
    from contentos.pipeline import thumbnails

    palette = {
        "background": "#0B1020",
        "surface": "#141B33",
        "text": "#F4F6FB",
        "muted": "#9AA5C4",
        "accent": "#38BDF8",
        "accent_alt": "#F59E0B",
    }

    # 1. Works through S3ObjectStore against the local S3-compatible server
    with _LocalS3Server() as s3:
        s3_store = S3ObjectStore(
            endpoint_url=s3.url,
            bucket="contentos-media",
            access_key_id="test-r2-key",
            secret_access_key="test-r2-secret",
            region_name="auto",
        )
        key, sha = thumbnails.render_to_store(s3_store, "SOLAR SAIL", palette, 1)
        assert key == f"thumbnails/{sha}.png"
        assert s3_store.exists(key)
        cached = s3_store.local_path(key, tmp_path / "cache")
        assert cached.is_file()
        assert hashlib.sha256(cached.read_bytes()).hexdigest() == sha

    # 2. Works through LocalObjectStore and surfaces as signed poster_url on home screen
    db_name = f"contentos_thumb_{uuid.uuid4().hex[:10]}"
    admin_url = "postgresql:///postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_name}"')
    url = f"postgresql:///{db_name}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("CONTENTOS_OBJECT_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("CONTENTOS_SIGNING_SECRET", "thumb-signing-secret-12345")
    db.migrate(url)

    try:
        local_store = LocalObjectStore(tmp_path / "local", signing_secret="thumb-signing-secret-12345")
        thumb_key, thumb_sha = thumbnails.render_to_store(local_store, "SOLAR SAIL", palette, 1)
        master_key = local_store.put_bytes("masters/ep1.mp4", b"mp4-bytes", content_type="video/mp4")

        with db.connect(url) as conn, conn.transaction():
            ch = conn.execute(
                "INSERT INTO channels (brand_name, track) VALUES ('Thumb Lab', 'niche') RETURNING id"
            ).fetchone()
            ser = conn.execute(
                "INSERT INTO series (channel_id, name, premise) VALUES (%s, 'Main', 'Space') RETURNING id",
                (ch["id"],),
            ).fetchone()
            sb = conn.execute(
                "INSERT INTO show_bibles (channel_id) VALUES (%s) RETURNING id", (ch["id"],)
            ).fetchone()
            minimal_bible = (
                '{"voice_id":"v","target_wpm":150,"palette":{},"typography":{},'
                '"motifs":{},"persona":{},"music_stems":[],"visual_template":{}}'
            )
            vb = conn.execute(
                "INSERT INTO show_bible_versions (show_bible_id, version, bible, created_by) VALUES (%s, 1, %s::jsonb, 'test') RETURNING id",
                (sb["id"], minimal_bible),
            ).fetchone()
            conn.execute(
                "UPDATE show_bibles SET active_version_id = %s WHERE id = %s",
                (vb["id"], sb["id"]),
            )
            asset = conn.execute(
                """
                INSERT INTO asset_provenance (source_type, title, object_key, sha256, attribution_text, generator_ref, status, verified_by, verified_at)
                VALUES ('code_rendered', 'Thumb', %s, %s, 'Rendered by ContentOS', %s, 'verified', 'test', now())
                RETURNING id
                """,
                (thumb_key, thumb_sha, thumbnails.GENERATOR_REF),
            ).fetchone()
            vid = conn.execute(
                """
                INSERT INTO videos (idempotency_key, channel_id, series_id, show_bible_version_id, kind, title, master_object_key)
                VALUES ('vid-thumb-1', %s, %s, %s, 'long_form', 'Thumb Test', %s)
                RETURNING id
                """,
                (ch["id"], ser["id"], vb["id"], master_key),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO packaging_variants (video_id, revision, variant_no, concept, title, thumbnail_text, thumbnail_asset_id, width, height, is_selected)
                VALUES (%s, 1, 1, 'angle', 'Thumb Test', 'SOLAR SAIL', %s, 1280, 720, true)
                """,
                (vid["id"], asset["id"]),
            )

        home = PostgresOpsBackend(url).get_home_data(PostgresOpsStore(url), object_store=local_store)
        poster_url = home["todays_videos"][0]["poster_url"]
        assert poster_url is not None
        assert poster_url.startswith("/api/v1/media/signed?")
        resp = TestClient(app).get(poster_url)
        assert resp.status_code == 200
        assert resp.content.startswith(b"\x89PNG")
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')

