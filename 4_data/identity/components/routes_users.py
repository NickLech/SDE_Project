import re
import sqlite3
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from common.service import example
from components.db import DB, active_admins_except, log_event, user_out
from components.deps import current_user, user_role
from components.examples import ADMIN, USER

router = APIRouter(tags=["users"])
Role = Literal["admin", "operator", "viewer"]
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class NewUser(BaseModel):
    email: str = Field(examples=["anna.rossi@example.com"])
    role: Role = Field("viewer", examples=["operator"])
    display_name: Optional[str] = Field(None, examples=["Anna Rossi"])

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not EMAIL.match(v):
            raise ValueError("invalid email")
        return v


class UserPatch(BaseModel):
    role: Optional[Role] = Field(None, examples=["operator"])
    active: Optional[bool] = Field(None, examples=[True])
    display_name: Optional[str] = Field(None, examples=["Anna Rossi"])


def _get(db, user_id):
    row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "user not found")
    return row


@router.get("/users/me", summary="Current user", responses=example(USER))
def me(ctx=Depends(current_user)):
    """The caller's account and current role. Services call it to check who is making a request."""
    return user_out(ctx["row"])


@router.get("/users", summary="List users", responses=example([ADMIN, USER]))
def list_users(role: Optional[Role] = None, active: Optional[bool] = None,
               _=Depends(user_role("admin")), db=DB):
    """All users, optionally only one role or only active ones (admin)."""
    sql, args = "SELECT * FROM users WHERE 1=1", []
    if role:
        sql += " AND role = ?"
        args.append(role)
    if active is not None:
        sql += " AND active = ?"
        args.append(int(active))
    return [user_out(r) for r in db.execute(sql + " ORDER BY id", args)]


@router.post("/users", summary="Add a user", status_code=201,
             responses=example(USER | {"last_login_at": None, "telegram_linked": False}, 201))
def create_user(body: NewUser, ctx=Depends(user_role("admin")), db=DB):
    """Allows a new Google account to sign in, with a role (admin)."""
    try:
        cur = db.execute("INSERT INTO users (email, role, display_name) VALUES (?, ?, ?)",
                         (body.email, body.role, body.display_name))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "email already exists")
    log_event(db, "user_created", cur.lastrowid, body.email, f"role={body.role} by={ctx['row']['email']}")
    return user_out(_get(db, cur.lastrowid))


@router.get("/users/{user_id}", summary="Get a user", responses=example(USER))
def get_user(user_id: int, _=Depends(user_role("admin")), db=DB):
    """One user's account (admin)."""
    return user_out(_get(db, user_id))


@router.patch("/users/{user_id}", summary="Change a user", responses=example(USER))
def patch_user(user_id: int, body: UserPatch, ctx=Depends(user_role("admin")), db=DB):
    """Changes a user's role, name or active state (admin). An inactive user can no longer sign in. The
    last active admin cannot be demoted or deactivated."""
    row = _get(db, user_id)
    new_role = body.role if body.role is not None else row["role"]
    new_active = body.active if body.active is not None else bool(row["active"])
    # Never leave the system without an active admin.
    if row["role"] == "admin" and (new_role != "admin" or not new_active) and active_admins_except(db, user_id) == 0:
        raise HTTPException(409, "cannot demote or deactivate the last active admin")
    name = body.display_name if body.display_name is not None else row["display_name"]
    db.execute("UPDATE users SET role = ?, active = ?, display_name = ? WHERE id = ?",
               (new_role, int(new_active), name, user_id))
    if new_role != row["role"] or new_active != bool(row["active"]):
        log_event(db, "role_changed", user_id, row["email"],
                  f"{row['role']}->{new_role} active={new_active} by={ctx['row']['email']}")
    return user_out(_get(db, user_id))


@router.delete("/users/{user_id}", summary="Remove a user", status_code=204)
def delete_user(user_id: int, ctx=Depends(user_role("admin")), db=DB):
    """Deletes a user (admin). The last active admin cannot be removed."""
    row = _get(db, user_id)
    if row["role"] == "admin" and row["active"] and active_admins_except(db, user_id) == 0:
        raise HTTPException(409, "cannot delete the last active admin")
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    log_event(db, "user_deleted", None, row["email"], f"by={ctx['row']['email']}")
