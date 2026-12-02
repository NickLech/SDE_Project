"""Login gate for the dashboard.

Every request needs a valid token (the `session` cookie set by identity, or an
`Authorization: Bearer` header for MCP clients), except the paths in OPEN_PATHS.
That covers the Dash pages, all callbacks and the MCP endpoint (/_mcp).

  browser, not logged in   -> redirected to /login (Google button)
  callbacks, MCP, others   -> 401 JSON

The token is verified locally (shared JWT_SECRET), so a deactivated user keeps
access until the token expires (JWT_TTL_S, 1 h by default).
"""
import html
import json
import logging
import os
import urllib.error
import urllib.request
from string import Template

import jwt
from flask import jsonify, redirect, request

from common.tokens import COOKIE_NAME, RANK, decode_token, secret, token_from

log = logging.getLogger("dashboard.auth")

IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")                  # server to server
IDENTITY_PUBLIC_URL = os.environ.get("IDENTITY_PUBLIC_URL", "http://localhost:5200").rstrip("/")    # as seen by the browser
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
COOKIE_MAX_AGE = int(os.environ.get("JWT_TTL_S", "3600"))
DEV_LOGIN = os.environ.get("DEV_LOGIN", "0") == "1"     # testing only: login by email, no Google

OPEN_PATHS = {"/login", "/dev-login", "/logout", "/health"}
MESSAGES = {
    "not_allowed": "This account is not allowed to access the system. Ask an administrator to add it.",
    "unverified": "Your Google email is not verified.",
    "failed": "Google sign-in failed. Please try again.",
}

PAGE = Template("""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in</title>
<style>
  *{box-sizing:border-box}
  body{margin:0;min-height:100vh;display:grid;place-items:center;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#1f2937;
       background:radial-gradient(1200px 500px at 8% -10%,#dbe8ff 0,transparent 60%),radial-gradient(900px 500px at 100% 0,#d9f4f1 0,transparent 55%),#eef1f6}
  main{width:min(92vw,380px);background:#fff;border:1px solid #e5e7eb;border-radius:1rem;padding:2rem;box-shadow:0 14px 34px -18px rgba(37,99,235,.35)}
  h1{font-size:1.2rem;margin:0 0 .25rem} p{margin:0 0 1.25rem;color:#6b7280;font-size:.9rem}
  .btn{display:flex;align-items:center;justify-content:center;gap:.6rem;width:100%;padding:.7rem 1rem;border:1px solid #d1d5db;border-radius:999px;
       background:#fff;color:#1f2937;font:inherit;font-weight:500;text-decoration:none;cursor:pointer}
  .btn:hover{background:#f9fafb}
  .error{margin:0 0 1rem;padding:.6rem .8rem;border-radius:.6rem;background:#fef2f2;color:#b91c1c;font-size:.85rem}
  form{margin-top:1.25rem;padding-top:1.25rem;border-top:1px dashed #e5e7eb}
  input{width:100%;padding:.6rem .8rem;margin-bottom:.6rem;border:1px solid #d1d5db;border-radius:.6rem;font:inherit}
  small{display:block;margin-bottom:.5rem;color:#9ca3af}
</style></head><body><main>
  <h1>Control of the IoT Field</h1>
  <p>Sign in to see the field and its irrigation.</p>
  $error
  <a class="btn" href="$google_url">
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
      <path fill="#4285F4" d="M17.64 9.2c0-.637-.057-1.251-.164-1.84H9v3.481h4.844a4.14 4.14 0 0 1-1.796 2.716v2.259h2.908c1.702-1.567 2.684-3.875 2.684-6.615z"/>
      <path fill="#34A853" d="M9 18c2.43 0 4.467-.806 5.956-2.18l-2.908-2.259c-.806.54-1.837.86-3.048.86-2.344 0-4.328-1.584-5.036-3.711H.957v2.332A8.997 8.997 0 0 0 9 18z"/>
      <path fill="#FBBC05" d="M3.964 10.71A5.41 5.41 0 0 1 3.682 9c0-.593.102-1.17.282-1.71V4.958H.957A8.996 8.996 0 0 0 0 9c0 1.452.348 2.827.957 4.042l3.007-2.332z"/>
      <path fill="#EA4335" d="M9 3.58c1.321 0 2.508.454 3.44 1.345l2.582-2.58C13.463.891 11.426 0 9 0A8.997 8.997 0 0 0 .957 4.958L3.964 7.29C4.672 5.163 6.656 3.58 9 3.58z"/>
    </svg>Sign in with Google
  </a>
  $dev_form
</main></body></html>""")

DEV_FORM = """<form method="post" action="/dev-login">
    <small>Test login (DEV_LOGIN=1), no Google</small>
    <input type="email" name="email" placeholder="allowed email" required>
    <button class="btn" type="submit">Sign in</button>
  </form>"""


def claims():
    """Claims of a valid user token on this request, else None."""
    token = token_from(request.headers.get("Authorization"), request.cookies.get(COOKIE_NAME))
    if not token:
        return None
    try:
        data = decode_token(token)
    except jwt.PyJWTError:
        return None
    return data if data["role"] in RANK else None     # service tokens do not open the dashboard


def _set_session(response, token):
    response.set_cookie(COOKIE_NAME, token, max_age=COOKIE_MAX_AGE, httponly=True, samesite="lax",
                        secure=COOKIE_SECURE, path="/")
    return response


def _identity(path, body, token=None):
    """POST to the identity service, returns the decoded JSON or None on any failure."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(IDENTITY_URL + path, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return json.loads(resp.read())
    except (urllib.error.URLError, ValueError, OSError) as exc:
        log.warning("identity call %s failed: %s", path, exc)
        return None


def install(server):
    """Registers the gate and the /login, /dev-login and /logout routes on the Flask server behind Dash."""
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing

    @server.before_request
    def gate():
        if request.path in OPEN_PATHS or claims():
            return None
        if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
            return redirect("/login")
        return jsonify(error="authentication required"), 401

    @server.get("/login")
    def login():
        if claims():
            return redirect("/")
        message = MESSAGES.get(request.args.get("error", ""))
        error = f'<div class="error">{html.escape(message)}</div>' if message else ""
        return PAGE.substitute(error=error, google_url=html.escape(f"{IDENTITY_PUBLIC_URL}/auth/login?next=/"),
                               dev_form=DEV_FORM if DEV_LOGIN else "")

    @server.post("/dev-login")
    def dev_login():
        if not DEV_LOGIN:
            return jsonify(error="not found"), 404
        data = _identity("/auth/dev-login", {"email": request.form.get("email", "")})
        if not data or "token" not in data:
            return redirect("/login?error=not_allowed")
        return _set_session(redirect("/"), data["token"])

    @server.get("/logout")
    def logout():
        token = token_from(request.headers.get("Authorization"), request.cookies.get(COOKIE_NAME))
        if token:
            _identity("/auth/logout", {}, token)     # revokes the token; the cookie is cleared either way
        response = redirect("/login")
        response.delete_cookie(COOKIE_NAME, path="/")
        return response
