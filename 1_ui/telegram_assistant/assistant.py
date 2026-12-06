"""PICO, the Personal IoT Conversational Operator: a chat's messages go to the LLM (llm_adapter)
together with the dashboard's MCP tools, and the tools the LLM picks are called on the
dashboard as the chat's user, so PICO can do exactly what that user can do in the browser.

  a tool that only reads (get_*, list_*)   called at once; its result goes back to the LLM
  any other tool (it changes something)    shown to the user with Confirm and Cancel buttons,
                                           called only on Confirm
  a result with an image (a chart)         the image is sent to the chat; the LLM gets the rest

The LLM is asked again until it answers in words, at most MAX_STEPS times per message; its
light Markdown is sent to Telegram as HTML. Each chat's conversation is kept in memory (lost
when the bot restarts): the last HISTORY_MAX messages, forgotten after IDLE_RESET_S of
silence or with /new.
"""
import html
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import services
from common import localtime

READ_ONLY = ("get_", "list_")   # tools named like this only read: no confirmation
MAX_STEPS = 8                   # LLM calls for one message, at most
HISTORY_MAX = 40                # messages kept per chat (the user's, the LLM's, the tool results)
IDLE_RESET_S = 3600             # a chat silent this long starts a new conversation
CONFIRM_TTL_S = 300             # how long Confirm can be pressed
# The LLM's context is limited: a longer tool result is cut (the tools return far less), and
# the results of earlier messages are sent again shortened.
TOOL_RESULT_MAX_CHARS = 20000
OLD_RESULT_MAX_CHARS = 2000
# After a tool's result a small model tends to answer in the language of the conversation so
# far: each tool result ends with a reminder that quotes the user's message.
LANGUAGE_NOTE = "[answer in the language of the user's message: «{}»]"

log = logging.getLogger("telegram_assistant")


@dataclass
class Chat:
    messages: list = field(default_factory=list)    # in the llm_adapter's format
    turn: int = 0                   # where the message being answered starts in `messages`
    text: str = ""                  # the message being answered
    pending: Optional[dict] = None  # calls waiting for Confirm: {id, calls, question, message_id, expires}
    last: float = 0.0               # time of the last message


chats = {}      # chat_id -> Chat. A chat is handled by one thread at a time (see app.dispatch).


# ---- the conversation -------------------------------------------------------------------

def forget(chat_id):
    chats.pop(chat_id, None)


def interrupted(chat_id):
    """An error stopped the answer: end the turn, so the conversation stays valid for the LLM."""
    chat = chats.get(chat_id)
    if chat and chat.messages and chat.messages[-1]["role"] != "assistant":
        chat.messages.append({"role": "assistant", "content": "(no answer: an error occurred)"})


def on_message(chat_id, text):
    """Answer a text message."""
    account = services.chat_user(chat_id)       # raises NotLinked, NotActive
    chat = chats.get(chat_id)
    if chat is None or time.time() - chat.last > IDLE_RESET_S:
        chat = chats[chat_id] = Chat()
    chat.last = time.time()
    if chat.pending:
        _finish(chat_id, chat, "⏭ Not confirmed: you wrote another message.",
                "Not confirmed: the user wrote another message instead. Nothing was done.")
    while len(chat.messages) > HISTORY_MAX:     # drop whole exchanges, oldest first
        cut = next((i for i, m in enumerate(chat.messages) if i and m["role"] == "user"), len(chat.messages))
        del chat.messages[:cut]
    chat.turn, chat.text = len(chat.messages), text
    stamp = datetime.now(localtime.TIMEZONE).strftime("%a %d %b %Y %H:%M")
    chat.messages.append({"role": "user", "content": f"[{stamp}] {text}"})
    _run(chat_id, chat, account)


# ---- the LLM and the tools ------------------------------------------------------------------

def _run(chat_id, chat, account):
    """Ask the LLM, calling the tools it reads with, until it answers in words (sent to the
    chat) or wants to change something (the user is asked to confirm)."""
    token, user = account["token"], account["user"]
    tools, zones = services.tools(token), services.zone_names(token)
    names = {t["name"] for t in tools}
    for _ in range(MAX_STEPS):
        with services.Typing(chat_id):
            answer = services.llm(_system(user, zones), _for_llm(chat), tools)
        calls = answer["tool_calls"]
        chat.messages.append({"role": "assistant", "content": answer["text"], **({"tool_calls": calls} if calls else {})})
        if not calls:
            services.send(chat_id, to_html(answer["text"] or "…"), html=True)
            return
        changes = [c for c in calls if c["name"] in names and not c["name"].startswith(READ_ONLY)]
        for call in calls:
            if call not in changes:
                text, _, image = _call_tool(token, call, names)
                if image:
                    services.send_photo(chat_id, image)
                chat.messages.append(_result(chat, call, text))
        if changes:
            _ask(chat_id, chat, answer["text"], changes, zones)
            return
    chat.messages.append({"role": "assistant", "content": "(no answer: too many steps)"})
    services.send(chat_id, "I could not complete this request. Please ask in simpler steps.")


