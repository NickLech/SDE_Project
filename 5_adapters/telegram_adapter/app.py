"""Telegram adapter: REST in front of the Telegram Bot API, so no other service talks to
Telegram or knows the bot token.

  POST  /messages                         send a text to a chat, with buttons under it if given
                                          (the notification service, the bot's replies)
  POST  /photos                           send a picture (PNG or JPEG) to a chat
  PATCH /messages/{chat_id}/{message_id}  change a sent message's text, removing its buttons
  POST  /chats/{chat_id}/typing           show "typing…" in a chat, for 5 s or until the next message
  PUT   /profile                          the bot's description, shown before a user starts it
  GET   /updates                          what users sent to the bot (messages, button presses),
                                          by long polling (the bot)

Without TELEGRAM_BOT_TOKEN every route but /health answers 503, and the rest of the
system keeps working. TELEGRAM_API_URL is there for tests, to point at a fake API.
API docs: http://localhost:5520/docs
"""
import asyncio
import base64
import logging
import os
from typing import Optional

import httpx
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field

from common.auth import require_service
from common.service import create_app, run

PORT = 5520
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
API_URL = os.environ.get("TELEGRAM_API_URL", "https://api.telegram.org")
LONG_POLL_MAX_S = 50

log = logging.getLogger("telegram_adapter")
client = httpx.AsyncClient(timeout=10)


async def bot_api(method, params, wait_s=10, files=None):
    """Call a Bot API method (a multipart upload if `files` are given) and return its `result`.
    Errors become 503 (no token, or Telegram refuses it) or 502, without the URL: it holds the token."""
    if not TOKEN:
        raise HTTPException(503, "Telegram is not configured (TELEGRAM_BOT_TOKEN is empty)")
    url = f"{API_URL}/bot{TOKEN}/{method}"
    try:
        if files:
            resp = await client.post(url, data=params, files=files, timeout=wait_s)
        else:
            resp = await client.post(url, json=params, timeout=wait_s)
        answer = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Telegram not reachable ({type(exc).__name__})")
    if not answer["ok"]:
        raise HTTPException(503 if answer["error_code"] == 401 else 502, f"Telegram: {answer['description']}")
    return answer["result"]


app = create_app(title="Telegram adapter",
                 description="Sends messages to Telegram chats and reads what users send to the bot. "
                             "Every route except /health needs a service token (`python -m common.tokens <name>`).")
service = [Depends(require_service)]


class Button(BaseModel):
    text: str = Field(min_length=1, max_length=64, description="What the button shows")
    data: str = Field(min_length=1, max_length=64, description="What /updates returns when it is pressed")


HTML = ("true: the text uses Telegram's HTML (<b>, <i>, <code>; < > & written &lt; &gt; &amp;); "
        "false: plain text")


class Message(BaseModel):
    chat_id: int
    text: str = Field(min_length=1, max_length=4096, description="The text (Telegram's limit is 4096 characters)")
    html: bool = Field(False, description=HTML)
    buttons: Optional[list[Button]] = Field(None, max_length=4, description="One row of buttons under the text")


class Edit(BaseModel):
    text: Optional[str] = Field(None, min_length=1, max_length=4096, description="The new text; none: keep it")
    html: bool = Field(False, description=HTML)


class Photo(BaseModel):
    chat_id: int
    image: str = Field(description="The picture, PNG or JPEG, base64 (at most 10 MB)", max_length=14_000_000)


def _text(params, body):
    """Add the text and its format to the Bot API parameters."""
    return params | {"text": body.text} | ({"parse_mode": "HTML"} if body.html else {})


@app.post("/messages", dependencies=service)
async def send_message(body: Message):
    """Send a text to a chat. Returns the id Telegram gave the message."""
    params = _text({"chat_id": body.chat_id}, body)
    if body.buttons:
        params["reply_markup"] = {"inline_keyboard": [[{"text": b.text, "callback_data": b.data}
                                                       for b in body.buttons]]}
    result = await bot_api("sendMessage", params)
    return {"message_id": result["message_id"]}


@app.patch("/messages/{chat_id}/{message_id}", status_code=204, dependencies=service)
async def edit_message(chat_id: int, message_id: int, body: Edit):
    """Remove the buttons of a message and, if a text is given, replace its text (e.g. a
    question answered with a button)."""
    if body.text:
        await bot_api("editMessageText", _text({"chat_id": chat_id, "message_id": message_id}, body))
    else:
        await bot_api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                                 "reply_markup": {"inline_keyboard": []}})


@app.post("/photos", dependencies=service)
async def send_photo(body: Photo):
    """Send a picture to a chat. Returns the id Telegram gave the message."""
    image = base64.b64decode(body.image)
    result = await bot_api("sendPhoto", {"chat_id": body.chat_id}, wait_s=60, files={"photo": ("chart.png", image)})
    return {"message_id": result["message_id"]}


@app.post("/chats/{chat_id}/typing", status_code=204, dependencies=service)
async def typing(chat_id: int):
    """Show "typing…" in the chat for about 5 seconds, or until the bot's next message."""
    await bot_api("sendChatAction", {"chat_id": chat_id, "action": "typing"})


class Profile(BaseModel):
    description: str = Field(max_length=512, description='Shown in an empty chat with the bot, under '
                                                         '"What can this bot do?"; empty: none')
    short_description: str = Field(max_length=120, description="Shown on the bot's profile page; empty: none")


@app.put("/profile", status_code=204, dependencies=service)
async def set_profile(body: Profile):
    """Set the bot's descriptions (an empty one is removed)."""
    await bot_api("setMyDescription", {"description": body.description})
    await bot_api("setMyShortDescription", {"short_description": body.short_description})


async def _acknowledge(press_id):
    """Tell Telegram a button press was received: the button stops spinning."""
    try:
        await bot_api("answerCallbackQuery", {"callback_query_id": press_id})
    except HTTPException as exc:
        log.warning("button press not acknowledged: %s", exc.detail)


@app.get("/updates", dependencies=service)
async def get_updates(offset: int = Query(0, description="The last update_id seen + 1: confirms them"),
                      timeout: int = Query(30, ge=0, le=LONG_POLL_MAX_S, description="Seconds to wait for one")):
    """What was sent to the bot since `offset`, oldest first, waiting up to `timeout` seconds
    for something: [{update_id, chat_id, text, button}]. A message has its text (null if not
    text) and button null; a press of a button sent with POST /messages has text null and
    button {data, message_id} (the message it is under)."""
    params = {"offset": offset, "timeout": timeout, "allowed_updates": ["message", "callback_query"]}
    out, presses = [], []
    for update in await bot_api("getUpdates", params, wait_s=timeout + 10):
        if press := update.get("callback_query"):
            presses.append(press["id"])
            message = press["message"]
            out.append({"update_id": update["update_id"], "chat_id": message["chat"]["id"], "text": None,
                        "button": {"data": press["data"], "message_id": message["message_id"]}})
        else:
            message = update["message"]
            out.append({"update_id": update["update_id"], "chat_id": message["chat"]["id"],
                        "text": message.get("text"), "button": None})
    await asyncio.gather(*[_acknowledge(press_id) for press_id in presses])
    return out


if __name__ == "__main__":
    if not TOKEN:
        log.warning("TELEGRAM_BOT_TOKEN is empty: nothing will be sent to Telegram")
    run(app, PORT)
