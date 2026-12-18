"""Irrigation control (process-centric): schedules suspend/irrigate windows by composing
identity, command_policy, schedule, scheduler and field adapter, and keeps the field in the
scheduled mode; every change is passed to notification, which tells the linked Telegram chats.
It also sets the rain override of the field simulator (PUT /rain-mode).

Called by the user interfaces (dashboard, and through it the MCP assistant) with the user's
token. Identity is called with that token; the other services with our own service token.
Times are Europe/Rome, 'YYYY-MM-DDTHH:MM'.

Env: IDENTITY_URL, SCHEDULE_URL, SCHEDULER_URL, COMMAND_POLICY_URL, FIELD_ADAPTER_URL, NOTIFICATION_URL.
API docs: http://localhost:5600/docs
"""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from common.auth import user_token
from common.calls import Calls
from common.service import create_app, example, run

PORT = 5600
HTTP_TIMEOUT_S = 5
RECONCILE_S = 10            # how often the field modes are checked


def _url(name, default):
    return os.environ.get(name, default).rstrip("/")


IDENTITY_URL = _url("IDENTITY_URL", "http://localhost:5200")
SCHEDULE_URL = _url("SCHEDULE_URL", "http://localhost:5300")
SCHEDULER_URL = _url("SCHEDULER_URL", "http://localhost:5400")
COMMAND_POLICY_URL = _url("COMMAND_POLICY_URL", "http://localhost:5420")
FIELD_ADAPTER_URL = _url("FIELD_ADAPTER_URL", "http://localhost:5500")
NOTIFICATION_URL = _url("NOTIFICATION_URL", "http://localhost:5900")

log = logging.getLogger("irrigation_control")
services = Calls("irrigation_control", timeout=HTTP_TIMEOUT_S)


# ---- identity and command policy: who the user is, and may they do it
async def current_user(token):
    """{id, email, display_name, role, active}; 401 if the token is invalid, revoked or the user inactive."""
    return await services.call("GET", f"{IDENTITY_URL}/users/me", token=token)


async def allowed(action, token, request=None):
    """Ask command_policy about `action` (schedule.read, schedule.add, schedule.delete, rain.set) for the
    user, with the role identity gives now. Returns (user, the request as the policy cleaned it up);
    if not allowed, the HTTP error the policy says (403 role, 404 unknown zone, 422 invalid)."""
    user = await current_user(token)
    decision = await services.call("POST", f"{COMMAND_POLICY_URL}/check",
                                   json={"action": action, "role": user["role"], "request": request or {}})
    if not decision["allowed"]:
        raise HTTPException(decision["status"], decision["reason"])
    return user, decision["request"]


async def notify(action, windows, user):
    """Tell notification about a change that is done (it answers at once, Telegram is sent in the
    background). Best effort: the change stands even if this fails."""
    by = {"email": user["email"], "display_name": user["display_name"], "role": user["role"]}
    try:
        await services.call("POST", f"{NOTIFICATION_URL}/notify/schedule",
                            json={"action": action, "windows": windows, "by": by})
    except Exception as exc:
        log.warning("schedule %s not notified: %s", action, getattr(exc, "detail", exc))


# ---- keeping the field in the scheduled mode
async def apply_modes():
    """Compare what the scheduler wants now with what the field adapter has published, and push
    only the zones that differ. Returns (modes wanted, zones whose field mode was changed).
    Runs after every change of the schedule (a new window takes effect at once) and every
    RECONCILE_S seconds (windows start and end on time without anyone acting)."""
    wanted, published = await asyncio.gather(services.call("GET", f"{SCHEDULER_URL}/modes"),
                                             services.call("GET", f"{FIELD_ADAPTER_URL}/modes"))
    changed = []
    for zone, mode in wanted["zones"].items():
        target = {"mode": mode["mode"], "until": mode["until"]}
        if published.get(zone) != target:
            await services.call("PUT", f"{FIELD_ADAPTER_URL}/zones/{zone}/mode", json=target)
            changed.append(zone)
    if changed:
        log.info("field modes updated: %s", {z: wanted["zones"][z]["mode"] for z in changed})
    return wanted["zones"], changed


async def reconcile_loop():
    while True:
        try:
            await apply_modes()
        except Exception as exc:      # a lower service not up yet: retry at the next round
            log.warning("reconcile failed: %s", getattr(exc, "detail", exc))
        await asyncio.sleep(RECONCILE_S)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(reconcile_loop())
    yield
    task.cancel()
    await services.aclose()


