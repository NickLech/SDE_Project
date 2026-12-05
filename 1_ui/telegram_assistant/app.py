"""Telegram assistant (user interface): PICO, the Personal IoT Conversational Operator, the
bot the users talk to.

  /start <code>   link this chat to a dashboard account (the code comes from the dashboard:
                  user menu > Link Telegram); the chat then receives the field's notifications
  /stop           unlink it
  /new            start a new conversation
  /help           what the bot does
  anything else   a question or a request in words, answered by PICO (assistant.py): an LLM
                  using the dashboard's MCP tools as the chat's user

It reads what users send through telegram_adapter (GET /updates, long polling) and answers
through it; identity stores the links. Messages are answered by WORKERS threads, one
message per chat at a time.

Env: TELEGRAM_ADAPTER_URL, IDENTITY_URL, LLM_ADAPTER_URL, DASHBOARD_MCP_URL, DASHBOARD_URL,
TOOL_RESULT_MAX_CHARS, JWT_SECRET.
"""
import html
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

import assistant
import services
from common.tokens import secret
from services import IDENTITY_URL, TELEGRAM_ADAPTER_URL, call, send

DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "http://localhost:8050").rstrip("/")
LONG_POLL_S = 30            # how long one GET /updates waits for a message
NOT_CONFIGURED_WAIT_S = 60  # how often to look again when Telegram is not configured
WORKERS = 4                 # chats answered at the same time

# The bot's own messages, in Telegram HTML (see services.send).
PICO = "<b>PICO</b>, your <i>Personal IoT Conversational Operator</i>"
EXAMPLES = "• How are the zones?\n• Show me zone 1 in the last hour\n• Pause zone 2 until tomorrow at 08:00"
HOW_TO_LINK = (f"👋 Hi, I'm {PICO} for the irrigated field.\n\n"
               "🔗 <b>Link this chat to your account</b>\n"
               f"On the dashboard ({html.escape(DASHBOARD_URL, quote=False)}) open the user menu (top right) and press "
               "<b>Link Telegram</b>, then open the bot from there or send the /start command it shows.")
HELP = (f"🤖 I'm {PICO}.\n"
        "Ask me about the field in your own words, for example:\n" + EXAMPLES + "\n"
        "Changes are applied only after you press <b>Confirm</b>.\n\n"
        "<b>Commands</b>\n"
        "/new  start a new conversation\n/start &lt;code&gt;  link this chat\n/stop  unlink it\n/help  this message")
# Shown by Telegram before a user starts the bot (plain text).
DESCRIPTION = ("Hi, I'm PICO, your Personal IoT Conversational Operator. I watch over an irrigated field: "
               "ask me in your own words how the zones are, for a chart of the last hours, or to pause or "
               "water a zone. Press Start, then link this chat from the dashboard (user menu > Link Telegram).")
SHORT_DESCRIPTION = "PICO, the Personal IoT Conversational Operator of an irrigated field."

log = logging.getLogger("telegram_assistant")
executor = ThreadPoolExecutor(max_workers=WORKERS)
busy, busy_lock = set(), threading.Lock()       # the chats being answered


def link(chat_id, code):
    resp = call("POST", f"{IDENTITY_URL}/telegram/link", json={"code": code, "chat_id": chat_id})
    if resp.status_code == 200:
        user = resp.json()
        log.info("chat %s linked to %s", chat_id, user["email"])
        assistant.forget(chat_id)
        name = html.escape(user["display_name"] or user["email"], quote=False)
        return (f"👋 Hi {name}, I'm {PICO}.\n"
                f"✅ This chat is now linked to your account (<b>{user['role']}</b>): the field's notifications "
                "arrive here, and you can ask me about the field, for example:\n" + EXAMPLES)
    if resp.status_code in (404, 422):
        return "❌ This code is invalid or expired.\n\n" + HOW_TO_LINK
    if resp.status_code == 403:
        return "❌ This account is not active."
    log.warning("link failed: %s %s", resp.status_code, resp.text[:200])
    return "⚠️ Linking failed. Please try again later."


