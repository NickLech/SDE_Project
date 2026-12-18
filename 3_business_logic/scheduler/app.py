"""Scheduler service (business logic): turns the stored windows into the mode of each zone
(auto / suspend / irrigate) at a given time or over a period. The rules are in resolve.py
(pure functions); here they get the windows from the schedule service and answer.
Only services call it (irrigation_control), with a service token. All times are Europe/Rome
wall-clock time, 'YYYY-MM-DDTHH:MM'.

Env: SCHEDULE_URL, ZONES (the zones that exist). API docs: http://localhost:5400/docs
"""
import os
from datetime import timedelta
from typing import Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from common import localtime
from common.auth import require_service
from common.service import create_app, example, run
from common.tokens import create_token
from resolve import horizon, mode_at, occurrences, timeline

PORT = 5400
HTTP_TIMEOUT_S = 3
MAX_RANGE_DAYS = 366            # longest /timeline or /occurrences period
SCHEDULE_URL = os.environ.get("SCHEDULE_URL", "http://localhost:5300").rstrip("/")
ZONES = [z.strip() for z in os.environ.get("ZONES", "zone1,zone2,zone3").split(",") if z.strip()]

Mode = Literal["auto", "suspend", "irrigate"]


# ---- the schedule service
def get_windows(start=None, end=None, zone=None):
    """GET /windows: weekly windows, plus one-off windows overlapping [start, end) (Rome time strings)."""
    params = {k: v for k, v in (("from", start), ("to", end), ("zone", zone)) if v is not None}
    token = create_token("scheduler", "service", 60)    # short-lived, signed with the shared JWT_SECRET
    try:
        resp = httpx.get(f"{SCHEDULE_URL}/windows", params=params, timeout=HTTP_TIMEOUT_S,
                         headers={"Authorization": f"Bearer {token}"})
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"schedule service: {exc}")
    return resp.json()


# ---- answers
class ZoneMode(BaseModel):
    mode: Mode
    until: Optional[str] = Field(description="When the mode changes; null if it does not change")
    next_mode: Optional[Mode] = Field(description="The mode that follows; null if it does not change")
    window_ids: list[int] = Field(description="The windows giving the mode (none in auto)")


class Modes(BaseModel):
    at: str
    zones: dict[str, ZoneMode]


class Segment(BaseModel):
    start: str
    end: str
    mode: Mode
    window_ids: list[int] = Field(description="The windows giving the mode (several if they overlap)")


class Timeline(BaseModel):
    start: str = Field(alias="from")
    end: str = Field(alias="to")
    zones: dict[str, list[Segment]]


class Occurrence(BaseModel):
    window_id: int
    zone: str
    mode: Literal["suspend", "irrigate"]
    repeat: Literal["once", "weekly"]
    start: str = Field(description="This occurrence's start (a weekly window: that day's)")
    end: str
    days: Optional[list[str]]
    note: Optional[str]
    created_by: str
    created_at: str


class Occurrences(BaseModel):
    start: str = Field(alias="from")
    end: str = Field(alias="to")
    occurrences: list[Occurrence]


# ---- API
FROM = Query(None, alias="from", description="Start, YYYY-MM-DD[THH:MM] (Rome). Default: today 00:00")
TO = Query(None, alias="to", description="End, excluded. Default: 7 days after the start")
ZONE = Query(None, description="Only this zone. Default: every zone")


def _time(value, default):
    try:
        return localtime.parse(value) if value else default
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _zones(zone):
    if zone is None:
        return ZONES
    if zone not in ZONES:
        raise HTTPException(404, f"unknown zone '{zone}', zones are {', '.join(ZONES)}")
    return [zone]


def _period(start, end):
    start = _time(start, localtime.now().replace(hour=0, minute=0))
    end = _time(end, start + timedelta(days=7))
    if end <= start:
        raise HTTPException(422, "'to' must be after 'from'")
    if end - start > timedelta(days=MAX_RANGE_DAYS):
        raise HTTPException(422, f"the period can be at most {MAX_RANGE_DAYS} days")
    return start, end


def _strings(item):
    """Datetimes -> 'YYYY-MM-DDTHH:MM' for the JSON answer."""
    return {k: localtime.fmt(v) if hasattr(v, "strftime") else v for k, v in item.items()}


DESCRIPTION = """\
**Business-logic layer.** Turns the stored windows into the mode of each zone (auto, suspend or irrigate),
now or over a period. Where windows overlap, suspend > irrigate > auto.

**Called by:** **irrigation_control**. **Uses:** **schedule** (the windows).

**Access:** a service token.

**Times:** Europe/Rome, `YYYY-MM-DDTHH:MM`."""

app = create_app(title="Scheduler service",
                 description=DESCRIPTION)
router = APIRouter(tags=["scheduler"], dependencies=[Depends(require_service)])

# The examples in /docs, real answers with three windows: zone2 suspended until tomorrow 8:00, zone3 suspended
# tomorrow night, zone1 irrigated every Monday and Thursday 6:30-6:45.
MODES_EXAMPLE = {"at": "2026-12-18T15:43", "zones": {
    "zone1": {"mode": "auto", "until": "2026-12-21T06:30", "next_mode": "irrigate", "window_ids": []},
    "zone2": {"mode": "suspend", "until": "2026-12-19T08:00", "next_mode": "auto", "window_ids": [1]},
    "zone3": {"mode": "auto", "until": "2026-12-19T18:00", "next_mode": "suspend", "window_ids": []}}}
