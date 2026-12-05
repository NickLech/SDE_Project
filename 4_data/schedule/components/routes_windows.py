"""CRUD of schedule windows. Only services call it (irrigation_control writes, the
scheduler reads), so every route requires a service token. The calling service
has already checked the user's role and passes the user's email in created_by.
"""
from datetime import time
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, model_validator

from common import localtime
from common.auth import require_service
from components.db import get_db, window_out

router = APIRouter(tags=["windows"], dependencies=[Depends(require_service)])

Mode = Literal["suspend", "irrigate"]
Repeat = Literal["once", "weekly"]
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CLOCK_FMT = "%H:%M"


def local_datetime(value):
    """Any accepted date-time (see common.localtime.parse) -> 'YYYY-MM-DDTHH:MM' in Rome time."""
    return localtime.fmt(localtime.parse(value))


def clock(value):
    try:
        return time.fromisoformat(value).strftime(CLOCK_FMT)
    except (TypeError, ValueError):
        raise ValueError(f"'{value}' is not a time of day, expected HH:MM (Europe/Rome)")


class NewWindow(BaseModel):
    zone: str = Field(min_length=1, description="Zone name, e.g. zone1")
    mode: Mode = Field(description="suspend: no irrigation; irrigate: sprinklers on for the whole window")
    repeat: Repeat = Field("once", description="once: a single period; weekly: every week on `days`")
    start: str = Field(description="once: YYYY-MM-DDTHH:MM; weekly: HH:MM (Europe/Rome)")
    end: str = Field(description="once: after start; weekly: HH:MM, before start = ends the next day")
    days: Optional[list[str]] = Field(None, description="weekly only: mon, tue, wed, thu, fri, sat, sun")
    note: Optional[str] = None
    created_by: str = Field(min_length=1, description="Email of the user who asked for the window")

    @model_validator(mode="after")
    def _check(self):
        if self.repeat == "once":
            if self.days:
                raise ValueError("days is only for weekly windows")
            self.start, self.end, self.days = local_datetime(self.start), local_datetime(self.end), None
            if self.end <= self.start:     # same fixed format, so text order is time order
                raise ValueError("end must be after start")
        else:
            days = {d.strip().lower() for d in self.days or []}
            if not days:
                raise ValueError("a weekly window needs at least one day")
            if days - set(DAYS):
                raise ValueError(f"unknown days {sorted(days - set(DAYS))}, use {', '.join(DAYS)}")
            self.days = sorted(days, key=DAYS.index)
            self.start, self.end = clock(self.start), clock(self.end)
            if self.start == self.end:
                raise ValueError("start and end must differ")
        return self


EXAMPLES = {
    "pause": {
        "summary": "Suspend zone 2 until tomorrow at 8:00",
        "value": {"zone": "zone2", "mode": "suspend", "repeat": "once",
                  "start": "2026-12-03T18:00", "end": "2026-12-04T08:00", "created_by": "operator@example.com"},
    },
    "weekly": {
        "summary": "Irrigate zone 1 every Monday and Thursday 6:30-6:45",
        "value": {"zone": "zone1", "mode": "irrigate", "repeat": "weekly", "days": ["mon", "thu"],
                  "start": "06:30", "end": "06:45", "created_by": "operator@example.com"},
    },
}


def _get(db, window_id):
    row = db.execute("SELECT * FROM windows WHERE id = ?", (window_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "window not found")
    return row


@router.get("/windows")
def list_windows(zone: Optional[str] = None, mode: Optional[Mode] = None, repeat: Optional[Repeat] = None,
                 start: Optional[str] = Query(None, alias="from", description="once windows ending after this"),
                 end: Optional[str] = Query(None, alias="to", description="once windows starting before this"),
                 db=Depends(get_db)):
    """Windows matching the filters. `from`/`to` (YYYY-MM-DD[THH:MM], Rome time) keep the
    one-off windows overlapping that period; weekly windows are always returned."""
    sql, args = "SELECT * FROM windows WHERE 1=1", []
    for column, value in (("zone", zone), ("mode", mode), ("repeat", repeat)):
        if value:
            sql += f" AND {column} = ?"
            args.append(value)
    try:
        if start:
            sql += " AND (repeat = 'weekly' OR end_at > ?)"
            args.append(local_datetime(start))
        if end:
            sql += " AND (repeat = 'weekly' OR start_at < ?)"
            args.append(local_datetime(end))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return [window_out(r) for r in db.execute(sql + " ORDER BY id", args)]


@router.get("/windows/{window_id}")
def get_window(window_id: int, db=Depends(get_db)):
    return window_out(_get(db, window_id))


@router.post("/windows", status_code=201)
def create_window(body: NewWindow = Body(openapi_examples=EXAMPLES), db=Depends(get_db)):
    cur = db.execute(
        "INSERT INTO windows (zone, mode, repeat, start_at, end_at, days, note, created_by)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (body.zone, body.mode, body.repeat, body.start, body.end,
         ",".join(body.days) if body.days else None, body.note, body.created_by),
    )
    return window_out(_get(db, cur.lastrowid))


@router.delete("/windows/{window_id}", status_code=204)
def delete_window(window_id: int, db=Depends(get_db)):
    _get(db, window_id)
    db.execute("DELETE FROM windows WHERE id = ?", (window_id,))
    return Response(status_code=204)
