"""Telegram adapter: REST in front of the Telegram Bot API, so no other service talks to
Telegram or knows the bot token.

  POST /messages   send a text to a chat (the notification service, the bot's replies)
  GET  /updates    the messages users sent to the bot, by long polling (the bot)

Without TELEGRAM_BOT_TOKEN every route but /health answers 503, and the rest of the
system keeps working. TELEGRAM_API_URL is there for tests, to point at a fake API.

Env: TELEGRAM_BOT_TOKEN, TELEGRAM_API_URL, PORT, JWT_SECRET. API docs: http://localhost:5520/docs
"""
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

import httpx
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from common.auth import require_service
from common.tokens import secret

PORT = int(os.environ.get("PORT", 5520))
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
API_URL = os.environ.get("TELEGRAM_API_URL", "https://api.telegram.org").rstrip("/")
LONG_POLL_MAX_S = 50

log = logging.getLogger("telegram_adapter")
client = httpx.AsyncClient(timeout=10)


async def bot_api(method, params, wait_s=10):
    """Call a Bot API method with its parameters, waiting up to wait_s seconds, and return its `result`. Errors become HTTP errors without the
    URL, which holds the token: 503 not configured or token refused, 403 the user blocked the
    bot, 404 unknown chat, 429 too many messages, 502 anything else."""
    if not TOKEN:
        raise HTTPException(503, "Telegram is not configured (TELEGRAM_BOT_TOKEN is empty)")
    try:
        resp = await client.post(f"{API_URL}/bot{TOKEN}/{method}", json=params, timeout=wait_s)
        answer = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Telegram not reachable ({type(exc).__name__})")
    if answer.get("ok"):
        return answer["result"]
    code, description = answer.get("error_code"), answer.get("description", "unknown error")
    status = {401: 503, 403: 403, 400: 404 if "chat not found" in description else 502, 429: 429}.get(code, 502)
    raise HTTPException(status, f"Telegram: {description}")


@asynccontextmanager
async def lifespan(_app):
    yield
    await client.aclose()


app = FastAPI(title="Telegram adapter",
              description="Sends messages to Telegram chats and reads what users send to the bot. "
                          "Every route except /health needs a service token (`python -m common.tokens <name>`).",
              lifespan=lifespan)
service = [Depends(require_service)]


@app.get("/health")
def health():
    return {"status": "ok", "configured": bool(TOKEN)}


class Message(BaseModel):
    chat_id: int
    text: str = Field(min_length=1, max_length=4096, description="Plain text (Telegram's limit is 4096 characters)")


@app.post("/messages", dependencies=service)
async def send_message(body: Message):
    """Send a text to a chat. Returns the id Telegram gave the message."""
    result = await bot_api("sendMessage", {"chat_id": body.chat_id, "text": body.text})
    return {"message_id": result["message_id"]}


@app.get("/updates", dependencies=service)
async def get_updates(offset: Optional[int] = Query(None, description="The last update_id seen + 1: confirms them"),
                      timeout: int = Query(30, ge=0, le=LONG_POLL_MAX_S, description="Seconds to wait for one")):
    """The messages sent to the bot since `offset`, oldest first, waiting up to `timeout`
    seconds for one: [{update_id, chat_id, text, username, first_name}] (text null if not text)."""
    params = {"timeout": timeout, "allowed_updates": ["message"]} | ({"offset": offset} if offset else {})
    updates = await bot_api("getUpdates", params, wait_s=timeout + 10)
    out = []
    for update in updates:
        message = update.get("message") or {}
        sender = message.get("from") or {}
        out.append({"update_id": update["update_id"], "chat_id": (message.get("chat") or {}).get("id"),
                    "text": message.get("text"), "username": sender.get("username"),
                    "first_name": sender.get("first_name")})
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)     # its request lines would show the token
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing
    if not TOKEN:
        log.warning("TELEGRAM_BOT_TOKEN is empty: nothing will be sent to Telegram")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