def _call_tool(token, call, names=None):
    """Call a tool on the dashboard: (the text for the LLM, whether it failed, the base64 image
    it returned, if any)."""
    name, arguments = call["name"], call["arguments"]
    if names is not None and name not in names:
        return f"ERROR: there is no tool named {name}", True, None
    if "_invalid_json" in arguments:
        return "ERROR: the arguments were not valid JSON", True, None
    try:
        text, failed, image = services.call_tool(token, name, arguments)
    except services.Unavailable as exc:
        text, failed, image = str(exc), True, None
    log.info("%s %s %s%s", name, arguments, "failed: " if failed else "ok", text[:200] if failed else "")
    if failed:
        return f"ERROR: {text}"[:TOOL_RESULT_MAX_CHARS], True, None
    if len(text) > TOOL_RESULT_MAX_CHARS:
        text = f"{text[:TOOL_RESULT_MAX_CHARS]}\n[cut here: {len(text) - TOOL_RESULT_MAX_CHARS} more characters]"
    return text, False, image


def _result(chat, call, text):
    return {"role": "tool", "tool_call_id": call["id"],
            "content": f"{text}\n{LANGUAGE_NOTE.format(chat.text[:100])}"}


def _for_llm(chat):
    """The conversation for the LLM: the tool results of earlier messages shortened (it has
    answered from them already)."""
    return [{**m, "content": m["content"][:OLD_RESULT_MAX_CHARS] + " […]"}
            if i < chat.turn and m["role"] == "tool" and len(m["content"]) > OLD_RESULT_MAX_CHARS else m
            for i, m in enumerate(chat.messages)]


def _system(user, zones):
    name = user["display_name"] or user["email"]
    z = lambda n: zones.get(f"zone{n}", f"Zone #{n}")
    place = z(1).rsplit(" #", 1)[0]
    zone_list = "; ".join(f"{zone} = {zone_name}" for zone, zone_name in zones.items()) or "zone1, zone2, zone3"
    return f"""You are PICO (Personal IoT Conversational Operator), the assistant of an irrigated field, in a Telegram chat with {name} (role: {user['role']}). Your tools read the field and change its irrigation schedule with {name}'s permissions: a viewer can only read, an operator can also change the schedule, an admin can also manage users. Do not offer what this role cannot do.

Zones: {zone_list}. Use the ids only in tool calls; to the user always say the names. In a line about several zones, write the place once, then #1, #2, #3.

Tools:
- Every fact about the field comes from a tool: never guess. Each user message starts with its date and time (Europe/Rome).
- A request that names no zone is about all of them: do not ask which one (for history and charts, one call per zone).
- For a change, call its tool directly: the user confirms it with a button, so do not ask in words first.
- Do not call a tool again for data you already have.
- Use get_history_chart only when the user asks to see a chart, once per zone, for the period asked or being talked about; the image is shown to the user, you add one line about it.

How to answer:
- Always in the language of the user's last message, even a short one (Italian → Italian, English → English), whatever the language of earlier messages.
- Start with the answer. Its length follows the question: one fact, one sentence; an overview, one short line per zone. Mention other values only when they matter: a suspect sensor, soil below the threshold, VPD stress, irrigation or rain in progress, a schedule window.
- When greeted or asked who you are: introduce yourself as PICO in one line, then say in one line what you can do for this role. Otherwise no greetings, closing questions, offers of help, headings or tables.
- **Bold** for the key figure or name, _italic_ for details. At most one emoji, at the start of a line: 🌱 soil, 💧 irrigation, 🌧 rain, ☀️ dry, 🌡 air, ⏸ suspended, 📈 chart, ⚠️ problem, ✅ done.
- Round numbers and give units: 41%, 22 °C, 1.5 kPa, 08:00, 20 s, 3 min.
- When something failed or is not allowed: one line, with the reason.

Examples of the form (the figures are invented):
User: Ciao!
You: 👋 Ciao, sono **PICO**, il tuo _Personal IoT Conversational Operator_.
Posso dirti come stanno le zone di {place}, mostrarti i grafici e programmare l'irrigazione.

User: How are the zones?
You: **{place}**
🌱 #1 **52%**, ok
💧 #2 **41%**, _watering now_
⏸ #3 **48%**, _suspended until 08:00_

User: Quando è stata irrigata l'ultima volta la zona 1?
You: 💧 Oggi alle **13:42**, per 2 min.

User: Show me zone 1 in the last hour
You: 📈 **{z(1)}**, last hour: soil from **52%** to **44%**, watered twice, _no rain_."""


