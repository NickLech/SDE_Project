"""FastAPI dependencies on top of common.tokens.

    Depends(require_role("operator"))   a user with at least that role (admin > operator > viewer)
    Depends(require_service)            an internal service token
"""
import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer

from common.tokens import COOKIE_NAME, RANK, decode_token, token_from


# Only declares the scheme, so the Swagger UI (/docs) shows an "Authorize" button;
# the token is still read by token_from() below (Bearer header, then session cookie).
bearer = HTTPBearer(auto_error=False, description="User or service JWT")


def get_principal(request: Request, _=Depends(bearer)):
    token = token_from(request.headers.get("authorization"), request.cookies.get(COOKIE_NAME))
    if not token:
        raise HTTPException(401, "missing token")
    try:
        return decode_token(token)
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token")


def require_role(min_role):
    def dependency(principal=Depends(get_principal)):
        if RANK.get(principal["role"], 0) < RANK[min_role]:
            raise HTTPException(403, f"requires role {min_role}")
        return principal
    return dependency


def require_service(principal=Depends(get_principal)):
    if principal["role"] != "service":
        raise HTTPException(403, "service token required")
    return principal
