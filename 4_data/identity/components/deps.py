"""Identity-side auth dependencies. Unlike common.auth they also hit the DB, so a
deactivated user or a revoked token loses access immediately, and the role is the
one in the DB, not the one frozen in the token."""
from fastapi import Depends, HTTPException

from common.auth import get_principal
from common.tokens import RANK
from components.db import get_db


def current_user(principal=Depends(get_principal), db=Depends(get_db, scope="function")):
    if principal["role"] == "service":
        raise HTTPException(403, "user token required")
    if db.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (principal["jti"],)).fetchone():
        raise HTTPException(401, "token revoked")
    row = db.execute("SELECT * FROM users WHERE id = ?", (principal["sub"],)).fetchone()
    if row is None or not row["active"]:
        raise HTTPException(401, "user not found or inactive")
    return {"row": row, "jti": principal["jti"], "exp": principal["exp"]}


def user_role(min_role):
    def dependency(ctx=Depends(current_user)):
        if RANK[ctx["row"]["role"]] < RANK[min_role]:
            raise HTTPException(403, f"requires role {min_role}")
        return ctx
    return dependency
