"""Notification (process-centric): tells every user with a linked Telegram chat what
changed in the field.

  POST /notify/schedule   a schedule window was added or removed: called by irrigation_control,
                          with its service token, once the change is done
  rain watcher            every WATCH_S seconds it reads the rain of each zone (field
                          adapter); a zone that starts or stops raining is notified

For each change alert_rules decides whether it is worth telling and writes the messages,
identity gives the linked chats (every active user, whatever the role) and
telegram_adapter sends them. Best effort: a message that fails is logged, not retried.

Env: IDENTITY_URL, ALERT_RULES_URL, TELEGRAM_ADAPTER_URL, FIELD_ADAPTER_URL.
API docs: http://localhost:5900/docs
"""
import asyncio
import html
import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import BackgroundTasks, Body, Depends
from pydantic import BaseModel, Field

from common.auth import require_service
from common.calls import Calls
from common.service import create_app, example, run

PORT = 5900
WATCH_S = 10                # how often the rain is read
IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")
ALERT_RULES_URL = os.environ.get("ALERT_RULES_URL", "http://localhost:5410").rstrip("/")
TELEGRAM_ADAPTER_URL = os.environ.get("TELEGRAM_ADAPTER_URL", "http://localhost:5520").rstrip("/")
FIELD_ADAPTER_URL = os.environ.get("FIELD_ADAPTER_URL", "http://localhost:5500").rstrip("/")

log = logging.getLogger("notification")
services = Calls("notification", timeout=10)
place = {"name": None}      # the field's place (OpenWeather), to name the zones; kept by the watcher


def _why(exc):
    return getattr(exc, "detail", None) or f"{type(exc).__name__}: {exc}"


def as_html(text):
    """alert_rules' plain text for Telegram: its first line (the title) and the values of its
    "Label: value" lines in bold."""
    title, _, rest = html.escape(text, quote=False).partition("\n")
    rest = re.sub(r"(?m)^([^:\n]{1,40}): (.+)$", r"\1: <b>\2</b>", rest)
    return f"<b>{title}</b>" + (f"\n{rest}" if rest else "")


async def broadcast(messages, what):
    """Send each message, in order, to every linked chat."""
    if not messages:
        return
    chats = [user["chat_id"] for user in await services.call("GET", f"{IDENTITY_URL}/telegram/recipients")]
    sent, failed = 0, []
    for text in messages:
        results = await asyncio.gather(*[services.call("POST", f"{TELEGRAM_ADAPTER_URL}/messages",
                                                       json={"chat_id": chat, "text": as_html(text), "html": True})
                                         for chat in chats],
                                       return_exceptions=True)
        errors = [r for r in results if isinstance(r, Exception)]
        failed += errors
        sent += len(results) - len(errors)
    log.info("%s: %d message(s) to %d chat(s), %d sent%s", what, len(messages), len(chats), sent,
             f", {len(failed)} failed ({_why(failed[0])})" if failed else "")


# ---- schedule changes
class Author(BaseModel):
    email: str
    display_name: Optional[str] = None
    role: Literal["viewer", "operator", "admin"]


class ScheduleChange(BaseModel):
    action: Literal["added", "deleted"]
    windows: list[dict] = Field(min_length=1, description="The windows as the schedule service gave them: "
                                                          "added, one per zone; deleted, the one removed")
    by: Author = Field(description="The user who made the change")


async def notify_schedule(change):
    try:
        rules = await services.call("POST", f"{ALERT_RULES_URL}/rules/schedule",
                                    json=change.model_dump() | {"place": place["name"]})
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
            field = await services.call("GET", f"{FIELD_ADAPTER_URL}/zones")
        except Exception as exc:        # a lower service not up yet: try again at the next round
            log.warning("rain not read: %s", _why(exc))
            await asyncio.sleep(WATCH_S)
            continue
        weather = field.get("field_weather") or {}
        place["name"] = weather.get("location")
        after = {zone: view["rain"] == "on" for zone, view in field["zones"].items()}
        if before is not None and after != before:
            try:
                rules = await services.call("POST", f"{ALERT_RULES_URL}/rules/rain", json={
                    "before": before, "after": after, "mode": field.get("rain_mode"),
                    "description": weather.get("description"), "place": place["name"]})
                await broadcast(rules["messages"], "rain")
            except Exception as exc:
                log.warning("rain change not notified: %s", _why(exc))
        before = after
        await asyncio.sleep(WATCH_S)


# ---- API
@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(watch_rain())
    yield
    task.cancel()
    await services.aclose()


DESCRIPTION = """\
**Process-centric layer.** Tells every user with a linked Telegram chat what changed in the field:

1. gets the change: a schedule change from **irrigation_control**, or a rain change it sees by watching the
**field adapter**;
2. asks **alert_rules** whether to notify it, and for the messages;
3. gets the linked chats from **identity**;
4. sends the messages through **telegram_adapter**.

**Access:** a service token."""

app = create_app(title="Notification",
                 description=DESCRIPTION,
                 lifespan=lifespan)


EXAMPLE = {"added": {"summary": "Anna suspended zone 2 until tomorrow 8:00", "value": {
    "action": "added",
    "windows": [{"id": 1, "zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
                 "end": "2026-12-19T08:00", "days": None, "note": "frost", "created_by": "anna.rossi@example.com",
                 "created_at": "2026-12-18T14:43:48Z"}],
    "by": {"email": "anna.rossi@example.com", "display_name": "Anna Rossi", "role": "operator"}}}}


@app.post("/notify/schedule", summary="Notify a schedule change", status_code=202, dependencies=[Depends(require_service)],
          responses=example({"status": "queued"}, 202))
async def schedule_changed(background: BackgroundTasks, change: ScheduleChange = Body(openapi_examples=EXAMPLE)):
    """Called by irrigation_control after a window is added or removed. It answers at once; the messages
    are sent in the background."""
    background.add_task(notify_schedule, change)
    return {"status": "queued"}


if __name__ == "__main__":
    run(app, PORT)
