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
from common.service import create_app, example, run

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


DESCRIPTION = """\
**Adapter layer.** The only service that talks to the **Telegram Bot API**: it sends messages and pictures to
chats and collects what users send to the bot.

**Called by:** **telegram_assistant** (PICO's conversations) and **notification** (field alerts).

**Access:** a service token. Without a bot token configured, every route answers 503."""

app = create_app(title="Telegram adapter",
                 description=DESCRIPTION)
service = [Depends(require_service)]


class Button(BaseModel):
    text: str = Field(min_length=1, max_length=64, description="What the button shows", examples=["Confirm"])
    data: str = Field(min_length=1, max_length=64, description="What /updates returns when it is pressed",
                      examples=["confirm"])


HTML = ("true: the text uses Telegram's HTML (<b>, <i>, <code>; < > & written &lt; &gt; &amp;); "
        "false: plain text")


EXAMPLE_CHAT_ID = 418093345      # in the examples of /docs


class Message(BaseModel):
    chat_id: int = Field(examples=[EXAMPLE_CHAT_ID])
    text: str = Field(min_length=1, max_length=4096, description="The text (Telegram's limit is 4096 characters)",
                      examples=["<b>Want to confirm this change?</b>"])
    html: bool = Field(False, description=HTML, examples=[True])
    buttons: Optional[list[Button]] = Field(None, max_length=4, description="One row of buttons under the text",
                                            examples=[[{"text": "Confirm", "data": "confirm"},
                                                       {"text": "Cancel", "data": "cancel"}]])


class Edit(BaseModel):
    text: Optional[str] = Field(None, min_length=1, max_length=4096, description="The new text; none: keep it",
                                examples=["<b>Done.</b> Zone 2 is suspended until Sat 19 Dec, 08:00."])
    html: bool = Field(False, description=HTML, examples=[True])


class Photo(BaseModel):
    chat_id: int = Field(examples=[EXAMPLE_CHAT_ID])
    image: str = Field(description="The picture, PNG or JPEG, base64 (at most 10 MB)", max_length=14_000_000,
                       examples=["iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAj"   # 1 pixel
                                 "CB0C8AAAAASUVORK5CYII="])


def _text(params, body):
    """Add the text and its format to the Bot API parameters."""
    return params | {"text": body.text} | ({"parse_mode": "HTML"} if body.html else {})


@app.post("/messages", summary="Send a message", dependencies=service, responses=example({"message_id": 407}))
async def send_message(body: Message):
    """Sends a text to a chat, optionally with a row of buttons. Returns the message id."""
    params = _text({"chat_id": body.chat_id}, body)
    if body.buttons:
        params["reply_markup"] = {"inline_keyboard": [[{"text": b.text, "callback_data": b.data}
                                                       for b in body.buttons]]}
    result = await bot_api("sendMessage", params)
    return {"message_id": result["message_id"]}


@app.patch("/messages/{chat_id}/{message_id}", summary="Edit a message", status_code=204, dependencies=service)
async def edit_message(chat_id: int, message_id: int, body: Edit):
    """Removes a message's buttons and, if a text is given, replaces its text, e.g. once Confirm is
    pressed."""
    if body.text:
        await bot_api("editMessageText", _text({"chat_id": chat_id, "message_id": message_id}, body))
    else:
        await bot_api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                                 "reply_markup": {"inline_keyboard": []}})


@app.post("/photos", summary="Send a picture", dependencies=service, responses=example({"message_id": 408}))
async def send_photo(body: Photo):
    """Sends an image, such as a chart, to a chat. Returns the message id."""
    image = base64.b64decode(body.image)
    result = await bot_api("sendPhoto", {"chat_id": body.chat_id}, wait_s=60, files={"photo": ("chart.png", image)})
    return {"message_id": result["message_id"]}


@app.post("/chats/{chat_id}/typing", summary="Show “typing…”", status_code=204, dependencies=service)
async def typing(chat_id: int):
    """Shows that the bot is writing while it prepares an answer."""
    await bot_api("sendChatAction", {"chat_id": chat_id, "action": "typing"})


class Profile(BaseModel):
    description: str = Field(max_length=512, description='Shown in an empty chat with the bot, under '
                                                         '"What can this bot do?"; empty: none',
                             examples=["Ask me about the field: soil, weather and the irrigation schedule."])
    short_description: str = Field(max_length=120, description="Shown on the bot's profile page; empty: none",
                                   examples=["PICO, the Personal IoT Conversational Operator of an irrigated field."])


@app.put("/profile", summary="Set the bot's description", status_code=204, dependencies=service)
async def set_profile(body: Profile):
    """Sets the texts Telegram shows before a user starts the bot. An empty text removes it."""
    await bot_api("setMyDescription", {"description": body.description})
    await bot_api("setMyShortDescription", {"short_description": body.short_description})


async def _acknowledge(press_id):
    """Tell Telegram a button press was received: the button stops spinning."""
    try:
        await bot_api("answerCallbackQuery", {"callback_query_id": press_id})
    except HTTPException as exc:
        log.warning("button press not acknowledged: %s", exc.detail)


UPDATES_EXAMPLE = [
    {"update_id": 731542210, "chat_id": EXAMPLE_CHAT_ID, "text": "How dry is zone 2?", "button": None},
    {"update_id": 731542211, "chat_id": EXAMPLE_CHAT_ID, "text": None,
     "button": {"data": "confirm", "message_id": 401}}]


@app.get("/updates", summary="Read incoming messages", dependencies=service, responses=example(UPDATES_EXAMPLE))
async def get_updates(offset: int = Query(0, description="The last update_id seen + 1: confirms them"),
                      timeout: int = Query(30, ge=0, le=LONG_POLL_MAX_S, description="Seconds to wait for one")):
    """Messages and button presses sent to the bot since `offset`, waiting up to `timeout` seconds for new
    ones. telegram_assistant calls it in a loop."""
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