DESCRIPTION = """\
**Process-centric layer.** Lets users schedule when each zone is irrigated or suspended.
For every change it:

1. checks the user with **identity** and the command with **command_policy**;
2. saves the window in **schedule**;
3. applies the mode computed by **scheduler** through the **field adapter**;
4. tells **notification** about the change.

It also sets the rain override of the field simulator. It is called by the dashboard.

**Access:** a user token (the dashboard session). Viewers can read; operators and admins can also make changes.

**Times:** Europe/Rome, `YYYY-MM-DDTHH:MM`."""

app = create_app(title="Irrigation control", description=DESCRIPTION, lifespan=lifespan)


# ---- schedules
class ScheduleIn(BaseModel):
    zones: list[str] = Field(min_length=1, description="Zones the window applies to, e.g. [\"zone2\"]")
    mode: Literal["suspend", "irrigate"] = Field(
        description="suspend: no irrigation; irrigate: sprinklers on for the whole window. Outside windows: auto")
    repeat: Literal["once", "weekly"] = Field("once", description="once: a single period; weekly: every week")
    start: Optional[str] = Field(None, description="once: YYYY-MM-DDTHH:MM, default now; weekly: HH:MM")
    end: str = Field(description="once: YYYY-MM-DDTHH:MM; weekly: HH:MM (before start = the next day)")
    days: Optional[list[str]] = Field(None, description="weekly only: mon, tue, wed, thu, fri, sat, sun")
    note: Optional[str] = Field(None, description="Why, shown in the calendar")


EXAMPLES = {
    "pause": {"summary": "Pause zone 2 from now until tomorrow at 8:00",
              "value": {"zones": ["zone2"], "mode": "suspend", "end": "2026-12-19T08:00", "note": "frost"}},
    "weekly": {"summary": "Water zone 1 every Monday and Thursday 6:30-6:45",
               "value": {"zones": ["zone1"], "mode": "irrigate", "repeat": "weekly", "days": ["mon", "thu"],
                         "start": "06:30", "end": "06:45"}},
}
# The answers: real ones, made by Anna (operator) at 15:43 on Friday 18 December
BY = {"created_by": "anna.rossi@example.com", "created_at": "2026-12-18T14:43:48Z"}
PAUSE = {"id": 1, "zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
         "end": "2026-12-19T08:00", "days": None, "note": "frost", **BY}
WEEKLY = {"id": 2, "zone": "zone1", "mode": "irrigate", "repeat": "weekly", "start": "06:30", "end": "06:45",
          "days": ["mon", "thu"], "note": None, **BY}
ZONE1_NOW = {"mode": "auto", "until": "2026-12-21T06:30", "next_mode": "irrigate", "window_ids": []}
ZONE2_NOW = {"mode": "suspend", "until": "2026-12-19T08:00", "next_mode": "auto", "window_ids": [1]}
ADDED = example(pause={"windows": [PAUSE], "modes": {"zone2": ZONE2_NOW}, "applied": ["zone2"]},
                weekly={"windows": [WEEKLY], "modes": {"zone1": ZONE1_NOW}, "applied": ["zone1"]},
                status=201)
SCHEDULES = {
    "from": "2026-12-18T00:00", "to": "2026-12-25T00:00",
    "now": {"zone1": ZONE1_NOW, "zone2": ZONE2_NOW,
            "zone3": {"mode": "auto", "until": None, "next_mode": None, "window_ids": []}},
    "timeline": {
        "zone1": [{"start": "2026-12-18T00:00", "end": "2026-12-21T06:30", "mode": "auto", "window_ids": []},
                  {"start": "2026-12-21T06:30", "end": "2026-12-21T06:45", "mode": "irrigate", "window_ids": [2]},
                  {"start": "2026-12-21T06:45", "end": "2026-12-24T06:30", "mode": "auto", "window_ids": []},
                  {"start": "2026-12-24T06:30", "end": "2026-12-24T06:45", "mode": "irrigate", "window_ids": [2]},
                  {"start": "2026-12-24T06:45", "end": "2026-12-25T00:00", "mode": "auto", "window_ids": []}],
        "zone2": [{"start": "2026-12-18T00:00", "end": "2026-12-18T15:43", "mode": "auto", "window_ids": []},
                  {"start": "2026-12-18T15:43", "end": "2026-12-19T08:00", "mode": "suspend", "window_ids": [1]},
                  {"start": "2026-12-19T08:00", "end": "2026-12-25T00:00", "mode": "auto", "window_ids": []}],
        "zone3": [{"start": "2026-12-18T00:00", "end": "2026-12-25T00:00", "mode": "auto", "window_ids": []}]},
    "windows": [   # every occurrence, with the id of its window
        {"window_id": 1, "zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
         "end": "2026-12-19T08:00", "days": None, "note": "frost", **BY},
        {"window_id": 2, "zone": "zone1", "mode": "irrigate", "repeat": "weekly", "start": "2026-12-21T06:30",
         "end": "2026-12-21T06:45", "days": ["mon", "thu"], "note": None, **BY},
        {"window_id": 2, "zone": "zone1", "mode": "irrigate", "repeat": "weekly", "start": "2026-12-24T06:30",
         "end": "2026-12-24T06:45", "days": ["mon", "thu"], "note": None, **BY}],
}
DELETED = {"deleted": {"id": 3, "zone": "zone3", "mode": "suspend", "repeat": "once", "start": "2026-12-19T18:00",
                       "end": "2026-12-20T08:00", "days": None, "note": None, **BY},
           "mode": {"mode": "auto", "until": None, "next_mode": None, "window_ids": []}, "applied": ["zone3"]}


