"""WebAuthn passkey login for up to two people using py_webauthn (no custom crypto)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import webauthn
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from contentos import db

MAX_USERS = 2
SESSION_COOKIE = "contentos_session"


class AuthError(ValueError):
    """Raised when an auth/setup/WebAuthn operation is invalid or refused."""


@dataclass(frozen=True)
class PasskeyConfig:
    rp_id: str = "localhost"
    rp_name: str = "ContentOS"
    rp_origin: str = "http://localhost:3000"
    session_ttl_hours: int = 168  # 7 days
    setup_code_ttl_minutes: int = 15
    challenge_ttl_minutes: int = 5

    @classmethod
    def from_env(cls) -> PasskeyConfig:
        return cls(
            rp_id=os.environ.get("CONTENTOS_RP_ID", "localhost").strip() or "localhost",
            rp_name=os.environ.get("CONTENTOS_RP_NAME", "ContentOS").strip() or "ContentOS",
            rp_origin=os.environ.get("CONTENTOS_RP_ORIGIN", "http://localhost:3000").strip()
            or "http://localhost:3000",
            session_ttl_hours=int(os.environ.get("CONTENTOS_SESSION_TTL_HOURS", "168")),
            setup_code_ttl_minutes=int(os.environ.get("CONTENTOS_SETUP_CODE_TTL_MINUTES", "15")),
        )


@dataclass(frozen=True)
class SessionUser:
    session_id: str
    user_id: str
    handle: str
    display_name: str
    role: str
    expires_at: datetime


def _hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _slugify_handle(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return (slug or "owner")[:48]


def _format_setup_code() -> str:
    # 64 bits, grouped for typing on a phone; it lasts minutes and works once.
    raw = secrets.token_hex(8).upper()
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}"


class PasskeyService:
    """Manages two-person WebAuthn registration, login, second-device pairing, and sessions."""

    def __init__(self, config: PasskeyConfig | None = None, *, db_url: str | None = None) -> None:
        self.config = config or PasskeyConfig.from_env()
        self._db_url = db_url

    def _connect(self):
        return db.connect(self._db_url)

    def user_count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT count(*) AS cnt FROM auth_users").fetchone()["cnt"])

    def create_setup_code(
        self,
        *,
        purpose: str,
        display_name: str | None = None,
        handle: str | None = None,
        user_id: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Issue a one-time setup code for first user, second user, or adding a second device."""
        current = now or datetime.now(timezone.utc)
        expires_at = current + timedelta(minutes=self.config.setup_code_ttl_minutes)
        code = _format_setup_code()
        code_hash = _hash_secret(code)

        with self._connect() as conn, conn.transaction():
            cnt = int(conn.execute("SELECT count(*) AS cnt FROM auth_users").fetchone()["cnt"])
            if purpose in ("first_user", "second_user") and conn.execute(
                    "SELECT 1 FROM auth_users WHERE handle = %s",
                    (_slugify_handle(handle or display_name or ""),)).fetchone():
                raise AuthError("That name is already taken")
            if purpose == "first_user":
                if cnt > 0:
                    raise AuthError("First user already exists; use invite or add_device instead")
                if not display_name or not display_name.strip():
                    raise AuthError("display_name is required")
                resolved_handle = _slugify_handle(handle or display_name)
                conn.execute(
                    """
                    INSERT INTO auth_setup_codes (code_hash, handle, display_name, purpose, expires_at)
                    VALUES (%s, %s, %s, 'first_user', %s)
                    """,
                    (code_hash, resolved_handle, display_name.strip(), expires_at),
                )
            elif purpose == "second_user":
                if cnt >= MAX_USERS:
                    raise AuthError(f"Maximum of {MAX_USERS} people already registered")
                if cnt == 0:
                    raise AuthError("Create the first user before inviting a second person")
                if not display_name or not display_name.strip():
                    raise AuthError("display_name is required")
                resolved_handle = _slugify_handle(handle or display_name)
                conn.execute(
                    """
                    INSERT INTO auth_setup_codes (code_hash, handle, display_name, purpose, expires_at)
                    VALUES (%s, %s, %s, 'second_user', %s)
                    """,
                    (code_hash, resolved_handle, display_name.strip(), expires_at),
                )
            elif purpose == "add_device":
                if not user_id:
                    raise AuthError("user_id is required to add a second device")
                row = conn.execute(
                    "SELECT id, handle, display_name FROM auth_users WHERE id = %s",
                    (user_id,),
                ).fetchone()
                if row is None:
                    raise AuthError("User not found")
                conn.execute(
                    """
                    INSERT INTO auth_setup_codes (code_hash, user_id, handle, display_name, purpose, expires_at)
                    VALUES (%s, %s, %s, %s, 'add_device', %s)
                    """,
                    (code_hash, row["id"], row["handle"], row["display_name"], expires_at),
                )
            else:
                raise AuthError(f"Unsupported setup code purpose: {purpose}")

        return {
            "code": code,
            "purpose": purpose,
            "expires_at": expires_at.isoformat(),
        }

    def begin_registration(
        self,
        *,
        setup_code: str | None = None,
        current_user: SessionUser | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Return WebAuthn creation options for either a one-time setup code or a signed-in user adding a device."""
        current = now or datetime.now(timezone.utc)
        expires_at = current + timedelta(minutes=self.config.challenge_ttl_minutes)

        with self._connect() as conn, conn.transaction():
            setup_code_hash: str | None = None
            target_user_id: str | None = None
            user_name: str
            user_display_name: str
            exclude: list[PublicKeyCredentialDescriptor] = []

            if setup_code:
                normalized = setup_code.strip().upper()
                setup_code_hash = _hash_secret(normalized)
                sc = conn.execute(
                    """
                    SELECT code_hash, user_id, handle, display_name, purpose, expires_at, used_at
                      FROM auth_setup_codes
                     WHERE code_hash = %s
                    """,
                    (setup_code_hash,),
                ).fetchone()
                if sc is None or sc["used_at"] is not None or sc["expires_at"] <= current:
                    raise AuthError("Invalid or expired setup code")
                if sc["purpose"] in ("first_user", "second_user"):
                    cnt = int(conn.execute("SELECT count(*) AS cnt FROM auth_users").fetchone()["cnt"])
                    if cnt >= MAX_USERS:
                        raise AuthError(f"Maximum of {MAX_USERS} people already registered")
                    user_name = sc["handle"]
                    user_display_name = sc["display_name"]
                else:
                    target_user_id = str(sc["user_id"])
                    user_name = sc["handle"]
                    user_display_name = sc["display_name"]
            elif current_user is not None:
                target_user_id = current_user.user_id
                user_name = current_user.handle
                user_display_name = current_user.display_name
            else:
                raise AuthError("A one-time setup code or active session is required")

            if target_user_id is not None:
                cred_rows = conn.execute(
                    "SELECT credential_id FROM auth_credentials WHERE user_id = %s",
                    (target_user_id,),
                ).fetchall()
                exclude = [
                    PublicKeyCredentialDescriptor(id=bytes(r["credential_id"])) for r in cred_rows
                ]
                webauthn_user_id = target_user_id.encode("utf-8")
            else:
                webauthn_user_id = secrets.token_bytes(16)

            options = webauthn.generate_registration_options(
                rp_id=self.config.rp_id,
                rp_name=self.config.rp_name,
                user_id=webauthn_user_id,
                user_name=user_name,
                user_display_name=user_display_name,
                exclude_credentials=exclude or None,
                authenticator_selection=AuthenticatorSelectionCriteria(
                    resident_key=ResidentKeyRequirement.PREFERRED,
                    user_verification=UserVerificationRequirement.REQUIRED,
                ),
            )

            ch_row = conn.execute(
                """
                INSERT INTO auth_challenges (challenge, purpose, user_id, setup_code_hash, expires_at)
                VALUES (%s, 'register', %s, %s, %s)
                RETURNING id
                """,
                (options.challenge, target_user_id, setup_code_hash, expires_at),
            ).fetchone()
            assert ch_row is not None

        return {
            "challenge_id": str(ch_row["id"]),
            "options": json.loads(webauthn.options_to_json(options)),
        }

    def finish_registration(
        self,
        *,
        challenge_id: str,
        credential: dict[str, Any],
        device_name: str = "",
        expected_origins: list[str] | None = None,
        current_user: SessionUser | None = None,
        now: datetime | None = None,
    ) -> tuple[SessionUser, str]:
        """Verify WebAuthn registration response, persist credential, and issue a session."""
        current = now or datetime.now(timezone.utc)
        origins = expected_origins or [self.config.rp_origin]
        ch = self._spend_challenge(challenge_id, "register", current)
        if ch is None:
            raise AuthError("Registration challenge is invalid, used, or expired")
        # Without a setup code the challenge belongs to the signed-in person who asked for it.
        if ch["setup_code_hash"] is None and (current_user is None or str(ch["user_id"]) != current_user.user_id):
            raise AuthError("Sign in again to add this device")

        with self._connect() as conn, conn.transaction():
            # One registration at a time, so the two-person limit cannot be raced past.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('contentos.auth.register'))")
            try:
                verified = webauthn.verify_registration_response(
                    credential=credential,
                    expected_challenge=bytes(ch["challenge"]),
                    expected_rp_id=self.config.rp_id,
                    expected_origin=origins,
                    require_user_verification=True,
                )
            except Exception as exc:
                raise AuthError(f"Passkey registration failed: {exc}") from exc

            user_id = str(ch["user_id"]) if ch["user_id"] is not None else None
            if ch["setup_code_hash"] is not None:
                sc = conn.execute(
                    """
                    UPDATE auth_setup_codes
                       SET used_at = %s
                     WHERE code_hash = %s AND used_at IS NULL AND expires_at > %s
                    RETURNING user_id, handle, display_name, purpose
                    """,
                    (current, ch["setup_code_hash"], current),
                ).fetchone()
                if sc is None:
                    raise AuthError("Setup code was already used or expired")
                if sc["purpose"] in ("first_user", "second_user"):
                    cnt = int(conn.execute("SELECT count(*) AS cnt FROM auth_users").fetchone()["cnt"])
                    if cnt >= MAX_USERS:
                        raise AuthError(f"Maximum of {MAX_USERS} people already registered")
                    role = "owner" if cnt == 0 else "co_owner"
                    user_row = conn.execute(
                        """
                        INSERT INTO auth_users (handle, display_name, role)
                        VALUES (%s, %s, %s)
                        RETURNING id, handle, display_name, role
                        """,
                        (sc["handle"], sc["display_name"], role),
                    ).fetchone()
                    assert user_row is not None
                    user_id = str(user_row["id"])
                else:
                    user_id = str(sc["user_id"])

            if user_id is None:
                raise AuthError("Unable to resolve user for registration")

            transports = (
                credential.get("response", {}).get("transports")
                if isinstance(credential, dict)
                else None
            ) or []
            conn.execute(
                """
                INSERT INTO auth_credentials (credential_id, user_id, public_key, sign_count, device_name, transports)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    verified.credential_id,
                    user_id,
                    verified.credential_public_key,
                    int(verified.sign_count),
                    device_name.strip()[:80] or "Passkey device",
                    [str(t) for t in transports if isinstance(t, str)],
                ),
            )

            return self._create_session_in_tx(conn, user_id, current)

    def _spend_challenge(self, challenge_id: str, purpose: str, now: datetime) -> dict[str, Any] | None:
        """Mark a challenge used, in its own transaction: a failed attempt must not hand it back."""
        try:
            key = uuid.UUID(challenge_id)
        except ValueError:
            return None
        with self._connect() as conn:
            return conn.execute(
                "UPDATE auth_challenges SET used_at = %s WHERE id = %s AND purpose = %s AND used_at IS NULL "
                "AND expires_at > %s RETURNING id, challenge, user_id, setup_code_hash",
                (now, key, purpose, now)).fetchone()

    def begin_authentication(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Return WebAuthn assertion options for any registered passkey."""
        current = now or datetime.now(timezone.utc)
        expires_at = current + timedelta(minutes=self.config.challenge_ttl_minutes)

        with self._connect() as conn, conn.transaction():
            cred_rows = conn.execute("SELECT credential_id FROM auth_credentials").fetchall()
            if not cred_rows:
                raise AuthError("No passkeys registered yet; complete first-time setup")
            allow = [PublicKeyCredentialDescriptor(id=bytes(r["credential_id"])) for r in cred_rows]
            options = webauthn.generate_authentication_options(
                rp_id=self.config.rp_id,
                allow_credentials=allow,
                user_verification=UserVerificationRequirement.REQUIRED,
            )
            ch_row = conn.execute(
                """
                INSERT INTO auth_challenges (challenge, purpose, expires_at)
                VALUES (%s, 'authenticate', %s)
                RETURNING id
                """,
                (options.challenge, expires_at),
            ).fetchone()
            assert ch_row is not None

        return {
            "challenge_id": str(ch_row["id"]),
            "options": json.loads(webauthn.options_to_json(options)),
        }

    def finish_authentication(
        self,
        *,
        challenge_id: str,
        credential: dict[str, Any],
        expected_origins: list[str] | None = None,
        now: datetime | None = None,
    ) -> tuple[SessionUser, str]:
        """Verify WebAuthn assertion, advance sign_count, and issue a session."""
        current = now or datetime.now(timezone.utc)
        origins = expected_origins or [self.config.rp_origin]

        raw_id = credential.get("rawId") or credential.get("id")
        if not isinstance(raw_id, str) or not raw_id:
            raise AuthError("Missing credential id")
        try:
            cred_id_bytes = base64url_to_bytes(raw_id)
        except ValueError as exc:
            raise AuthError("Unknown passkey credential") from exc
        ch = self._spend_challenge(challenge_id, "authenticate", current)
        if ch is None:
            raise AuthError("Authentication challenge is invalid, used, or expired")

        with self._connect() as conn, conn.transaction():

            cred_row = conn.execute(
                """
                SELECT credential_id, user_id, public_key, sign_count
                  FROM auth_credentials
                 WHERE credential_id = %s
                   FOR UPDATE
                """,
                (cred_id_bytes,),
            ).fetchone()
            if cred_row is None:
                raise AuthError("Unknown passkey credential")

            try:
                verified = webauthn.verify_authentication_response(
                    credential=credential,
                    expected_challenge=bytes(ch["challenge"]),
                    expected_rp_id=self.config.rp_id,
                    expected_origin=origins,
                    credential_public_key=bytes(cred_row["public_key"]),
                    credential_current_sign_count=int(cred_row["sign_count"]),
                    require_user_verification=True,
                )
            except Exception as exc:
                raise AuthError(f"Passkey sign-in failed: {exc}") from exc

            conn.execute(
                """
                UPDATE auth_credentials
                   SET sign_count = %s, last_used_at = %s
                 WHERE credential_id = %s
                """,
                (int(verified.new_sign_count), current, cred_id_bytes),
            )
            return self._create_session_in_tx(conn, str(cred_row["user_id"]), current)

    def _create_session_in_tx(
        self, conn, user_id: str, now: datetime
    ) -> tuple[SessionUser, str]:
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_secret(raw_token)
        expires_at = now + timedelta(hours=self.config.session_ttl_hours)

        user_row = conn.execute(
            "SELECT id, handle, display_name, role FROM auth_users WHERE id = %s",
            (user_id,),
        ).fetchone()
        assert user_row is not None
        sess_row = conn.execute(
            """
            INSERT INTO auth_sessions (token_hash, user_id, expires_at, last_seen_at)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (token_hash, user_id, expires_at, now),
        ).fetchone()
        assert sess_row is not None

        return (
            SessionUser(
                session_id=str(sess_row["id"]),
                user_id=str(user_row["id"]),
                handle=user_row["handle"],
                display_name=user_row["display_name"],
                role=user_row["role"],
                expires_at=expires_at,
            ),
            raw_token,
        )

    def validate_session(
        self, raw_token: str | None, *, now: datetime | None = None
    ) -> SessionUser | None:
        if not raw_token:
            return None
        current = now or datetime.now(timezone.utc)
        token_hash = _hash_secret(raw_token)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT s.id AS session_id, s.expires_at, u.id AS user_id, u.handle, u.display_name, u.role
                  FROM auth_sessions s
                  JOIN auth_users u ON u.id = s.user_id
                 WHERE s.token_hash = %s
                   AND s.revoked_at IS NULL
                   AND s.expires_at > %s
                """,
                (token_hash, current),
            ).fetchone()
            if row is None:
                return None
            return SessionUser(
                session_id=str(row["session_id"]),
                user_id=str(row["user_id"]),
                handle=row["handle"],
                display_name=row["display_name"],
                role=row["role"],
                expires_at=row["expires_at"],
            )

    def revoke_session(self, raw_token: str | None, *, now: datetime | None = None) -> bool:
        if not raw_token:
            return False
        current = now or datetime.now(timezone.utc)
        token_hash = _hash_secret(raw_token)
        with self._connect() as conn, conn.transaction():
            res = conn.execute(
                """
                UPDATE auth_sessions
                   SET revoked_at = %s
                 WHERE token_hash = %s AND revoked_at IS NULL
                """,
                (current, token_hash),
            )
            return res.rowcount > 0

    def list_devices(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT credential_id, device_name, created_at, last_used_at
                  FROM auth_credentials
                 WHERE user_id = %s
                 ORDER BY created_at ASC
                """,
                (user_id,),
            ).fetchall()
            return [
                {
                    "credential_id": bytes_to_base64url(bytes(r["credential_id"])),
                    "device_name": r["device_name"],
                    "created_at": r["created_at"].isoformat(),
                    "last_used_at": r["last_used_at"].isoformat() if r["last_used_at"] else None,
                }
                for r in rows
            ]
