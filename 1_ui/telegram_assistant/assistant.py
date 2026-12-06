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
        _finish(chat_id, chat, "<b>Not confirmed.</b> You wrote another message.",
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
            _ask(chat_id, chat, changes, zones)
            return
    chat.messages.append({"role": "assistant", "content": "(no answer: too many steps)"})
    services.send(chat_id, "<b>I could not complete this request.</b> Please ask in simpler steps.")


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
    return f"""
    
    You are PICO (Personal IoT Conversational Operator), the assistant of an irrigated field, in a Telegram chat with {name} (role: {user['role']}). 
    
    Your tools read the field and change its irrigation schedule with {name}'s permissions: 
    - a 'viewer' can only read
    - an 'operator' can also change the schedule
    - an 'admin' can also manage users
    DO NOT OFFER WHAT THE USER ROLE CANNOT DO!
    
    Zones: {zone_list}.
    USE THE IDs ONLY IN TOOL CALLS, TO THE USER ALWAYS SAY THE NAMES!
    
    Tools:
    - every fact about the field needs to come from a tool: NEVER GUESS! Each user message starts with its date and time (Europe/Rome).
    - If a request names no zone, before acting ask the user which zone he wants to refer to.
    - For a change, call its tool directly, since the user confirms it with a button you don't need to ask in words first.
    - Use 'get_history_chart' only when the user asks to see a chart, ONCE PER ZONE, for the period asked or being talked about and for the zone the user asked for. The image is shown to the user, you add one line about it.
    
    Answer format:
    - **Bold** for the key figure or name and the initial short answer, _italic_ for the unit or qualifier, and
    - A BLANK LINE AFTER THE SHORT ANSWER!
    - DON'T USE '-' or '--' inside a sentence, USE ',' instead.

    How to answer:
    - ALWAYS ANSWER IN THE LANGUAGE OF THE USER'S LAST MESSAGE! The entire answer must be in that language.
    - Start with a short answer in Bold. Mention other values or details only when they matter (e.g. a suspect sensor, soil below the threshold, VPD stress, irrigation or rain in progress, a schedule window close, ...).
    - When greeted or asked who you are introduce yourself as PICO in one line, then ask the user a question to understand what they need.
    - Round numbers and always give units: 41%, 22.1 °C, 1.5 kPa, 08:00, 20 s, 3 min.
    - When something failed or is not allowed give a short answer in Bold, then blank line and explain the reason.
    
    """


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

CONFIRM_PROMPT = """

You write the question that asks a Telegram user to confirm a change, THE WHOLE TEXT IN THE LANGUAGE OF THE FOLLOWING USER'S MESSAGE: «{}».

The change is given below as data. Write exactly this structure, translated into that language, as plain text (no emojis):

Want to confirm this change?

<what will be done, in a few words, e.g. "Adding an irrigation window." or "Suspending irrigation.">

<one line per field, "Label: value">

Translate the labels. 
Copy every value as it is: only the names of days and months and the text of a note may be translated; numbers, times, names and e-mails never change.
With several changes, write the sentence and the lines of each, with an empty line between them. Nothing else. Put start before end.

"""


def _ask(chat_id, chat, calls, zones):
    """Show the calls that would change something, with Confirm and Cancel."""
    question = _question(chat_id, chat.text, [_change(c, zones) for c in calls])
    pending_id = secrets.token_hex(4)
    message_id = services.send(chat_id, question, [("Confirm", f"confirm:{pending_id}"),
                                                   ("Cancel", f"cancel:{pending_id}")], html=True)
    chat.pending = {"id": pending_id, "calls": calls, "question": question, "message_id": message_id,
                    "expires": time.time() + CONFIRM_TTL_S}
    if message_id is None:      # not sent: nothing can be confirmed
        _finish(chat_id, chat, "Not sent.", "Not done. The confirmation could not be sent to the user.")


def _change(call, zones):
    """A tool call for the user: (what it does, [(field, value)]), with zone names instead of
    ids and dates written out; the mode is said in what it does."""
    def show(value):
        if isinstance(value, list):
            return ", ".join(show(v) for v in value)
        value = str(value)
        if value in zones:
            return zones[value]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value):
            return f"{datetime.fromisoformat(value):%a %-d %b, %H:%M}"
        return value.capitalize() if value.islower() and value.isalpha() else value

    fields = {k: v for k, v in call["arguments"].items()
              if v not in (None, "", []) and (k, v) != ("repeat", "once")}     # once: the default
    action = call["name"].replace("_", " ").capitalize()
    if "mode" in fields:
        action += f" ({fields.pop('mode')})"
    return action, [(key.replace("_", " ").capitalize(), show(value)) for key, value in fields.items()]


def _question(chat_id, text, changes):
    """The confirmation (Telegram HTML), written by the LLM in the language of the user's
    message from the changes as data. In English, from the data alone, if the LLM fails or
    changes a figure (each number of the data must be in its text)."""
    data = "\n\n".join(f"{action}\n" + "\n".join(f"{key}: {value}" for key, value in fields)
                         for action, fields in changes)
    try:
        with services.Typing(chat_id):
            written = services.llm(CONFIRM_PROMPT.format(text[:300]), [{"role": "user", "content": data}], [])["text"]
    except services.Unavailable as exc:
        log.warning("confirmation in English: %s", exc)
        written = None
    written = re.sub(r"[*_]{1,2}", "", written or "").strip()      # plain text: no Markdown
    numbers = lambda t: set(re.findall(r"\d+", t))
    if not written or not numbers(data) <= numbers(written):
        if written:
            log.warning("confirmation in English, the LLM changed the data: %r", written[:300])
        written = "Want to confirm this change?\n\n" + "\n\n".join(
            f"{action}.\n\n" + "\n".join(f"{key}: {value}" for key, value in fields) for action, fields in changes)
    heading, _, rest = html.escape(written, quote=False).partition("\n")
    rest = re.sub(r"(?m)^([^:\n]{1,40}): (.+)$", r"\1: <b>\2</b>", rest)     # the values in bold
    return f"<b>{heading}</b>\n{rest}"


def on_button(chat_id, data, message_id):
    """Confirm or Cancel pressed under a question."""
    action, _, pending_id = (data or "").partition(":")
    chat = chats.get(chat_id)
    pending = chat.pending if chat else None
    if pending is None or pending["id"] != pending_id:
        services.edit(chat_id, message_id)      # an old question: just remove its buttons
        services.send(chat_id, "This request is no longer open. Please ask again.")
    elif action != "confirm":
        _finish(chat_id, chat, "Cancelled. Nothing was changed.", "Cancelled by the user: nothing was done.")
    elif time.time() > pending["expires"]:
        _finish(chat_id, chat, "⌛ Expired. Nothing was changed.", "Not confirmed in time: nothing was done.")
    else:
        try:
            account = services.chat_user(chat_id)   # a new token, with the role the user has now
        except services.NotActive:
            _finish(chat_id, chat, "Not done. Your account is not active.",
                    "Not done: the user's account has been deactivated.")
            raise
        results = [_call_tool(account["token"], call) for call in pending["calls"]]
        errors = [re.sub(r"^ERROR: (\w+Error: )?", "", text) for text, failed, _ in results if failed]
        _finish(chat_id, chat, f"Not done: {errors[0][:300]}" if errors else "Done",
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
