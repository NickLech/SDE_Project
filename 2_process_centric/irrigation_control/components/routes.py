"""Irrigation control API, called by the user interfaces (dashboard, and through it the
MCP assistant) with the user's token. Times are Europe/Rome, 'YYYY-MM-DDTHH:MM'."""
import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel, Field

from common.auth import user_token
from components import clients, policy
from components.apply import apply_modes

router = APIRouter(tags=["schedules"])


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
              "value": {"zones": ["zone2"], "mode": "suspend", "end": "2026-12-04T08:00"}},
    "weekly": {"summary": "Water zone 1 every Monday and Thursday 6:30-6:45",
               "value": {"zones": ["zone1"], "mode": "irrigate", "repeat": "weekly", "days": ["mon", "thu"],
                         "start": "06:30", "end": "06:45"}},
}


@router.post("/schedules", status_code=201)
async def create_schedule(body: ScheduleIn = Body(openapi_examples=EXAMPLES), token=Depends(user_token)):
    """Schedule a suspend or irrigate window on one or more zones (operator or admin).

    1. identity: who the user is and their current role
    2. command policy: role, zones, window not over already
    3. schedule: store one window per zone
    4. scheduler + field adapter: apply the resulting modes now
    """
    user = await clients.current_user(token)
    checked = await policy.check("schedule.add", user, body.model_dump())
    zones = checked["zones"]
    fields = body.model_dump(exclude={"zones"}) | {"start": checked["start"], "created_by": user["email"]}
    # One window per zone, the same fields every time: if the first is accepted, the others are too.
    windows = [await clients.create_window(fields | {"zone": zone}) for zone in zones]
    modes, applied = await apply_modes()
    return {"windows": windows, "modes": {z: modes[z] for z in zones}, "applied": applied}


@router.get("/schedules")
async def list_schedules(start: Optional[str] = Query(None, alias="from", description="YYYY-MM-DD[THH:MM], default today"),
                         end: Optional[str] = Query(None, alias="to", description="Excluded, default 7 days after from"),
                         zone: Optional[str] = Query(None, description="Only this zone"),
                         token=Depends(user_token)):
    """The schedule of a period, for the calendar (any signed-in user):
    `now` the current mode of each zone, `timeline` the effective modes (overlaps resolved:
    suspend > irrigate > auto) and `windows` what was scheduled, with the id to delete it.

    1. identity: the user  2. command policy  3. scheduler: modes, timeline and occurrences, in parallel
    """
    await policy.check("schedule.read", await clients.current_user(token), {"zone": zone})
    period = {"start": start, "end": end, "zone": zone}
    modes, timeline, occurrences = await asyncio.gather(
        clients.scheduler("modes", zone=zone),
        clients.scheduler("timeline", **period),
        clients.scheduler("occurrences", **period),
    )
    return {"from": timeline["from"], "to": timeline["to"], "now": modes["zones"],
            "timeline": timeline["zones"], "windows": occurrences["occurrences"]}


@router.delete("/schedules/{window_id}")
async def delete_schedule(window_id: int, token=Depends(user_token)):
    """Delete a window, every occurrence of it for a weekly one (operator or admin).

    1. identity  2. command policy  3. schedule: delete  4. scheduler + field adapter: apply now
    """
    await policy.check("schedule.delete", await clients.current_user(token))
    window = await clients.get_window(window_id)
    await clients.delete_window(window_id)
    modes, applied = await apply_modes()
    return {"deleted": window, "mode": modes.get(window["zone"]), "applied": applied}


class RainModeIn(BaseModel):
    mode: Literal["auto", "dry", "rain"] = Field(
        description="auto: it rains when it really rains at the field; dry: no rain; rain: rain on every zone")


@router.put("/rain-mode", tags=["rain"])
async def set_rain_mode(body: RainModeIn, token=Depends(user_token)):
    """Override the rain on every zone, a control of the field simulator (operator or admin).
    It lasts until the mode is set back to auto.

    1. identity  2. command policy  3. field adapter: publish the rain mode
    """
    await policy.check("rain.set", await clients.current_user(token))
    return await clients.set_rain_mode(body.mode)
