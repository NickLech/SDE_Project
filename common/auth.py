"""FastAPI dependencies on top of common.tokens.

    Depends(user_token)        the caller's raw token, to forward to a lower service
    Depends(get_principal)     the claims of a valid user or service token
    Depends(require_service)   an internal service token
"""
import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer

from common.tokens import COOKIE_NAME, decode_token, token_from


# Only declares the scheme, so the Swagger UI (/docs) shows an "Authorize" button;
# the token is still read by token_from() below (Bearer header, then session cookie).
bearer = HTTPBearer(auto_error=False, description="User or service JWT")


def user_token(request: Request, _=Depends(bearer)):
    token = token_from(request.headers.get("authorization"), request.cookies.get(COOKIE_NAME))
    if not token:
        raise HTTPException(401, "missing token")
    return token


def get_principal(token=Depends(user_token)):
    try:
        return decode_token(token)
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid or expired token")


def require_service(principal=Depends(get_principal)):
    if principal["role"] != "service":
        raise HTTPException(403, "service token required")
    return principal