TIMELINE_EXAMPLE = {"from": "2026-12-18T00:00", "to": "2026-12-25T00:00", "zones": {
    "zone1": [{"start": "2026-12-18T00:00", "end": "2026-12-21T06:30", "mode": "auto", "window_ids": []},
              {"start": "2026-12-21T06:30", "end": "2026-12-21T06:45", "mode": "irrigate", "window_ids": [2]},
              {"start": "2026-12-21T06:45", "end": "2026-12-24T06:30", "mode": "auto", "window_ids": []},
              {"start": "2026-12-24T06:30", "end": "2026-12-24T06:45", "mode": "irrigate", "window_ids": [2]},
              {"start": "2026-12-24T06:45", "end": "2026-12-25T00:00", "mode": "auto", "window_ids": []}],
    "zone2": [{"start": "2026-12-18T00:00", "end": "2026-12-18T15:43", "mode": "auto", "window_ids": []},
              {"start": "2026-12-18T15:43", "end": "2026-12-19T08:00", "mode": "suspend", "window_ids": [1]},
              {"start": "2026-12-19T08:00", "end": "2026-12-25T00:00", "mode": "auto", "window_ids": []}],
    "zone3": [{"start": "2026-12-18T00:00", "end": "2026-12-19T18:00", "mode": "auto", "window_ids": []},
              {"start": "2026-12-19T18:00", "end": "2026-12-20T08:00", "mode": "suspend", "window_ids": [3]},
              {"start": "2026-12-20T08:00", "end": "2026-12-25T00:00", "mode": "auto", "window_ids": []}]}}
OCCURRENCES_EXAMPLE = {"from": "2026-12-18T00:00", "to": "2026-12-25T00:00", "occurrences": [
    {"window_id": 1, "zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
     "end": "2026-12-19T08:00", "days": None, "note": "frost", "created_by": "anna.rossi@example.com",
     "created_at": "2026-12-18T14:43:48Z"},
    {"window_id": 3, "zone": "zone3", "mode": "suspend", "repeat": "once", "start": "2026-12-19T18:00",
     "end": "2026-12-20T08:00", "days": None, "note": None, "created_by": "anna.rossi@example.com",
     "created_at": "2026-12-18T14:43:48Z"},
    {"window_id": 2, "zone": "zone1", "mode": "irrigate", "repeat": "weekly", "start": "2026-12-21T06:30",
     "end": "2026-12-21T06:45", "days": ["mon", "thu"], "note": None, "created_by": "anna.rossi@example.com",
     "created_at": "2026-12-18T14:43:48Z"},
    {"window_id": 2, "zone": "zone1", "mode": "irrigate", "repeat": "weekly", "start": "2026-12-24T06:30",
     "end": "2026-12-24T06:45", "days": ["mon", "thu"], "note": None, "created_by": "anna.rossi@example.com",
     "created_at": "2026-12-18T14:43:48Z"}]}


@router.get("/modes", summary="Mode of each zone", responses=example(MODES_EXAMPLE))
def modes(at: Optional[str] = Query(None, description="Instant, YYYY-MM-DDTHH:MM (Rome). Default: now"),
          zone: Optional[str] = ZONE) -> Modes:
    """Each zone's mode at a moment (default now), until when it lasts and what comes next.
    irrigation_control applies it to the field."""
    zones = _zones(zone)
    at = _time(at, localtime.now())
    windows = get_windows(start=localtime.fmt(at), zone=zone)
    limit = horizon(windows, at)
    occs = occurrences(windows, at, limit)
    return {
        "at": localtime.fmt(at),
        "zones": {z: _strings(mode_at([o for o in occs if o["zone"] == z], at, limit)) for z in zones},
    }


@router.get("/timeline", summary="Modes over a period", responses=example(TIMELINE_EXAMPLE))
def get_timeline(start: Optional[str] = FROM, end: Optional[str] = TO, zone: Optional[str] = ZONE) -> Timeline:
    """Each zone's effective mode over a period, as consecutive segments with overlaps resolved. Used for
    the calendar."""
    zones = _zones(zone)
    start, end = _period(start, end)
    occs = occurrences(get_windows(localtime.fmt(start), localtime.fmt(end), zone), start, end)
    return {
        "from": localtime.fmt(start), "to": localtime.fmt(end),
        "zones": {z: [_strings(s) for s in timeline([o for o in occs if o["zone"] == z], start, end)]
                  for z in zones},
    }


@router.get("/occurrences", summary="Windows in a period", responses=example(OCCURRENCES_EXAMPLE))
def get_occurrences(start: Optional[str] = FROM, end: Optional[str] = TO,
                    zone: Optional[str] = ZONE) -> Occurrences:
    """Every occurrence of every window in the period (weekly windows expanded), with the id needed to
    delete it. Used for the calendar."""
    zones = _zones(zone)
    start, end = _period(start, end)
    occs = occurrences(get_windows(localtime.fmt(start), localtime.fmt(end), zone), start, end)
    return {
        "from": localtime.fmt(start), "to": localtime.fmt(end),
        "occurrences": [_strings(o) for o in occs if o["zone"] in zones],
    }


app.include_router(router)

if __name__ == "__main__":
    run(app, PORT)
