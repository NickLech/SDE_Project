"""Calls to the services below the bot. Each gets our service token, except the dashboard's
MCP endpoint, which gets the token of the chat's user: there the assistant can do exactly
what that user can do on the dashboard.

Env: TELEGRAM_ADAPTER_URL, IDENTITY_URL, LLM_ADAPTER_URL, DASHBOARD_MCP_URL, JWT_SECRET.
"""
import html as html_text
import json
import logging
import re
import os
import threading
import time

import httpx

from common.tokens import create_token

TELEGRAM_ADAPTER_URL = os.environ.get("TELEGRAM_ADAPTER_URL", "http://localhost:5520").rstrip("/")
IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")
LLM_ADAPTER_URL = os.environ.get("LLM_ADAPTER_URL", "http://localhost:5530").rstrip("/")
DASHBOARD_MCP_URL = os.environ.get("DASHBOARD_MCP_URL", "http://localhost:8050/_mcp")
LLM_WAIT_S = 330            # a bit more than the LLM adapter waits for the model
TOOLS_CACHE_S = 300         # how long the list of the dashboard's tools is kept
MAX_TEXT = 4096             # Telegram's limit for one message

log = logging.getLogger("telegram_assistant")
client = httpx.Client(timeout=10)


class Unavailable(Exception):
    """A service needed for the answer failed; the text says which, for the user."""


class NotLinked(Exception):
    """The chat is not linked to an account."""


class NotActive(Exception):
    """The chat's account has been deactivated by an admin."""


def call(method, url, **kwargs):
    """A lower service, with our service token."""
    headers = {"Authorization": f"Bearer {create_token('telegram_assistant', 'service', 60)}"}
    return client.request(method, url, headers=headers, **kwargs)


def _detail(resp):
    try:
        return str(resp.json().get("detail") or resp.text)
    except (ValueError, AttributeError):
        return resp.text


# ---- telegram_adapter -----------------------------------------------------------------

def plain(text):
    """Telegram HTML as plain text: the tags removed, &lt; &gt; &amp; back to < > &."""
    return html_text.unescape(re.sub(r"<[^>]+>", "", text))


def _post(path, body):
    """POST to telegram_adapter: (status, answer); status 0 if it is not reachable."""
    try:
        resp = call("POST", f"{TELEGRAM_ADAPTER_URL}{path}", json=body, timeout=60)
    except httpx.HTTPError as exc:
        return 0, type(exc).__name__
    return resp.status_code, resp.json() if resp.status_code == 200 else _detail(resp)


def send(chat_id, text, buttons=None, html=False):
    """Send a text (Telegram HTML if `html`; cut at Telegram's limit), with buttons
    [(label, data)] under it. HTML that Telegram refuses is sent again as plain text. Returns
    the message_id, None if it could not be sent."""
    body = {"chat_id": chat_id, "text": text[:MAX_TEXT], "html": html}
    if buttons:
        body["buttons"] = [{"text": label, "data": data} for label, data in buttons]
    status, answer = _post("/messages", body)
    if status not in (0, 200) and html:
        log.warning("HTML refused, sent as plain text: %s", str(answer)[:200])
        status, answer = _post("/messages", body | {"text": plain(text)[:MAX_TEXT], "html": False})
    if status != 200:
        log.warning("message to %s not sent: %s %s", chat_id, status, str(answer)[:200])
        return None
    return answer["message_id"]


def send_photo(chat_id, image):
    """Send a picture (base64 PNG or JPEG). Best effort."""
    status, answer = _post("/photos", {"chat_id": chat_id, "image": image})
    if status != 200:
        log.warning("photo to %s not sent: %s %s", chat_id, status, str(answer)[:200])


def edit(chat_id, message_id, text=None, html=False):
    """Remove the buttons of a message and, if given, replace its text. Best effort."""
    try:
        resp = call("PATCH", f"{TELEGRAM_ADAPTER_URL}/messages/{chat_id}/{message_id}",
                    json={"text": text[:MAX_TEXT], "html": html} if text else {})
        if resp.status_code != 204:
            log.warning("message %s not edited: %s %s", message_id, resp.status_code, _detail(resp)[:200])
    except httpx.HTTPError as exc:
        log.warning("message %s not edited: %s", message_id, type(exc).__name__)


def set_profile(description, short_description):
    """The bot's descriptions, shown before a user starts it. True if Telegram took them."""
    try:
        resp = call("PUT", f"{TELEGRAM_ADAPTER_URL}/profile",
                    json={"description": description, "short_description": short_description})
    except httpx.HTTPError:
        return False
    return resp.status_code == 204


