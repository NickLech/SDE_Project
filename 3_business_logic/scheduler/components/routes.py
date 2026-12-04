"""Scheduler API. Called by services (irrigation_control), so every route requires a
service token. All times are Europe/Rome wall-clock time, 'YYYY-MM-DDTHH:MM'."""
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from common import localtime
from common.auth import require_service
from components import schedule_client
from components.config import MAX_RANGE_DAYS, ZONES
from components.resolve import horizon, mode_at, occurrences, timeline

router = APIRouter(tags=["scheduler"], dependencies=[Depends(require_service)])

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


@router.get("/modes")
def modes(at: Optional[str] = Query(None, description="Instant, YYYY-MM-DDTHH:MM (Rome). Default: now"),
          zone: Optional[str] = ZONE):
    """Mode of each zone at `at`: auto, suspend or irrigate, the windows giving it, until
    when it lasts and the mode that follows (until/next_mode are null when nothing changes)."""
    zones = _zones(zone)
    at = _time(at, localtime.now())
    windows = schedule_client.windows(start=localtime.fmt(at), zone=zone)
    limit = horizon(windows, at)
    occs = occurrences(windows, at, limit)
    return {
        "at": localtime.fmt(at),
        "zones": {z: _strings(mode_at([o for o in occs if o["zone"] == z], at, limit)) for z in zones},
    }


@router.get("/timeline")
def get_timeline(start: Optional[str] = FROM, end: Optional[str] = TO, zone: Optional[str] = ZONE):
    """Effective mode of each zone over a period, as consecutive segments that cover it
    entirely (auto where no window applies), after resolving overlaps:
    suspend > irrigate > auto."""
    zones = _zones(zone)
    start, end = _period(start, end)
    occs = occurrences(schedule_client.windows(localtime.fmt(start), localtime.fmt(end), zone), start, end)
    return {
        "from": localtime.fmt(start), "to": localtime.fmt(end),
        "zones": {z: [_strings(s) for s in timeline([o for o in occs if o["zone"] == z], start, end)]
                  for z in zones},
    }


@router.get("/occurrences")
def get_occurrences(start: Optional[str] = FROM, end: Optional[str] = TO, zone: Optional[str] = ZONE):
    """Every occurrence of every window in the period (weekly windows expanded), before
    resolving overlaps: what the user scheduled, with the window_id to delete it."""
    zones = _zones(zone)
    start, end = _period(start, end)
    occs = occurrences(schedule_client.windows(localtime.fmt(start), localtime.fmt(end), zone), start, end)
    return {
        "from": localtime.fmt(start), "to": localtime.fmt(end),
        "occurrences": [_strings(o) for o in occs if o["zone"] in zones],
    }
