"""JWT creation and verification, with no web-framework dependency (used by FastAPI services and by Dash/Flask).

User token claims:    sub (user id), email, role (viewer|operator|admin), jti, iat, exp
Service token claims: sub (service name), role = "service", jti, iat, exp

Mint a service token:  JWT_SECRET=... python -m common.tokens NAME [DAYS]
"""
import os
import sys
import time
import uuid

import jwt

ALGORITHM = "HS256"
COOKIE_NAME = "session"
RANK = {"viewer": 1, "operator": 2, "admin": 3}


def secret():
    value = os.environ.get("JWT_SECRET", "")
    if len(value) < 16:
        raise RuntimeError("JWT_SECRET must be set (at least 16 characters)")
    return value


def create_token(sub, role, ttl_s, **claims):
    now = int(time.time())
    payload = {"sub": str(sub), "role": role, "jti": uuid.uuid4().hex, "iat": now, "exp": now + int(ttl_s), **claims}
    return jwt.encode(payload, secret(), algorithm=ALGORITHM)


def decode_token(token):
    """Returns the claims, or raises jwt.PyJWTError (expired, bad signature, malformed)."""
    return jwt.decode(token, secret(), algorithms=[ALGORITHM], options={"require": ["exp", "sub", "role", "jti"]})


def token_from(authorization, cookie):
    """Bearer header first (services, MCP clients), then the session cookie (browsers)."""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return cookie


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 365
    print(create_token(sys.argv[1], "service", days * 86400))
