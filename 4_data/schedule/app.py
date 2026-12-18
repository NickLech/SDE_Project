"""Schedule service (data layer): the suspend/irrigate windows of each zone (see schema.sql).
Only services call it, with a service token: irrigation_control writes (it has already checked
the user's role and passes the user's email in created_by), the scheduler reads.
API docs: http://localhost:5300/docs
"""
from datetime import time
from pathlib import Path
from typing import Literal, Optional

from fastapi import Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from common import db, localtime
from common.auth import require_service
from common.service import create_app, example, run

PORT = 5300
DB_PATH = "/data/schedule.db"
SCHEMA = Path(__file__).resolve().parent / "schema.sql"
DB = db.database(DB_PATH)

Mode = Literal["suspend", "irrigate"]
Repeat = Literal["once", "weekly"]
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def local_datetime(value):
    """Any accepted date-time (see common.localtime.parse) -> 'YYYY-MM-DDTHH:MM' in Rome time."""
    return localtime.fmt(localtime.parse(value))


def clock(value):
    try:
        return time.fromisoformat(value).strftime("%H:%M")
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
        "value": {"zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
                  "end": "2026-12-19T08:00", "note": "frost", "created_by": "anna.rossi@example.com"},
    },
    "weekly": {
        "summary": "Irrigate zone 1 every Monday and Thursday 6:30-6:45",
        "value": {"zone": "zone1", "mode": "irrigate", "repeat": "weekly", "days": ["mon", "thu"],
                  "start": "06:30", "end": "06:45", "created_by": "anna.rossi@example.com"},
    },
}
# The answers: the windows as stored
ONCE = {"id": 1, "zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
        "end": "2026-12-19T08:00", "days": None, "note": "frost", "created_by": "anna.rossi@example.com",
        "created_at": "2026-12-18T14:43:48Z"}
WEEKLY = {"id": 2, "zone": "zone1", "mode": "irrigate", "repeat": "weekly", "start": "06:30", "end": "06:45",
          "days": ["mon", "thu"], "note": None, "created_by": "anna.rossi@example.com",
          "created_at": "2026-12-18T14:43:48Z"}


def window_out(row):
    return {"id": row["id"], "zone": row["zone"], "mode": row["mode"], "repeat": row["repeat"],
            "start": row["start_at"], "end": row["end_at"], "days": row["days"].split(",") if row["days"] else None,
            "note": row["note"], "created_by": row["created_by"], "created_at": row["created_at"]}


def _get(conn, window_id):
    row = conn.execute("SELECT * FROM windows WHERE id = ?", (window_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "window not found")
    return row


DESCRIPTION = """\
**Data layer.** Stores the suspend and irrigate windows of each zone. Outside every window a zone is in auto.

**Called by:** **irrigation_control** (adds, reads and deletes windows) and **scheduler** (reads them to work
out each zone's mode).

**Access:** a service token.

**Times:** Europe/Rome."""

app = create_app(title="Schedule service",
                 description=DESCRIPTION)
service = [Depends(require_service)]


@app.get("/windows", summary="List windows", tags=["windows"], dependencies=service,
         responses=example([ONCE, WEEKLY]))
def list_windows(zone: Optional[str] = None,
                 start: Optional[str] = Query(None, alias="from", description="once windows ending after this"),
                 end: Optional[str] = Query(None, alias="to", description="once windows starting before this"),
                 conn=DB):
    """The stored windows, optionally of one zone. `from` and `to` keep only the one-off windows in that
    period; weekly windows are always included."""
    sql, args = "SELECT * FROM windows WHERE 1=1", []
    try:
        if zone:
            sql, args = sql + " AND zone = ?", args + [zone]
        if start:
            sql, args = sql + " AND (repeat = 'weekly' OR end_at > ?)", args + [local_datetime(start)]
        if end:
            sql, args = sql + " AND (repeat = 'weekly' OR start_at < ?)", args + [local_datetime(end)]
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return [window_out(r) for r in conn.execute(sql + " ORDER BY id", args)]


@app.get("/windows/{window_id}", summary="Get a window", tags=["windows"], dependencies=service,
         responses=example(ONCE))
def get_window(window_id: int, conn=DB):
    """One window, e.g. to describe it before deleting it."""
    return window_out(_get(conn, window_id))


@app.post("/windows", summary="Add a window", status_code=201, tags=["windows"], dependencies=service,
          responses=example(ONCE, 201))
def create_window(body: NewWindow = Body(openapi_examples=EXAMPLES), conn=DB):
    """Stores a window for one zone, with the email of the user who asked."""
    cur = conn.execute(
        "INSERT INTO windows (zone, mode, repeat, start_at, end_at, days, note, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (body.zone, body.mode, body.repeat, body.start, body.end,
         ",".join(body.days) if body.days else None, body.note, body.created_by))
    return window_out(_get(conn, cur.lastrowid))


@app.delete("/windows/{window_id}", summary="Delete a window", status_code=204, tags=["windows"], dependencies=service)
def delete_window(window_id: int, conn=DB):
    """Deletes a window, every occurrence if weekly."""
    _get(conn, window_id)
    conn.execute("DELETE FROM windows WHERE id = ?", (window_id,))


if __name__ == "__main__":
    db.init(DB_PATH, SCHEMA)
    run(app, PORT)