def unlink(chat_id):
    assistant.forget(chat_id)
    resp = call("DELETE", f"{IDENTITY_URL}/telegram/{chat_id}")
    if resp.status_code == 200:
        log.info("chat %s unlinked from %s", chat_id, resp.json()["email"])
        return "<b>Chat unlinked</b>\nNo more notifications here. Send /start &lt;code&gt; to link it again."
    if resp.status_code == 404:
        return "This chat is not linked.\n\n" + HOW_TO_LINK
    log.warning("unlink failed: %s %s", resp.status_code, resp.text[:200])
    return "⚠️ Unlinking failed. Please try again later."


def handle(update):
    """Answer one update: a button press, a command, or a message for the assistant."""
    chat_id, text = update["chat_id"], (update["text"] or "").strip()
    if update.get("button"):
        return assistant.on_button(chat_id, update["button"]["data"], update["button"]["message_id"])
    if not text:
        return send(chat_id, "I can only read text messages.")
    command, _, argument = text.partition(" ")
    command = command.split("@")[0].lower()        # /start@SomeBot, as sent in groups
    if command == "/start" and argument.strip():
        return send(chat_id, link(chat_id, argument.strip()), html=True)
    if command == "/start":
        return send(chat_id, HOW_TO_LINK, html=True)
    if command == "/stop":
        return send(chat_id, unlink(chat_id), html=True)
    if command == "/help":
        return send(chat_id, HELP, html=True)
    if command == "/new":
        assistant.forget(chat_id)
        return send(chat_id, "🆕 New conversation started.")
    assistant.on_message(chat_id, text)


def work(update):
    chat_id = update["chat_id"]
    try:
        handle(update)
    except services.NotLinked:
        send(chat_id, HOW_TO_LINK, html=True)
    except services.Unavailable as exc:
        log.warning("chat %s: %s", chat_id, exc)
        assistant.interrupted(chat_id)
        send(chat_id, f"⚠️ <b>Assistant unavailable</b>\n{html.escape(str(exc), quote=False)}", html=True)
    except Exception:
        log.exception("chat %s, update %s", chat_id, update["update_id"])
        assistant.forget(chat_id)
        send(chat_id, "⚠️ Something went wrong. I started a new conversation: please try again.")
    finally:
        with busy_lock:
            busy.discard(chat_id)


def dispatch(update):
    """Answer the update in a worker thread, unless its chat is still waiting for an answer."""
    chat_id = update["chat_id"]
    with busy_lock:
        free = chat_id not in busy
        busy.add(chat_id)
    if free:
        executor.submit(work, update)
    else:
        send(chat_id, "⏳ Still working on your previous message. Send this again once I have answered.")


def run():
    offset, warned, described = None, False, False
    while True:
        try:
            resp = call("GET", f"{TELEGRAM_ADAPTER_URL}/updates", timeout=LONG_POLL_S + 20,
                        params={"timeout": LONG_POLL_S} | ({"offset": offset} if offset else {}))
        except httpx.HTTPError as exc:          # the adapter is not up yet
            log.warning("no updates: %s", type(exc).__name__)
            time.sleep(5)
            continue
        if resp.status_code == 503:             # no bot token: wait for one
            if not warned:
                log.warning("Telegram is not configured: %s", resp.json().get("detail"))
                warned = True
            time.sleep(NOT_CONFIGURED_WAIT_S)
            continue
        if resp.status_code != 200:
            log.warning("no updates: %s %s", resp.status_code, resp.text[:200])
            time.sleep(5)
            continue
        if not described:                       # once Telegram answers: the bot's descriptions
            described = services.set_profile(DESCRIPTION, SHORT_DESCRIPTION)
        for update in resp.json():
            offset = update["update_id"] + 1    # confirmed to Telegram with the next request
            if update["chat_id"] is not None:
                dispatch(update)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)     # not a line for every long poll
    secret()    # fail at startup if JWT_SECRET is missing
    log.info("started")
    run()
