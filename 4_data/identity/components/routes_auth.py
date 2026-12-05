import datetime as dt

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from common.auth import require_service
from common.tokens import COOKIE_NAME, create_token, decode_token
from components import config
from components.db import get_db, log_event, now_iso
from components.deps import current_user

router = APIRouter(prefix="/auth", tags=["auth"])

oauth = OAuth()
if config.GOOGLE_CLIENT_ID:
    oauth.register(
        name="google",
        client_id=config.GOOGLE_CLIENT_ID,
        client_secret=config.GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )


def _safe_next(value):
    # Only a path on the dashboard: blocks open redirects such as //evil.com or https://evil.com.
    return value if value and value.startswith("/") and not value.startswith("//") else "/"


def _login_response(db, user, nxt):
    token = create_token(user["id"], user["role"], config.JWT_TTL_S, email=user["email"])
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), user["id"]))
    log_event(db, "login_ok", user["id"], user["email"])
    response = RedirectResponse(config.DASHBOARD_URL + nxt, status_code=302)
    response.set_cookie(COOKIE_NAME, token, max_age=config.JWT_TTL_S, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE, path="/")
    return response


@router.get("/login")
async def login(request: Request, next: str = "/"):
    if not config.GOOGLE_CLIENT_ID:
        raise HTTPException(503, "Google login is not configured")
    request.session["next"] = _safe_next(next)
    return await oauth.google.authorize_redirect(request, config.OAUTH_REDIRECT_URI)


def _denied(db, reason, error, user_id=None, email=None):
    """Back to the dashboard login screen with a message (returning, not raising, lets get_db commit the log)."""
    log_event(db, "login_denied", user_id, email, reason)
    return RedirectResponse(f"{config.DASHBOARD_URL}/login?error={error}", status_code=302)


@router.get("/callback")
async def callback(request: Request, db=Depends(get_db, scope="function")):
    if not config.GOOGLE_CLIENT_ID:
        raise HTTPException(503, "Google login is not configured")
    try:
        token = await oauth.google.authorize_access_token(request)   # checks state, nonce and ID token signature
    except Exception:
        return RedirectResponse(f"{config.DASHBOARD_URL}/login?error=failed", status_code=302)
    info = token.get("userinfo") or {}
    email, sub = (info.get("email") or "").lower(), info.get("sub")
    if not email or not sub or not info.get("email_verified"):
        return _denied(db, "email not verified", "unverified", email=email or None)

    user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if user is None or not user["active"]:
        return _denied(db, "not in allowlist or inactive", "not_allowed", user["id"] if user else None, email)
    if user["google_sub"] is None:
        db.execute("UPDATE users SET google_sub = ?, display_name = COALESCE(display_name, ?) WHERE id = ?",
                   (sub, info.get("name"), user["id"]))
    elif user["google_sub"] != sub:
        return _denied(db, "google sub mismatch", "not_allowed", user["id"], email)
    return _login_response(db, user, _safe_next(request.session.pop("next", "/")))


class DevLogin(BaseModel):
    email: str


@router.post("/dev-login")
def dev_login(body: DevLogin, db=Depends(get_db, scope="function")):
    """Testing only (DEV_LOGIN=1): log in as an allowlisted email without Google."""
    if not config.DEV_LOGIN:
        raise HTTPException(404, "not found")
    user = db.execute("SELECT * FROM users WHERE email = ?", (body.email.strip().lower(),)).fetchone()
    if user is None or not user["active"]:
        raise HTTPException(403, "this account is not allowed to access the system")
    token = create_token(user["id"], user["role"], config.JWT_TTL_S, email=user["email"])
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso(), user["id"]))
    log_event(db, "login_ok", user["id"], user["email"], "dev-login")
    return {"token": token}


@router.post("/logout")
def logout(ctx=Depends(current_user), db=Depends(get_db, scope="function")):
    expires = dt.datetime.fromtimestamp(ctx["exp"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("INSERT OR IGNORE INTO revoked_tokens (jti, expires_at) VALUES (?, ?)", (ctx["jti"], expires))
    db.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now_iso(),))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


class VerifyBody(BaseModel):
    token: str


@router.post("/token/verify")
def verify(body: VerifyBody, _=Depends(require_service), db=Depends(get_db, scope="function")):
    try:
        claims = decode_token(body.token)
    except Exception:
        return {"valid": False}
    if db.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (claims["jti"],)).fetchone():
        return {"valid": False}
    if claims["role"] == "service":
        return {"valid": True, "service": claims["sub"]}
    row = db.execute("SELECT * FROM users WHERE id = ?", (claims["sub"],)).fetchone()
    if row is None or not row["active"]:
        return {"valid": False}
    return {"valid": True, "user": {"id": row["id"], "email": row["email"], "role": row["role"]}}
