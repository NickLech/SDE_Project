"""Telegram assistant (user interface): the bot the users talk to.

For now it only links a chat to a dashboard account, so that the chat receives the
field's notifications:

  /start <code>   link this chat (the code comes from the dashboard: user menu > Link Telegram)
  /stop           unlink it
  /help           the commands

Anything else gets a short answer: the assistant itself (a local LLM using the dashboard's
MCP tools) comes later.

It reads what users send through telegram_adapter (GET /updates, long polling) and answers
through it (POST /messages); identity stores the links. Both are called with our service token.

Env: TELEGRAM_ADAPTER_URL, IDENTITY_URL, DASHBOARD_URL, JWT_SECRET.
"""
import logging
import os
import time

import httpx

from common.tokens import create_token, secret

TELEGRAM_ADAPTER_URL = os.environ.get("TELEGRAM_ADAPTER_URL", "http://localhost:5520").rstrip("/")
IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")
DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "http://localhost:8050").rstrip("/")
LONG_POLL_S = 30            # how long one GET /updates waits for a message
NOT_CONFIGURED_WAIT_S = 60  # how often to look again when Telegram is not configured

HOW_TO_LINK = (f"To receive the field's notifications here, link this chat to your account: on the dashboard "
               f"({DASHBOARD_URL}) open your user menu (top right), press Link Telegram and open the bot "
               f"from there, or send me the /start command it shows.")
HELP = ("Commands:\n/start <code>  link this chat to your dashboard account\n/stop  unlink it: no more "
        "notifications\n/help  this list")

log = logging.getLogger("telegram_assistant")
client = httpx.Client(timeout=10)


def call(method, url, **kwargs):
    headers = {"Authorization": f"Bearer {create_token('telegram_assistant', 'service', 60)}"}
    return client.request(method, url, headers=headers, **kwargs)


def reply(chat_id, text):
    try:
        resp = call("POST", f"{TELEGRAM_ADAPTER_URL}/messages", json={"chat_id": chat_id, "text": text})
        if resp.status_code != 200:
            log.warning("reply to %s not sent: %s %s", chat_id, resp.status_code, resp.text[:200])
    except httpx.HTTPError as exc:
        log.warning("reply to %s not sent: %s", chat_id, type(exc).__name__)


def link(chat_id, code):
    resp = call("POST", f"{IDENTITY_URL}/telegram/link", json={"code": code, "chat_id": chat_id})
    if resp.status_code == 200:
        user = resp.json()
        log.info("chat %s linked to %s", chat_id, user["email"])
        return (f"✅ Linked to {user['display_name'] or user['email']} ({user['role']}).\n"
                f"This chat will receive the field's notifications. Send /stop to unlink it.")
    if resp.status_code in (404, 422):
        return "❌ This code is not valid or has expired. " + HOW_TO_LINK
    if resp.status_code == 403:
        return "❌ This account is not active."
    log.warning("link failed: %s %s", resp.status_code, resp.text[:200])
    return "⚠️ Linking failed, try again later."


def unlink(chat_id):
    resp = call("DELETE", f"{IDENTITY_URL}/telegram/{chat_id}")
    if resp.status_code == 200:
        log.info("chat %s unlinked from %s", chat_id, resp.json()["email"])
        return "Unlinked: this chat will receive no more notifications. Send /start <code> to link it again."
    if resp.status_code == 404:
        return "This chat is not linked. " + HOW_TO_LINK
    log.warning("unlink failed: %s %s", resp.status_code, resp.text[:200])
    return "⚠️ Unlinking failed, try again later."


def answer(chat_id, text):
    """What to reply to a message."""
    command, _, argument = text.strip().partition(" ")
    command = command.split("@")[0].lower()        # /start@SomeBot, as sent in groups
    if command == "/start" and argument.strip():
        return link(chat_id, argument.strip())
    if command == "/start":
        return "👋 Hi! " + HOW_TO_LINK
    if command == "/stop":
        return unlink(chat_id)
    if command == "/help":
        return HELP
    return "The assistant is not available yet: for now I only send the field's notifications.\n\n" + HELP


def run():
    offset, warned = None, False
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
        for update in resp.json():
            offset = update["update_id"] + 1    # confirmed to Telegram with the next request
            if update["chat_id"] is None:
                continue
            try:
                reply(update["chat_id"], answer(update["chat_id"], update["text"] or ""))
            except Exception:
                log.exception("update %s", update["update_id"])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)     # not a line for every long poll
    secret()    # fail at startup if JWT_SECRET is missing
    log.info("started")
    run()
