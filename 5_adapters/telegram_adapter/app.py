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

Env: TELEGRAM_BOT_TOKEN, TELEGRAM_API_URL, PORT, JWT_SECRET. API docs: http://localhost:5520/docs
"""
import asyncio
import base64
import binascii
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


async def bot_api(method, params, wait_s=10, files=None):
    """Call a Bot API method with its parameters, waiting up to wait_s seconds, and return its `result`. Errors become HTTP errors without the
    URL, which holds the token: 503 not configured or token refused, 403 the user blocked the
    bot, 404 unknown chat, 429 too many messages, 502 anything else. With `files` the call is
    a multipart upload (e.g. sendPhoto)."""
    if not TOKEN:
        raise HTTPException(503, "Telegram is not configured (TELEGRAM_BOT_TOKEN is empty)")
    try:
        url = f"{API_URL}/bot{TOKEN}/{method}"
        resp = await (client.post(url, data=params, files=files, timeout=wait_s) if files
                      else client.post(url, json=params, timeout=wait_s))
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
    caption: Optional[str] = Field(None, max_length=1024, description="Plain text under the picture")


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
    try:
        image = base64.b64decode(body.image, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "image is not valid base64")
    params = {"chat_id": str(body.chat_id)} | ({"caption": body.caption} if body.caption else {})
    result = await bot_api("sendPhoto", params, wait_s=60, files={"photo": ("chart.png", image)})
    return {"message_id": result["message_id"]}


@app.post("/chats/{chat_id}/typing", status_code=204, dependencies=service)
async def typing(chat_id: int):
    """Show "typing…" in the chat for about 5 seconds, or until the bot's next message."""
    await bot_api("sendChatAction", {"chat_id": chat_id, "action": "typing"})


class Profile(BaseModel):
    description: str = Field(min_length=1, max_length=512,
                             description='Shown in an empty chat with the bot, under "What can this bot do?"')
    short_description: str = Field(min_length=1, max_length=120, description="Shown on the bot's profile page")


@app.put("/profile", status_code=204, dependencies=service)
async def set_profile(body: Profile):
    """Set the bot's descriptions."""
    await bot_api("setMyDescription", {"description": body.description})
    await bot_api("setMyShortDescription", {"short_description": body.short_description})


async def _acknowledge(press_id):
    """Tell Telegram a button press was received: the button stops spinning."""
    try:
        await bot_api("answerCallbackQuery", {"callback_query_id": press_id})
    except HTTPException as exc:
        log.warning("button press not acknowledged: %s", exc.detail)


@app.get("/updates", dependencies=service)
async def get_updates(offset: Optional[int] = Query(None, description="The last update_id seen + 1: confirms them"),
                      timeout: int = Query(30, ge=0, le=LONG_POLL_MAX_S, description="Seconds to wait for one")):
    """What was sent to the bot since `offset`, oldest first, waiting up to `timeout` seconds
    for something: [{update_id, chat_id, text, username, first_name, button}].
    A message has its text (null if not text) and button null; a press of a button sent with
    POST /messages has text null and button {data, message_id} (the message it is under)."""
    params = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]} | ({"offset": offset} if offset else {})
    updates = await bot_api("getUpdates", params, wait_s=timeout + 10)
    out, presses = [], []
    for update in updates:
        press = update.get("callback_query")
        message = (press or {}).get("message") or update.get("message") or {}
        sender = (press or message).get("from") or {}
        button = None
        if press:
            presses.append(press["id"])
            button = {"data": press.get("data"), "message_id": message.get("message_id")}
        out.append({"update_id": update["update_id"], "chat_id": (message.get("chat") or {}).get("id"),
                    "text": None if press else message.get("text"), "username": sender.get("username"),
                    "first_name": sender.get("first_name"), "button": button})
    await asyncio.gather(*[_acknowledge(press_id) for press_id in presses])
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)     # its request lines would show the token
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing
    if not TOKEN:
        log.warning("TELEGRAM_BOT_TOKEN is empty: nothing will be sent to Telegram")
    uvicorn.run(app, host="0.0.0.0", port=PORT)