def to_html(text):
    """The LLM's light Markdown as Telegram HTML: everything is escaped, then "# heading" (bold),
    "- " list items ("• "), **bold** and *italic* or _italic_ are converted. A marker left
    unpaired stays as it is, so the HTML is always valid."""
    text = html.escape(text.strip(), quote=False)
    text = re.sub(r"(?m)^#{1,6}\s+(.+?)\s*#*$", r"**\1**", text)
    text = re.sub(r"(?m)^(\s*)[-*•]\s+", r"\1• ", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<!\w)_(?=\S)([^_\n]+?)(?<=\S)_(?!\w)", r"<i>\1</i>", text)
    return re.sub(r"\n{3,}", "\n\n", text)


# ---- Confirm and Cancel -----------------------------------------------------------------------

def _ask(chat_id, chat, text, calls, zones):
    """Show the calls that would change something, with Confirm and Cancel."""
    question = "\n\n".join(([to_html(text)] if text else []) + ["⚙️ <b>Confirm this change?</b>"]
                           + [_describe(c, zones) for c in calls])
    pending_id = secrets.token_hex(4)
    message_id = services.send(chat_id, question, [("✅ Confirm", f"confirm:{pending_id}"),
                                                   ("✖️ Cancel", f"cancel:{pending_id}")], html=True)
    chat.pending = {"id": pending_id, "calls": calls, "question": question, "message_id": message_id,
                    "expires": time.time() + CONFIRM_TTL_S}
    if message_id is None:      # not sent: nothing can be confirmed
        _finish(chat_id, chat, "Not sent.", "Not done: the confirmation could not be sent to the user.")


def _describe(call, zones):
    """A tool call for the user (HTML): its name in bold, then one line per argument, with zone
    names instead of ids and dates written out."""
    def show(value):
        if isinstance(value, list):
            return ", ".join(show(v) for v in value)
        value = str(value)
        if value in zones:
            return zones[value]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value):
            return f"{datetime.fromisoformat(value):%a %-d %b, %H:%M}"
        return value.capitalize() if value.islower() and value.isalpha() else value

    lines = [f"<b>{call['name'].replace('_', ' ').capitalize()}</b>"]
    for key, value in call["arguments"].items():
        if value not in (None, "", []):
            lines.append(f"{key.replace('_', ' ').capitalize()}: <b>{html.escape(show(value), quote=False)}</b>")
    return "\n".join(lines)


def on_button(chat_id, data, message_id):
    """Confirm or Cancel pressed under a question."""
    action, _, pending_id = (data or "").partition(":")
    chat = chats.get(chat_id)
    pending = chat.pending if chat else None
    if pending is None or pending["id"] != pending_id:
        services.edit(chat_id, message_id)      # an old question: just remove its buttons
        services.send(chat_id, "This request is no longer open. Please ask again.")
    elif action != "confirm":
        _finish(chat_id, chat, "❌ Cancelled. Nothing was changed.", "Cancelled by the user: nothing was done.")
    elif time.time() > pending["expires"]:
        _finish(chat_id, chat, "⌛ Expired. Nothing was changed.", "Not confirmed in time: nothing was done.")
    else:
        try:
            account = services.chat_user(chat_id)   # a new token, with the role the user has now
        except services.NotActive:
            _finish(chat_id, chat, "⛔ Not done: your account is not active.",
                    "Not done: the user's account has been deactivated.")
            raise
        results = [_call_tool(account["token"], call) for call in pending["calls"]]
        errors = [re.sub(r"^ERROR: (\w+Error: )?", "", text) for text, failed, _ in results if failed]
        _finish(chat_id, chat, f"⚠️ Not done: {errors[0][:300]}" if errors else "✅ Done",
                [text for text, _, _ in results])


def _finish(chat_id, chat, status, results):
    """Close the pending question: it shows `status` instead of its buttons; the LLM gets
    `results` (one per call, or one for all) and `status` as the end of the exchange."""
    pending, chat.pending = chat.pending, None
    chat.last = time.time()
    if pending["message_id"] is not None:
        services.edit(chat_id, pending["message_id"],
                      f"{pending['question']}\n\n<i>{html.escape(status, quote=False)}</i>", html=True)
    results = results if isinstance(results, list) else [results] * len(pending["calls"])
    chat.messages += [_result(chat, call, text) for call, text in zip(pending["calls"], results)]
    chat.messages.append({"role": "assistant", "content": status})