@app.post("/schedules", summary="Schedule a window", status_code=201, tags=["schedules"], responses=ADDED)
async def create_schedule(body: ScheduleIn = Body(openapi_examples=EXAMPLES), token=Depends(user_token)):
    """Adds a suspend or irrigate window on one or more zones and applies it to the field at once (operator
    or admin). The linked Telegram chats are notified."""
    user, checked = await allowed("schedule.add", token, body.model_dump())
    zones = checked["zones"]
    fields = body.model_dump(exclude={"zones"}) | {"start": checked["start"], "created_by": user["email"]}
    # One window per zone, the same fields every time: if the first is accepted, the others are too.
    windows = [await services.call("POST", f"{SCHEDULE_URL}/windows", json=fields | {"zone": zone})
               for zone in zones]
    modes, applied = await apply_modes()
    await notify("added", windows, user)
    return {"windows": windows, "modes": {z: modes[z] for z in zones}, "applied": applied}


@app.get("/schedules", summary="Schedule of a period", tags=["schedules"], responses=example(SCHEDULES))
async def list_schedules(start: Optional[str] = Query(None, alias="from", description="YYYY-MM-DD[THH:MM], default today"),
                         end: Optional[str] = Query(None, alias="to", description="Excluded, default 7 days after from"),
                         zone: Optional[str] = Query(None, description="Only this zone"),
                         token=Depends(user_token)):
    """The calendar of a period (any user): each zone's current mode, the effective modes over time and the
    scheduled windows, with the id needed to delete them."""
    await allowed("schedule.read", token, {"zone": zone})
    zone_only = {"zone": zone} if zone else {}
    period = {k: v for k, v in (("from", start), ("to", end)) if v} | zone_only
    modes, timeline, occurrences = await asyncio.gather(
        services.call("GET", f"{SCHEDULER_URL}/modes", params=zone_only),
        services.call("GET", f"{SCHEDULER_URL}/timeline", params=period),
        services.call("GET", f"{SCHEDULER_URL}/occurrences", params=period),
    )
    return {"from": timeline["from"], "to": timeline["to"], "now": modes["zones"],
            "timeline": timeline["zones"], "windows": occurrences["occurrences"]}


@app.delete("/schedules/{window_id}", summary="Delete a window", tags=["schedules"], responses=example(DELETED))
async def delete_schedule(window_id: int, token=Depends(user_token)):
    """Removes a window, every occurrence if weekly, and applies the change to the field at once (operator
    or admin). The linked Telegram chats are notified."""
    user, _ = await allowed("schedule.delete", token)
    window = await services.call("GET", f"{SCHEDULE_URL}/windows/{window_id}")
    await services.call("DELETE", f"{SCHEDULE_URL}/windows/{window_id}")
    modes, applied = await apply_modes()
    await notify("deleted", [window], user)
    return {"deleted": window, "mode": modes.get(window["zone"]), "applied": applied}


# ---- rain
class RainModeIn(BaseModel):
    mode: Literal["auto", "dry", "rain"] = Field(
        description="auto: it rains when it really rains at the field; dry: no rain; rain: rain on every zone",
        examples=["rain"])


@app.put("/rain-mode", summary="Override the rain", tags=["rain"], responses=example({"rain_mode": "rain"}))
async def set_rain_mode(body: RainModeIn, token=Depends(user_token)):
    """Forces rain or dry weather on the field simulator, or goes back to the real weather (operator or
    admin). Passed on to the field adapter."""
    await allowed("rain.set", token)
    return await services.call("PUT", f"{FIELD_ADAPTER_URL}/rain-mode", json={"mode": body.mode})


if __name__ == "__main__":
    run(app, PORT)
