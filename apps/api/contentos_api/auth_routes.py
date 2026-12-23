"""FastAPI router for two-person WebAuthn passkey authentication."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from contentos.auth import MAX_USERS, SESSION_COOKIE, AuthError, PasskeyService


class RegisterOptionsRequest(BaseModel):
    setup_code: str | None = Field(default=None, max_length=64)


class RegisterVerifyRequest(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    credential: dict[str, Any]
    device_name: str = Field(default="", max_length=80)


class LoginVerifyRequest(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    credential: dict[str, Any]


class InviteSecondUserRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    handle: str | None = Field(default=None, max_length=64)


def _allowed_origins(request: Request, configured: str) -> list[str]:
    origins = [configured]
    req_origin = request.headers.get("origin", "").strip()
    if req_origin and req_origin not in origins:
        # Allow exact configured RP origin or same-host origin behind reverse proxy.
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        if host and (req_origin == f"https://{host}" or req_origin == f"http://{host}"):
            origins.append(req_origin)
    return origins


def _set_session_cookie(response: Response, request: Request, raw_token: str, max_age_seconds: int) -> None:
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
        or os.environ.get("CONTENTOS_RP_ORIGIN", "").startswith("https://")
    )
    response.set_cookie(
        key=SESSION_COOKIE,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=max_age_seconds,
        path="/",
    )


def create_auth_router(db_url: str | None = None) -> APIRouter:
    router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

    def _service() -> PasskeyService:
        return PasskeyService(db_url=db_url)

    @router.get("/status")
    def auth_status(request: Request) -> dict[str, Any]:
        svc = _service()
        user_count = svc.user_count()
        sess = svc.validate_session(request.cookies.get(SESSION_COOKIE))
        return {
            "needs_setup": user_count == 0,
            "user_count": user_count,
            "max_users": MAX_USERS,
            "authenticated": sess is not None,
            "user": (
                {
                    "user_id": sess.user_id,
                    "handle": sess.handle,
                    "display_name": sess.display_name,
                    "role": sess.role,
                    "expires_at": sess.expires_at.isoformat(),
                }
                if sess
                else None
            ),
        }

    @router.post("/register/options")
    def register_options(request: Request, body: RegisterOptionsRequest) -> dict[str, Any]:
        svc = _service()
        sess = svc.validate_session(request.cookies.get(SESSION_COOKIE))
        try:
            return svc.begin_registration(setup_code=body.setup_code, current_user=sess)
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/register/verify")
    def register_verify(
        request: Request, response: Response, body: RegisterVerifyRequest
    ) -> dict[str, Any]:
        svc = _service()
        try:
            sess, raw_token = svc.finish_registration(
                challenge_id=body.challenge_id,
                credential=body.credential,
                device_name=body.device_name,
                expected_origins=_allowed_origins(request, svc.config.rp_origin),
            )
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        _set_session_cookie(response, request, raw_token, svc.config.session_ttl_hours * 3600)
        return {
            "authenticated": True,
            "user": {
                "user_id": sess.user_id,
                "handle": sess.handle,
                "display_name": sess.display_name,
                "role": sess.role,
                "expires_at": sess.expires_at.isoformat(),
            },
        }

    @router.post("/login/options")
    def login_options() -> dict[str, Any]:
        svc = _service()
        try:
            return svc.begin_authentication()
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/login/verify")
    def login_verify(
        request: Request, response: Response, body: LoginVerifyRequest
    ) -> dict[str, Any]:
        svc = _service()
        try:
            sess, raw_token = svc.finish_authentication(
                challenge_id=body.challenge_id,
                credential=body.credential,
                expected_origins=_allowed_origins(request, svc.config.rp_origin),
            )
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

        _set_session_cookie(response, request, raw_token, svc.config.session_ttl_hours * 3600)
        return {
            "authenticated": True,
            "user": {
                "user_id": sess.user_id,
                "handle": sess.handle,
                "display_name": sess.display_name,
                "role": sess.role,
                "expires_at": sess.expires_at.isoformat(),
            },
        }

    @router.post("/logout")
    def logout(request: Request, response: Response) -> dict[str, Any]:
        svc = _service()
        revoked = svc.revoke_session(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True, "revoked": revoked}

    @router.get("/me")
    def me(request: Request) -> dict[str, Any]:
        sess = getattr(request.state, "session_user", None)
        if sess is None:
            return {
                "authenticated": True,
                "auth_type": "cli_token",
                "user": None,
                "devices": [],
            }
        svc = _service()
        return {
            "authenticated": True,
            "auth_type": "passkey",
            "user": {
                "user_id": sess.user_id,
                "handle": sess.handle,
                "display_name": sess.display_name,
                "role": sess.role,
                "expires_at": sess.expires_at.isoformat(),
            },
            "devices": svc.list_devices(sess.user_id),
        }

    @router.post("/devices/code")
    def create_add_device_code(request: Request) -> dict[str, Any]:
        sess = getattr(request.state, "session_user", None)
        if sess is None:
            raise HTTPException(
                status_code=400, detail="Sign in with a passkey session to pair another device"
            )
        svc = _service()
        try:
            return svc.create_setup_code(purpose="add_device", user_id=sess.user_id)
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/invite")
    def invite_second_user(body: InviteSecondUserRequest) -> dict[str, Any]:
        svc = _service()
        try:
            return svc.create_setup_code(
                purpose="second_user",
                display_name=body.display_name,
                handle=body.handle,
            )
        except AuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
