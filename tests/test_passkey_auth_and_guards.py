"""End-to-end tests for 2-person WebAuthn passkeys and strict auth guards on every live route."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import struct
import uuid
from datetime import datetime, timedelta, timezone

import cbor2
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from contentos import db
from contentos.auth import SESSION_COOKIE, PasskeyService
from contentos.intake import IntakeService
from contentos.storage import LocalObjectStore
from contentos_api.app import app, auth_rate_limiter

ORIGIN = "http://localhost:3000"
RP_ID = "localhost"


class _SoftAuthenticator:
    """Minimal WebAuthn software authenticator for tests (standard ECDSA P-256 + COSE)."""

    def __init__(self, rp_id: str = RP_ID, origin: str = ORIGIN) -> None:
        self.rp_id = rp_id
        self.origin = origin
        self.priv = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = secrets.token_bytes(32)
        self.sign_count = 0

    def _cose_public_key(self) -> bytes:
        nums = self.priv.public_key().public_numbers()
        x = nums.x.to_bytes(32, "big")
        y = nums.y.to_bytes(32, "big")
        # COSE_Key EC2 P-256 ES256
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: x, -3: y})

    def make_registration_credential(self, challenge_b64: str) -> dict:
        client_data = json.dumps(
            {"type": "webauthn.create", "challenge": challenge_b64, "origin": self.origin}
        ).encode("utf-8")
        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        flags = 0x01 | 0x04 | 0x40  # UP | UV | AT
        aaguid = b"\x00" * 16
        cose_pub = self._cose_public_key()
        auth_data = (
            rp_hash
            + bytes([flags])
            + struct.pack(">I", self.sign_count)
            + aaguid
            + struct.pack(">H", len(self.cred_id))
            + self.cred_id
            + cose_pub
        )
        att_obj = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        cred_b64 = bytes_to_base64url(self.cred_id)
        return {
            "id": cred_b64,
            "rawId": cred_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "attestationObject": bytes_to_base64url(att_obj),
                "transports": ["internal"],
            },
        }

    def make_assertion_credential(self, challenge_b64: str) -> dict:
        self.sign_count += 1
        client_data = json.dumps(
            {"type": "webauthn.get", "challenge": challenge_b64, "origin": self.origin}
        ).encode("utf-8")
        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        flags = 0x01 | 0x04  # UP | UV
        auth_data = rp_hash + bytes([flags]) + struct.pack(">I", self.sign_count)
        client_hash = hashlib.sha256(client_data).digest()
        sig = self.priv.sign(auth_data + client_hash, ec.ECDSA(ec.hashes.SHA256()) if hasattr(ec, "hashes") else _sha256())
        cred_b64 = bytes_to_base64url(self.cred_id)
        return {
            "id": cred_b64,
            "rawId": cred_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "authenticatorData": bytes_to_base64url(auth_data),
                "signature": bytes_to_base64url(sig),
                "userHandle": None,
            },
        }


def _sha256():
    from cryptography.hazmat.primitives import hashes
    return hashes.SHA256()


@pytest.fixture()
def temp_db(monkeypatch):
    db_name = f"contentos_auth_{uuid.uuid4().hex[:10]}"
    admin_url = "postgresql:///postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{db_name}"')
    url = f"postgresql:///{db_name}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("CONTENTOS_RP_ID", RP_ID)
    monkeypatch.setenv("CONTENTOS_RP_ORIGIN", ORIGIN)
    monkeypatch.delenv("CONTENTOS_CLI_TOKEN", raising=False)
    monkeypatch.delenv("CONTENTOS_API_TOKEN", raising=False)
    monkeypatch.delenv("LABEL_TOKEN", raising=False)
    db.migrate(url)
    try:
        yield url
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s",
                (db_name,),
            )
            conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')


def test_every_live_route_refuses_unauthenticated_requests(temp_db):
    client = TestClient(app, headers={"Origin": ORIGIN})
    dummy_id = str(uuid.uuid4())
    protected_calls = [
        ("GET", "/api/v1/home", None),
        ("POST", f"/api/v1/alerts/{dummy_id}/actions", {"action": "retry", "token": "a" * 24}),
        ("POST", f"/api/v1/mutations/{dummy_id}/undo", None),
        ("POST", "/api/v1/factory/toggle", None),
        ("POST", f"/api/v1/channels/{dummy_id}/autopilot", {"action": "resume"}),
        ("GET", f"/api/v1/videos/{dummy_id}/preview-url", None),
        ("GET", "/api/v1/intake/overview", None),
        ("POST", "/api/v1/intake/channels/prepare", {"show_bible": {}, "niche": "tech"}),
        ("POST", "/api/v1/intake/channels", {"show_bible": {}, "niche": "tech", "confirmed": True}),
        ("POST", "/api/v1/intake/topics", {"channel_id": dummy_id, "headline": "x", "sources": []}),
        ("POST", "/api/v1/intake/videos", {"channel_id": dummy_id, "topic_id": dummy_id}),
        ("GET", "/api/v1/auth/me", None),
        ("POST", "/api/v1/auth/devices/code", None),
        ("POST", "/api/v1/auth/invite", {"display_name": "Alex"}),
    ]
    for method, path, payload in protected_calls:
        resp = client.request(method, path, json=payload)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


def test_passkey_lifecycle_two_users_second_device_signout_and_expiry(temp_db, monkeypatch):
    svc = PasskeyService(db_url=temp_db)
    client = TestClient(app, headers={"Origin": ORIGIN})

    # 1. Status starts in needs_setup=True
    st = client.get("/api/v1/auth/status").json()
    assert st["needs_setup"] is True
    assert st["authenticated"] is False

    # 2. First-user setup with one-time code
    boot = svc.create_setup_code(purpose="first_user", display_name="Gautam")
    opt = client.post("/api/v1/auth/register/options", json={"setup_code": boot["code"]})
    assert opt.status_code == 200
    opt_body = opt.json()

    auth1_phone = _SoftAuthenticator()
    cred1 = auth1_phone.make_registration_credential(opt_body["options"]["challenge"])
    ver = client.post(
        "/api/v1/auth/register/verify",
        json={
            "challenge_id": opt_body["challenge_id"],
            "credential": cred1,
            "device_name": "Gautam iPhone",
        },
    )
    assert ver.status_code == 200, ver.text
    assert SESSION_COOKIE in ver.cookies

    # Live routes now succeed with passkey cookie
    assert client.get("/api/v1/home").status_code == 200
    me = client.get("/api/v1/auth/me").json()
    assert me["user"]["display_name"] == "Gautam"
    assert len(me["devices"]) == 1

    # 3. Add a second device for the same user
    dev_code = client.post("/api/v1/auth/devices/code").json()["code"]
    client2 = TestClient(app, headers={"Origin": ORIGIN})
    opt2 = client2.post("/api/v1/auth/register/options", json={"setup_code": dev_code}).json()
    auth1_laptop = _SoftAuthenticator()
    cred2 = auth1_laptop.make_registration_credential(opt2["options"]["challenge"])
    ver2 = client2.post(
        "/api/v1/auth/register/verify",
        json={
            "challenge_id": opt2["challenge_id"],
            "credential": cred2,
            "device_name": "Gautam MacBook",
        },
    )
    assert ver2.status_code == 200, ver2.text
    assert len(client2.get("/api/v1/auth/me").json()["devices"]) == 2

    # 4. Sign out revokes session immediately
    assert client.post("/api/v1/auth/logout").status_code == 200
    assert client.get("/api/v1/home").status_code == 401

    # 5. Sign back in with passkey assertion
    login_opt = client.post("/api/v1/auth/login/options").json()
    assertion = auth1_phone.make_assertion_credential(login_opt["options"]["challenge"])
    login_ver = client.post(
        "/api/v1/auth/login/verify",
        json={"challenge_id": login_opt["challenge_id"], "credential": assertion},
    )
    assert login_ver.status_code == 200, login_ver.text
    assert client.get("/api/v1/home").status_code == 200

    # 6. Invite second person (max 2 users)
    inv = client.post("/api/v1/auth/invite", json={"display_name": "Co-Owner"})
    assert inv.status_code == 200
    client_co = TestClient(app, headers={"Origin": ORIGIN})
    opt_co = client_co.post(
        "/api/v1/auth/register/options", json={"setup_code": inv.json()["code"]}
    ).json()
    auth_co = _SoftAuthenticator()
    cred_co = auth_co.make_registration_credential(opt_co["options"]["challenge"])
    assert (
        client_co.post(
            "/api/v1/auth/register/verify",
            json={
                "challenge_id": opt_co["challenge_id"],
                "credential": cred_co,
                "device_name": "Co-Owner Phone",
            },
        ).status_code
        == 200
    )

    # Third user is refused
    inv3 = client.post("/api/v1/auth/invite", json={"display_name": "Third Person"})
    assert inv3.status_code == 400
    assert "Maximum of 2" in inv3.json()["detail"]

    # 7. Session expiry is enforced
    with db.connect(temp_db) as conn, conn.transaction():
        conn.execute(
            "UPDATE auth_sessions SET expires_at = %s",
            (datetime.now(timezone.utc) - timedelta(seconds=10),),
        )
    assert client.get("/api/v1/home").status_code == 401

    # 8. CLI token works via Authorization Bearer header, NOT via cookie
    monkeypatch.setenv("CONTENTOS_CLI_TOKEN", "cli-secret-token-xyz")
    cli_client = TestClient(app)
    assert cli_client.get("/api/v1/home").status_code == 401
    cli_client.cookies.set("label_token", "cli-secret-token-xyz")
    assert cli_client.get("/api/v1/home").status_code == 401
    ok = cli_client.get(
        "/api/v1/home", headers={"Authorization": "Bearer cli-secret-token-xyz"}
    )
    assert ok.status_code == 200


def _register(client, service, code, authenticator):
    options = client.post("/api/v1/auth/register/options", json={"setup_code": code}).json()
    credential = authenticator.make_registration_credential(options["options"]["challenge"])
    return options, client.post("/api/v1/auth/register/verify",
                                json={"challenge_id": options["challenge_id"], "credential": credential})


def test_codes_and_challenges_work_once_and_expire(temp_db):
    service = PasskeyService(db_url=temp_db)
    client = TestClient(app, headers={"Origin": ORIGIN})
    authenticator = _SoftAuthenticator()

    stale = service.create_setup_code(purpose="first_user", display_name="Owner",
                                      now=datetime.now(timezone.utc) - timedelta(minutes=16))["code"]
    assert client.post("/api/v1/auth/register/options", json={"setup_code": stale}).status_code == 400

    code = service.create_setup_code(purpose="first_user", display_name="Owner")["code"]
    options = client.post("/api/v1/auth/register/options", json={"setup_code": code}).json()
    bad = _SoftAuthenticator(origin="https://evil.example").make_registration_credential(
        options["options"]["challenge"])
    assert client.post("/api/v1/auth/register/verify",
                       json={"challenge_id": options["challenge_id"], "credential": bad}).status_code == 400
    # The failed attempt spent the challenge: the right answer to it no longer works.
    good = authenticator.make_registration_credential(options["options"]["challenge"])
    assert client.post("/api/v1/auth/register/verify",
                       json={"challenge_id": options["challenge_id"], "credential": good}).status_code == 400

    assert _register(client, service, code, authenticator)[1].status_code == 200
    assert client.post("/api/v1/auth/register/options", json={"setup_code": code}).status_code == 400


def test_the_session_cookie_is_protected(temp_db, monkeypatch):
    service = PasskeyService(db_url=temp_db)
    client = TestClient(app, headers={"Origin": ORIGIN})
    code = service.create_setup_code(purpose="first_user", display_name="Owner")["code"]
    _, verified = _register(client, service, code, _SoftAuthenticator())
    cookie = verified.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" not in cookie  # plain-HTTP localhost

    for origin in ("https://evil.example", "http://testserver", "null"):
        assert client.post("/api/v1/auth/devices/code", headers={"Origin": origin}).status_code == 403
    no_origin = TestClient(app, cookies={SESSION_COOKIE: client.cookies[SESSION_COOKIE]})
    for path in ("/api/v1/auth/devices/code", "/api/v1/auth/logout", "/api/v1/factory/toggle"):
        assert no_origin.post(path).status_code == 403

    # A device added from a session is bound to that session, not to whoever learns the challenge id.
    options = client.post("/api/v1/auth/register/options", json={}).json()
    credential = _SoftAuthenticator().make_registration_credential(options["options"]["challenge"])
    stranger = TestClient(app, headers={"Origin": ORIGIN})
    assert stranger.post("/api/v1/auth/register/verify",
                         json={"challenge_id": options["challenge_id"], "credential": credential}).status_code == 400

    monkeypatch.setenv("CONTENTOS_RP_ORIGIN", "https://factory.example")
    cleared = client.post("/api/v1/auth/logout", headers={"Origin": "https://factory.example"}).headers["set-cookie"]
    assert "secure" in cleared.lower()


def test_no_secret_has_a_usable_default(temp_db, monkeypatch, tmp_path):
    client = TestClient(app)
    for name, value in (("CONTENTOS_CLI_TOKEN", "replace-with-random-cli-token"), ("CONTENTOS_CLI_TOKEN", "short"),
                        ("LABEL_TOKEN", "a-label-token-long-enough")):
        monkeypatch.delenv("CONTENTOS_CLI_TOKEN", raising=False)
        monkeypatch.setenv(name, value)
        assert client.get("/api/v1/home", headers={"Authorization": f"Bearer {value}"}).status_code == 401
    for value in ("", "replace-with-32-byte-random-hex"):
        monkeypatch.setenv("CONTENTOS_SIGNING_SECRET", value)
        with pytest.raises(RuntimeError, match="CONTENTOS_SIGNING_SECRET"):
            LocalObjectStore(tmp_path).signed_get_url("masters/a.mp4")
        with pytest.raises(RuntimeError, match="CONTENTOS_SIGNING_SECRET"):
            IntakeService(db_url=temp_db)._sign_channel_confirmation({}, "niche", 1)


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    auth_rate_limiter.reset()
    yield
    auth_rate_limiter.reset()


def test_auth_rate_limiting_behind_caddy_and_forged_header_rejection(temp_db, monkeypatch):
    monkeypatch.setenv("CONTENTOS_AUTH_RATE_LIMIT_PER_MIN", "3")
    monkeypatch.setenv("CONTENTOS_SETUP_CODE_GLOBAL_LIMIT_PER_MIN", "20")
    monkeypatch.delenv("CONTENTOS_TRUSTED_PROXIES", raising=False)

    # 1. Untrusted direct peer: rotating forged X-Forwarded-For / X-Real-Client-IP CANNOT bypass limit.
    direct = TestClient(app, headers={"Origin": ORIGIN}, client=("198.51.100.7", 50000))
    for i in range(3):
        r = direct.post(
            "/api/v1/auth/register/options",
            json={"setup_code": f"FAKE-{i}"},
            headers={
                "X-Forwarded-For": f"203.0.113.{i + 1}",
                "X-Real-Client-IP": f"203.0.113.{i + 10}",
            },
        )
        assert r.status_code == 400  # reached handler, invalid code
    blocked = direct.post(
        "/api/v1/auth/register/options",
        json={"setup_code": "FAKE-99"},
        headers={"X-Forwarded-For": "203.0.113.99", "X-Real-Client-IP": "203.0.113.99"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1

    # 2. Behind Caddy (trusted proxy CIDR): X-Real-Client-IP separates real clients,
    #    while rotating forged X-Forwarded-For still cannot bypass the limit.
    auth_rate_limiter.reset()
    monkeypatch.setenv("CONTENTOS_TRUSTED_PROXIES", "172.18.0.0/16")
    caddy = TestClient(app, headers={"Origin": ORIGIN}, client=("172.18.0.5", 44321))
    for i in range(3):
        r = caddy.post(
            "/api/v1/auth/login/options",
            headers={
                "X-Real-Client-IP": "203.0.113.10",
                "X-Forwarded-For": f"10.0.0.{i + 1}",
            },
        )
        assert r.status_code == 400
    assert (
        caddy.post(
            "/api/v1/auth/login/options",
            headers={
                "X-Real-Client-IP": "203.0.113.10",
                "X-Forwarded-For": "10.0.0.99",
            },
        ).status_code
        == 429
    )
    # A different real client behind Caddy is not affected by the first client's limit.
    other = caddy.post(
        "/api/v1/auth/login/options",
        headers={"X-Real-Client-IP": "203.0.113.11"},
    )
    assert other.status_code == 400


