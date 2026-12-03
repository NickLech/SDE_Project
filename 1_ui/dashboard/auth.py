import json
import logging
import os
import urllib.error
import urllib.request

import jwt
from flask import jsonify, redirect, request

from common.tokens import COOKIE_NAME, RANK, decode_token, secret, token_from

log = logging.getLogger("dashboard.auth")

IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")                  # server to server
IDENTITY_PUBLIC_URL = os.environ.get("IDENTITY_PUBLIC_URL", "http://localhost:5200").rstrip("/")    # as seen by the browser
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
COOKIE_MAX_AGE = int(os.environ.get("JWT_TTL_S", "3600"))
DEV_LOGIN = os.environ.get("DEV_LOGIN", "0") == "1"     # testing only: login by email, no Google

GOOGLE_LOGIN_URL = f"{IDENTITY_PUBLIC_URL}/auth/login?next=/"

OPEN_PATHS = {"/login", "/dev-login", "/logout", "/health", "/_dash-layout", "/_dash-dependencies", "/_favicon.ico", "/_reload-hash"} # valid URLs
OPEN_PREFIXES = ("/assets/", "/_dash-component-suites/")     # static JS, CSS and images
MESSAGES = {    # ?error=... set by identity, shown by show_login_error() in callbacks.py
    "not_allowed": "This account is not allowed to access the system. Ask an administrator to add it.",
    "unverified": "Your Google email is not verified.",
    "failed": "Google sign-in failed. Please try again.",
}


def claims():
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
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing

    @server.before_request
    def gate():
        if request.path == "/login":        # served by Dash; already signed in -> dashboard
            return redirect("/") if claims() else None
        if request.path in OPEN_PATHS or request.path.startswith(OPEN_PREFIXES) or claims():
            return None
        if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
            return redirect("/login")
        return jsonify(error="authentication required"), 401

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