class Typing:
    """`with Typing(chat_id):` the chat shows "typing…" until the block ends (Telegram shows
    it for 5 seconds, so it is sent again every 4)."""

    def __init__(self, chat_id):
        self.chat_id, self.done = chat_id, threading.Event()

    def __enter__(self):
        threading.Thread(target=self._keep, daemon=True).start()

    def __exit__(self, *_exc):
        self.done.set()

    def _keep(self):
        while not self.done.is_set():
            try:
                call("POST", f"{TELEGRAM_ADAPTER_URL}/chats/{self.chat_id}/typing")
            except httpx.HTTPError:
                pass
            self.done.wait(4)


# ---- identity -------------------------------------------------------------------------

def chat_user(chat_id):
    """The chat's user and a short-lived token of theirs: {token, expires_at, user}.
    Raises NotLinked, NotActive, or Unavailable (identity down)."""
    try:
        resp = call("POST", f"{IDENTITY_URL}/telegram/{chat_id}/token")
    except httpx.HTTPError as exc:
        raise Unavailable(f"the identity service is not reachable ({type(exc).__name__})")
    if resp.status_code == 404:
        raise NotLinked()
    if resp.status_code == 403:
        raise NotActive()
    if resp.status_code != 200:
        raise Unavailable(f"identity: {resp.status_code} {_detail(resp)[:200]}")
    return resp.json()


# ---- llm_adapter ----------------------------------------------------------------------

def llm(system, messages, tools):
    """The model's next step: {text, tool_calls, model}."""
    try:
        resp = call("POST", f"{LLM_ADAPTER_URL}/chat", timeout=LLM_WAIT_S,
                    json={"system": system, "messages": messages, "tools": tools})
    except httpx.HTTPError as exc:
        raise Unavailable(f"the LLM adapter is not reachable ({type(exc).__name__})")
    if resp.status_code != 200:
        raise Unavailable(_detail(resp)[:300])
    return resp.json()


# ---- the dashboard's MCP endpoint ------------------------------------------------------
# JSON-RPC over HTTP. Dash keeps no MCP session, so there is no "initialize" first.

def mcp(token, method, params=None):
    try:
        resp = client.post(DASHBOARD_MCP_URL, timeout=60,
                           json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                           headers={"Authorization": f"Bearer {token}",
                                    "Accept": "application/json, text/event-stream"})
    except httpx.HTTPError as exc:
        raise Unavailable(f"the dashboard is not reachable ({type(exc).__name__})")
    if resp.status_code != 200:
        raise Unavailable(f"dashboard: {resp.status_code} {resp.text[:200]}")
    body = resp.text
    if body.startswith(("event:", "data:")):        # a streamed (SSE) answer: its data line
        body = next((line[5:] for line in body.splitlines() if line.startswith("data:")), "{}")
    answer = json.loads(body)
    if "error" in answer:
        raise Unavailable(f"dashboard: {answer['error'].get('message')}")
    return answer["result"]


_tools = {"list": None, "at": 0.0}


def tools(token):
    """The dashboard's tools, as the LLM adapter takes them. The list is the same for every
    user (what a user may do is checked when a tool is called)."""
    if _tools["list"] is None or time.monotonic() - _tools["at"] > TOOLS_CACHE_S:
        listed = mcp(token, "tools/list")["tools"]
        _tools.update(at=time.monotonic(), list=[
            {"name": t["name"], "description": t.get("description") or "",
             "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}} for t in listed])
    return _tools["list"]


_zones = {"names": None, "at": 0.0}


def zone_names(token):
    """{zone id: its name as the dashboard shows it, "<field place> #2"}, from get_field_status;
    {} while the field is not reachable."""
    if _zones["names"] is None or time.monotonic() - _zones["at"] > TOOLS_CACHE_S:
        text, failed, _image = call_tool(token, "get_field_status", {})
        status = {} if failed else json.loads(text)
        if not status.get("field_place") or not status.get("zones"):
            return _zones["names"] or {}
        _zones.update(at=time.monotonic(), names={
            zone: f"{status['field_place']} #{zone.removeprefix('zone')}" for zone in sorted(status["zones"])})
    return _zones["names"]


def call_tool(token, name, arguments):
    """Call a dashboard tool as the token's user: (the text of its result, whether it failed,
    the base64 image it returned, if any)."""
    result = mcp(token, "tools/call", {"name": name, "arguments": arguments})
    text = "\n".join(c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text")
    if result.get("isError"):
        return text, True, None
    text, image = _take_image(text)
    return text, False, image


def _take_image(text):
    """A result {..., "image": {"mime_type", "data"}} (get_history_chart): Dash's MCP gives
    images only to Graph callbacks, so the chart comes inside the JSON. The image is for the
    user; the LLM is told it was shown."""
    if '"image"' not in text:
        return text, None
    try:
        result = json.loads(text)
    except ValueError:
        return text, None
    image = result.get("image") if isinstance(result, dict) else None
    if not isinstance(image, dict) or not image.get("data"):
        return text, None
    result["image"] = "already shown to the user, above your answer"
    return json.dumps(result), image["data"]
