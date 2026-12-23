"""Server-rendered labelling page. No passkeys yet, so access is loopback-only or by a shared token."""
from __future__ import annotations

import hmac
import os
from html import escape
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

from contentos import db
from contentos.auth import SESSION_COOKIE, PasskeyService
from contentos.quality import gold
from contentos.signing import usable
from contentos_api.auth_routes import create_auth_router
from contentos_api.gemini_routes import create_gemini_router
from contentos_api.intake_routes import create_intake_router
from contentos_api.phone_routes import create_phone_api_router, mount_telegram_from_env
from contentos_api.rate_limit import AuthRateLimiter

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
COOKIE = "label_token"
auth_rate_limiter = AuthRateLimiter()

# Public WebAuthn handshake endpoints (they establish or clear a passkey session).
PUBLIC_API_PATHS = frozenset(
    {
        "/api/v1/auth/status",
        "/api/v1/auth/register/options",
        "/api/v1/auth/register/verify",
        "/api/v1/auth/login/options",
        "/api/v1/auth/login/verify",
        "/api/v1/auth/logout",
        "/api/v1/media/signed",  # Self-authenticated via short-lived HMAC signature + expiry.
    }
)

app = FastAPI(title="ContentOS", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(create_auth_router())
app.include_router(create_intake_router())
app.include_router(create_gemini_router())
app.include_router(create_phone_api_router())
mount_telegram_from_env(app)


def _extract_cli_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-token", "").strip()


def _cross_site(request: Request) -> bool:
    """Spec 10.4. Browsers name the origin of every state-changing request, and only ours may send one.
    A request without an Origin is a script's; it must not be able to spend a browser's cookie.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return SESSION_COOKIE in request.cookies
    ours = os.environ.get("CONTENTOS_RP_ORIGIN", "").strip() or "http://localhost:3000"
    return origin.rstrip("/") != ours.rstrip("/")


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path in ("/healthz", "/health"):
        return await call_next(request)
    # Telegram webhooks authenticate via X-Telegram-Bot-Api-Secret-Token + chat allowlist in the router.
    if path == "/webhooks/telegram" or path.startswith("/webhooks/telegram/"):
        return await call_next(request)
    if path.startswith("/api/v1/"):
        allowed, retry_after = auth_rate_limiter.check(request)
        if not allowed:
            return JSONResponse(
                {"detail": "Too many authentication attempts; try again shortly"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and _cross_site(request):
            return JSONResponse({"detail": "cross-site request refused"}, 403)
        if path in PUBLIC_API_PATHS:
            return await call_next(request)

        # 1. Passkey session cookie (primary auth for browser / phone).
        session_token = request.cookies.get(SESSION_COOKIE, "")
        if session_token:
            try:
                sess = PasskeyService().validate_session(session_token)
            except Exception:
                sess = None
            if sess is not None:
                request.state.session_user = sess
                request.state.actor = sess.handle
                return await call_next(request)

        # 2. Bearer / X-API-Token for command-line use only (never cookie, no loopback bypass).
        # LABEL_TOKEN is not accepted: it travels in links, and this one can invite a second person.
        cli_secret = (os.environ.get("CONTENTOS_CLI_TOKEN") or os.environ.get("CONTENTOS_API_TOKEN") or "").strip()
        bearer = _extract_cli_token(request)
        if usable(cli_secret) and bearer and hmac.compare_digest(bearer.encode(), cli_secret.encode()):
            request.state.session_user = None
            request.state.actor = "cli"
            return await call_next(request)

        return JSONResponse({"detail": "Passkey sign-in required"}, 401)
    token = os.environ.get("LABEL_TOKEN")
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("cross-site request refused", 403)
    if not token:
        client = request.client.host if request.client else ""
        # The Host check stops a web page from reaching us through DNS rebinding.
        if client not in LOOPBACK or request.url.hostname not in LOOPBACK:
            return PlainTextResponse("set LABEL_TOKEN to use this page from another device", 403)
        return await call_next(request)
    given = request.query_params.get("token")
    if given and hmac.compare_digest(given.encode(), token.encode()):
        response = RedirectResponse(request.url.path, 303)
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure, max_age=30 * 86400)
        return response
    if not hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), token.encode()):
        return PlainTextResponse("open the link that includes ?token=", 403)
    return await call_next(request)


CSS = """
*{box-sizing:border-box}
body{margin:0;font:16px/1.5 system-ui,-apple-system,sans-serif;background:#0f1216;color:#eef0f3}
main{max-width:560px;margin:0 auto;padding:16px 16px 190px}
a{color:#8cc8ff}
header{display:flex;justify-content:space-between;align-items:center;gap:12px;min-height:44px}
header a{display:inline-flex;align-items:center;min-height:44px}
h1{font-size:20px;margin:8px 0}
.muted{color:#9aa5b1;font-size:14px}
.card{background:#1a2028;border:1px solid #2a323d;border-radius:14px;padding:16px;margin:12px 0;overflow-wrap:anywhere}
.text{white-space:pre-wrap;font-size:18px}
img,audio{width:100%;display:block;border-radius:8px}
.phone{width:168px;margin-top:6px}
.list a{display:flex;justify-content:space-between;gap:12px;min-height:56px;align-items:center;text-decoration:none;color:inherit}
progress{width:100%;height:6px}
.bar{position:fixed;left:0;right:0;bottom:0;background:#0f1216ee;border-top:1px solid #2a323d;
  padding:12px 16px calc(12px + env(safe-area-inset-bottom))}
.bar>div{max-width:528px;margin:0 auto}
.row{display:flex;gap:12px;margin-top:10px}
input{width:100%;min-height:44px;border-radius:10px;border:1px solid #2a323d;background:#1a2028;color:inherit;
  padding:8px 12px;font-size:16px}
button{flex:1;min-height:60px;border:0;border-radius:14px;font-size:20px;font-weight:700;color:#fff}
.good{background:#1f7a46}.bad{background:#a8332e}
.badge{display:inline-block;border:1px solid #c9921f;color:#f1c35b;border-radius:999px;padding:0 10px;font-size:13px}
"""


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1,viewport-fit=cover'>"
        f"<title>{escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>",
        headers={"Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'",
                 "Referrer-Policy": "same-origin", "Cache-Control": "no-store"})


def _kind(kind: str):
    if kind not in gold.KINDS:
        raise HTTPException(404)
    return gold.KINDS[kind]


@app.get("/healthz")
def healthz():
    try:
        with db.connect(connect_timeout=3) as conn:
            conn.execute("SELECT 1")
    except Exception:
        return JSONResponse({"ok": False}, 503)
    return {"ok": True}


@app.get("/")
def root():
    return RedirectResponse("/label")


@app.get("/label")
def index():
    rows = []
    with db.connect() as conn:
        for kind, (name, _, _) in gold.KINDS.items():
            keys = {e.object_key for e in gold.examples(kind)}
            done = len(keys & gold.labels(conn, kind).keys())
            status = f"{done} of {len(keys)} labelled" if keys else "no examples yet"
            rows.append(f"<a class=card href='/label/{kind}'><strong>{escape(name)}</strong>"
                        f"<span class=muted>{status}</span></a>")
    return page("Label examples", "<h1>Label examples</h1><p class=muted>Your good or bad calls test each quality "
                "check. About 60 per check is enough.</p><div class=list>" + "".join(rows) + "</div>")


def _media(example: gold.Example) -> str:
    url = f"/example/{example.kind}/{quote(example.path.name)}"
    meta = example.meta
    if example.kind == "voice":
        script = f"<p class=text>{escape(meta['transcript'])}</p>" if meta.get("transcript") else ""
        return f"<audio controls preload=metadata src='{url}'></audio>{script}"
    if example.kind == "packaging":
        return (f"<img src='{url}' alt='Thumbnail'><p class=text><strong>{escape(meta.get('title', ''))}</strong></p>"
                f"<p class=muted>Phone size</p><img class=phone src='{url}' alt='Thumbnail at phone size'>")
    return f"<div class=text>{escape(example.path.read_text())}</div>"


@app.get("/label/{kind}", response_class=HTMLResponse)
def label_page(kind: str, key: str | None = None):
    name, question, _ = _kind(kind)
    found = gold.examples(kind)
    with db.connect() as conn:
        labelled = gold.labels(conn, kind)
    done = sum(e.object_key in labelled for e in found)
    if key:
        current = next((e for e in found if e.object_key == key), None)
        if current is None:
            raise HTTPException(404)
    else:
        current = next((e for e in found if e.object_key not in labelled), None)
    present = {e.object_key for e in found}
    previous = [k for k in labelled if k in present]
    last = max(previous, key=lambda k: labelled[k]["created_at"], default=None)
    back = f"<a href='/label/{kind}?key={quote(last)}'>Change last</a>" if last and not key else ""
    head = (f"<header><a href='/label'>&larr; All checks</a>{back}</header><h1>{escape(name)}</h1>"
            f"<progress max={max(len(found), 1)} value={done}></progress>"
            f"<p class=muted>{done} of {len(found)} labelled</p>")
    if current is None:
        message = "All done for now." if found else "No examples to label yet."
        return page(name, head + f"<div class=card>{message}</div>")
    row = labelled.get(current.object_key)
    badge = "<p><span class=badge>Synthetic test fixture: does not count</span></p>" if current.synthetic else ""
    was = f"<p class=muted>You marked this {'good' if row['is_good'] else 'bad'}.</p>" if row else ""
    reason = escape(row["reason"] or "") if row else ""
    form = (f"<form class=bar method=post action='/label/{kind}'><div><strong>{escape(question)}</strong>"
            f"<input type=hidden name=key value='{escape(current.object_key)}'>"
            f"<input type=hidden name=sha value='{current.sha256()}'>"
            f"<input name=reason maxlength=300 placeholder='Why? (optional)' value='{reason}' autocomplete=off "
            "aria-label='Reason'><div class=row>"
            "<button class=bad name=verdict value=bad>Bad</button>"
            "<button class=good name=verdict value=good>Good</button></div></div></form>")
    return page(name, head + badge + f"<div class=card>{_media(current)}</div>" + was + form)


@app.post("/label/{kind}")
def label_save(kind: str, key: str = Form(), sha: str = Form(), verdict: str = Form(),
               reason: str = Form("", max_length=300)):
    _kind(kind)
    example = next((e for e in gold.examples(kind) if e.object_key == key), None)
    if example is None or verdict not in ("good", "bad"):
        raise HTTPException(400)
    if example.sha256() != sha:
        raise HTTPException(409, "the example changed since the page was shown; reload")
    with db.connect() as conn:
        gold.save_label(conn, example, verdict == "good", os.environ.get("LABELLER", "owner"), reason.strip())
    return RedirectResponse(f"/label/{kind}", 303)


@app.get("/example/{kind}/{name}")
def example_file(kind: str, name: str):
    _kind(kind)
    example = next((e for e in gold.examples(kind) if e.path.name == name), None)
    if example is None:
        raise HTTPException(404)
    return FileResponse(example.path)
