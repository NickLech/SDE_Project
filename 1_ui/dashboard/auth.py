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
  /* Same canvas, card and radius as the dashboard (see assets/dashboard.css). */
  *{box-sizing:border-box}
  html{background:#eef1f6}
  body{margin:0;min-height:100vh;display:grid;place-items:center;padding:1rem;color:#212529;
       font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
       background:radial-gradient(1200px 500px at 8% -10%,#dbe8ff 0,transparent 60%),radial-gradient(900px 500px at 100% 0,#d9f4f1 0,transparent 55%)}
  .card{position:relative;overflow:hidden;width:min(100%,400px);padding:1.75rem;border:1px solid #f6e3b8;border-radius:1rem;
        background:linear-gradient(180deg,#fffaef 0,#fff 60%);box-shadow:0 1px 3px rgba(0,0,0,.05),0 10px 24px -12px rgba(0,0,0,.12)}
  .card::before{content:"";position:absolute;top:-110px;right:-110px;width:300px;height:300px;border-radius:50%;pointer-events:none;
        background:radial-gradient(closest-side,rgba(255,214,102,.70),rgba(255,196,70,.28) 45%,transparent 72%);animation:breathe 6s ease-in-out infinite}
  @keyframes breathe{50%{transform:scale(1.08);opacity:.8}}
  .card>*{position:relative}
  h1{margin:0;font-size:1.35rem;font-weight:700;line-height:1.3;font-style:italic}
  .sub{margin:.25rem 0 1.5rem;font-size:.875rem;color:#868e96}
  .hint{margin:0 0 1rem;font-size:.9rem;color:#495057}
  .btn{display:flex;align-items:center;justify-content:center;gap:.6rem;width:100%;padding:.65rem 1rem;border:1px solid #dee2e6;border-radius:1rem;
       background:#fff;color:#212529;font:inherit;font-size:.95rem;font-weight:500;text-decoration:none;cursor:pointer;transition:background .15s,transform .15s}
  .btn:hover{background:#f8f9fa;transform:translateY(-1px)}
  .error{margin:0 0 1rem;padding:.6rem .8rem;border:1px solid #ffc9c9;border-radius:.75rem;background:#fff5f5;color:#c92a2a;font-size:.85rem}
  form{margin-top:1.5rem;padding-top:1.25rem;border-top:1px dashed #e9ecef}
  small{display:block;margin-bottom:.5rem;color:#adb5bd;font-size:.75rem}
  input{width:100%;padding:.6rem .8rem;margin-bottom:.6rem;border:1px solid #dee2e6;border-radius:.75rem;font:inherit;font-size:.9rem}
  input:focus{outline:2px solid #a5d8ff;border-color:#74c0fc}
  @media (prefers-reduced-motion:reduce){.card::before{animation:none}.btn{transition:none}}
</style></head><body>
<main class="card">
  <h1>"Conversational Control of a Service Oriented IoT Field"</h1>
  <div class="sub">Service Design &amp; Engineering @UniTN</div>
  $error
  <p class="hint">Sign in to see the field and its irrigation.</p>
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
