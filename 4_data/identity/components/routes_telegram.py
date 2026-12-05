"""Telegram links: which chat receives a user's notifications and talks to the assistant
as that user.

The user asks the dashboard for a one-time code (POST /users/me/telegram) and sends
"/start <code>" to the bot; the bot (telegram_assistant) hands the code and its chat id
to POST /telegram/link. A chat belongs to one user at a time; a user has one chat.
For each message the bot gets a short-lived token of the chat's user
(POST /telegram/{chat_id}/token), so on the dashboard it has that user's role, no more.
"""
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from common.auth import require_service
from common.tokens import create_token
from components.config import TELEGRAM_CODE_TTL_S, TELEGRAM_TOKEN_TTL_S
from components.db import get_db, iso, log_event, now_iso, user_out
from components.deps import current_user

router = APIRouter(tags=["telegram"])
service = [Depends(require_service)]


# ---- the user, from the dashboard (any role)
@router.post("/users/me/telegram", status_code=201)
def new_link_code(ctx=Depends(current_user), db=Depends(get_db, scope="function")):
    """A one-time code to link a Telegram chat to the caller: send "/start <code>" to the bot
    before `expires_at` (UTC). It replaces the caller's previous code."""
    user_id = ctx["row"]["id"]
    db.execute("DELETE FROM telegram_codes WHERE user_id = ? OR expires_at < ?", (user_id, now_iso()))
    code = secrets.token_urlsafe(9)      # 12 characters, A-Z a-z 0-9 - _ (what a Telegram /start link allows)
    expires = iso(datetime.now(timezone.utc) + timedelta(seconds=TELEGRAM_CODE_TTL_S))
    db.execute("INSERT INTO telegram_codes (code, user_id, expires_at) VALUES (?, ?, ?)", (code, user_id, expires))
    return {"code": code, "expires_at": expires}


@router.delete("/users/me/telegram", status_code=204)
def unlink_me(ctx=Depends(current_user), db=Depends(get_db, scope="function")):
    """Unlink the caller's Telegram chat: it receives nothing more."""
    row = ctx["row"]
    if row["telegram_chat_id"] is not None:
        db.execute("UPDATE users SET telegram_chat_id = NULL WHERE id = ?", (row["id"],))
        log_event(db, "telegram_unlinked", row["id"], row["email"], "from the dashboard")


# ---- the bot and the notification service (service token)
class Link(BaseModel):
    code: str = Field(max_length=64, description="The code the user sent with /start")
    chat_id: int = Field(description="The Telegram chat it came from")


@router.post("/telegram/link", dependencies=service)
def link(body: Link, db=Depends(get_db, scope="function")):
    """Link the chat to the user of the code (404 if the code is unknown or expired). The code
    can be used once; the chat is taken away from any other user."""
    user = db.execute("SELECT users.* FROM telegram_codes JOIN users ON users.id = telegram_codes.user_id "
                      "WHERE code = ? AND expires_at >= ?", (body.code, now_iso())).fetchone()
    if user is None:
        raise HTTPException(404, "invalid or expired code")
    if not user["active"]:
        raise HTTPException(403, "this account is not active")
    db.execute("DELETE FROM telegram_codes WHERE user_id = ?", (user["id"],))
    db.execute("UPDATE users SET telegram_chat_id = NULL WHERE telegram_chat_id = ?", (body.chat_id,))
    db.execute("UPDATE users SET telegram_chat_id = ? WHERE id = ?", (body.chat_id, user["id"]))
    log_event(db, "telegram_linked", user["id"], user["email"])
    return user_out(db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone())


@router.get("/telegram/recipients", dependencies=service)
def recipients(db=Depends(get_db, scope="function")):
    """Every active user with a linked chat: who receives the notifications."""
    rows = db.execute("SELECT * FROM users WHERE active = 1 AND telegram_chat_id IS NOT NULL ORDER BY id")
    return [{"id": r["id"], "email": r["email"], "display_name": r["display_name"], "role": r["role"],
             "chat_id": r["telegram_chat_id"]} for r in rows]


@router.post("/telegram/{chat_id}/token", dependencies=service)
def chat_token(chat_id: int, db=Depends(get_db, scope="function")):
    """A token of the user linked to this chat, valid TELEGRAM_TOKEN_TTL_S seconds: the bot
    uses the dashboard with it, as that user and with that user's role. 404 if the chat is
    not linked, 403 if the account is not active. Returns {token, expires_at, user}."""
    user = db.execute("SELECT * FROM users WHERE telegram_chat_id = ?", (chat_id,)).fetchone()
    if user is None:
        raise HTTPException(404, "this chat is not linked")
    if not user["active"]:
        raise HTTPException(403, "this account is not active")
    token = create_token(user["id"], user["role"], TELEGRAM_TOKEN_TTL_S, email=user["email"])
    expires = iso(datetime.now(timezone.utc) + timedelta(seconds=TELEGRAM_TOKEN_TTL_S))
    return {"token": token, "expires_at": expires, "user": user_out(user)}


@router.delete("/telegram/{chat_id}", dependencies=service)
def unlink_chat(chat_id: int, db=Depends(get_db, scope="function")):
    """Unlink a chat (the user sent /stop to the bot); 404 if it is not linked. Returns its user."""
    user = db.execute("SELECT * FROM users WHERE telegram_chat_id = ?", (chat_id,)).fetchone()
    if user is None:
        raise HTTPException(404, "this chat is not linked")
    db.execute("UPDATE users SET telegram_chat_id = NULL WHERE id = ?", (user["id"],))
    log_event(db, "telegram_unlinked", user["id"], user["email"], "from Telegram")
    return {**user_out(user), "telegram_linked": False}
