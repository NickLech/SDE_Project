"""Notification (process-centric): tells every user with a linked Telegram chat what
changed in the field.

  POST /notify/schedule   a schedule window was added or removed: called by the dashboard,
                          with the user's token, once the change is done
  rain watcher            every WATCH_S seconds it reads the rain of each zone (field
                          adapter); a zone that starts or stops raining is notified

For each change alert_rules decides whether it is worth telling and writes the messages,
identity gives the linked chats (every active user, whatever the role) and
telegram_adapter sends them. Best effort: a message that fails is logged, not retried.

Env: IDENTITY_URL, ALERT_RULES_URL, TELEGRAM_ADAPTER_URL, FIELD_ADAPTER_URL, WATCH_S, PORT,
JWT_SECRET. API docs: http://localhost:5900/docs
"""
import asyncio
import html
import logging
import os
from contextlib import asynccontextmanager
from typing import Literal

import httpx
import uvicorn
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from common.auth import bearer
from common.tokens import COOKIE_NAME, RANK, create_token, secret, token_from

PORT = int(os.environ.get("PORT", 5900))
IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")
ALERT_RULES_URL = os.environ.get("ALERT_RULES_URL", "http://localhost:5410").rstrip("/")
TELEGRAM_ADAPTER_URL = os.environ.get("TELEGRAM_ADAPTER_URL", "http://localhost:5520").rstrip("/")
FIELD_ADAPTER_URL = os.environ.get("FIELD_ADAPTER_URL", "http://localhost:5500").rstrip("/")
WATCH_S = float(os.environ.get("WATCH_S", 10))      # how often the rain is read
PASS_THROUGH = {401, 403, 404, 422}

log = logging.getLogger("notification")
client = httpx.AsyncClient(timeout=10)
place = {"name": None}      # the field's place (OpenWeather), to name the zones; kept by the watcher


# ---- calls to the lower layers: identity's /users/me with the user's token, the rest with ours
async def _call(method, url, token=None, **kwargs):
    headers = {"Authorization": f"Bearer {token or create_token('notification', 'service', 60)}"}
    try:
        resp = await client.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"{url}: {type(exc).__name__}")
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        raise HTTPException(resp.status_code if resp.status_code in PASS_THROUGH else 502, detail)
    return resp.json() if resp.content else None


def _why(exc):
    return getattr(exc, "detail", None) or f"{type(exc).__name__}: {exc}"


def as_html(text):
    """alert_rules' plain text for Telegram: its first line (the title) in bold."""
    title, _, rest = text.partition("\n")
    return f"<b>{html.escape(title, quote=False)}</b>" + (f"\n{html.escape(rest, quote=False)}" if rest else "")


async def broadcast(messages, what):
    """Send each message, in order, to every linked chat."""
    if not messages:
        return
    chats = [user["chat_id"] for user in await _call("GET", f"{IDENTITY_URL}/telegram/recipients")]
    sent, failed = 0, []
    for text in messages:
        results = await asyncio.gather(*[_call("POST", f"{TELEGRAM_ADAPTER_URL}/messages",
                                               json={"chat_id": chat, "text": as_html(text), "html": True})
                                         for chat in chats],
                                       return_exceptions=True)
        errors = [r for r in results if isinstance(r, Exception)]
        failed += errors
        sent += len(results) - len(errors)
    log.info("%s: %d message(s) to %d chat(s), %d sent%s", what, len(messages), len(chats), sent,
             f", {len(failed)} failed ({_why(failed[0])})" if failed else "")


# ---- schedule changes
class ScheduleChange(BaseModel):
    action: Literal["added", "deleted"]
    windows: list[dict] = Field(min_length=1, description="The windows as irrigation_control returned them: "
                                                          "added, one per zone; deleted, the one removed")


async def notify_schedule(change, user):
    try:
        rules = await _call("POST", f"{ALERT_RULES_URL}/rules/schedule", json={
            "action": change.action, "windows": change.windows, "place": place["name"],
            "by": {"email": user["email"], "display_name": user["display_name"], "role": user["role"]}})
        await broadcast(rules["messages"], f"schedule {change.action}")
    except Exception as exc:
        log.warning("schedule %s not notified: %s", change.action, _why(exc))


# ---- rain
async def watch_rain():
    """Read the rain of every zone every WATCH_S seconds and notify what alert_rules says of
    the change. The first reading is only the starting point: nothing is notified."""
    before = None
    while True:
        try:
            field = await _call("GET", f"{FIELD_ADAPTER_URL}/zones")
        except Exception as exc:        # a lower service not up yet: try again at the next round
            log.warning("rain not read: %s", _why(exc))
            await asyncio.sleep(WATCH_S)
            continue
        weather = field.get("field_weather") or {}
        place["name"] = weather.get("location")
        after = {zone: view["rain"] == "on" for zone, view in field["zones"].items()}
        if before is not None and after != before:
            try:
                rules = await _call("POST", f"{ALERT_RULES_URL}/rules/rain", json={
                    "before": before, "after": after, "mode": field.get("rain_mode"),
                    "description": weather.get("description"), "place": place["name"]})
                await broadcast(rules["messages"], "rain")
            except Exception as exc:
                log.warning("rain change not notified: %s", _why(exc))
        before = after
        await asyncio.sleep(WATCH_S)


# ---- API
def user_token(request: Request, _=Depends(bearer)):
    token = token_from(request.headers.get("authorization"), request.cookies.get(COOKIE_NAME))
    if not token:
        raise HTTPException(401, "missing token")
    return token


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(watch_rain())
    yield
    task.cancel()
    await client.aclose()


app = FastAPI(title="Notification",
              description="Sends the changes of the field (schedule, rain) to every linked Telegram chat. "
                          "POST /notify/schedule needs a user token (operator or admin).",
              lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/notify/schedule", status_code=202)
async def schedule_changed(change: ScheduleChange, background: BackgroundTasks, token=Depends(user_token)):
    """Notify a change of the schedule. Only operators and admins, who can change the schedule,
    may (checked with identity), so a viewer cannot send a fake one. It answers at once; the
    messages go out in the background, to every linked chat (the author's too)."""
    user = await _call("GET", f"{IDENTITY_URL}/users/me", token=token)
    if RANK.get(user["role"], 0) < RANK["operator"]:
        raise HTTPException(403, f"requires role operator (you are {user['role']})")
    background.add_task(notify_schedule, change, user)
    return {"status": "queued"}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)     # not a line for every reading
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing
    uvicorn.run(app, host="0.0.0.0", port=PORT)
