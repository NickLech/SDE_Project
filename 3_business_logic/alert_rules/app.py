"""Alert rules (business logic): which changes deserve a notification, and its text.

Stateless: the notification service describes a change and gets back the messages to
send, none if it is not worth telling. Messages are plain text, times Europe/Rome, zones
named like the dashboard's cards ("<place> #2").

  POST /rules/schedule   a schedule window was added or removed
  POST /rules/rain       the rain of each zone at two consecutive readings

API docs: http://localhost:5410/docs
"""
from datetime import datetime, time
from typing import Literal, Optional

from fastapi import Body, Depends
from pydantic import BaseModel, Field, model_validator

from common.auth import require_service
from common.service import create_app, run

PORT = 5410
MODES = {"suspend": "⏸ Suspend", "irrigate": "💧 Irrigate"}


# ---- input
class Window(BaseModel):
    """A schedule window, as the schedule service gives it."""
    zone: str
    mode: Literal["suspend", "irrigate"]
    repeat: Literal["once", "weekly"]
    start: str = Field(description="once: YYYY-MM-DDTHH:MM; weekly: HH:MM")
    end: str = Field(description="once: YYYY-MM-DDTHH:MM; weekly: HH:MM (before start = the next day)")
    days: Optional[list[str]] = Field(None, description="weekly only: mon, tue...")
    note: Optional[str] = None

    @model_validator(mode="after")
    def _check(self):
        parse = time.fromisoformat if self.repeat == "weekly" else datetime.fromisoformat
        for value in (self.start, self.end):
            try:
                parse(value)
            except ValueError:
                raise ValueError(f"'{value}' is not a {'HH:MM' if self.repeat == 'weekly' else 'YYYY-MM-DDTHH:MM'}")
        return self


class Actor(BaseModel):
    email: str
    display_name: Optional[str] = None
    role: Literal["viewer", "operator", "admin"]


class ScheduleChange(BaseModel):
    action: Literal["added", "deleted"]
    windows: list[Window] = Field(min_length=1, description="added: one per zone, the same fields; deleted: one")
    by: Actor = Field(description="Who made the change")
    place: Optional[str] = Field(None, description="The field's place, to name the zones")


class RainChange(BaseModel):
    before: dict[str, bool] = Field(description="Raining on each zone at the previous reading")
    after: dict[str, bool] = Field(description="And at this one")
    mode: Optional[Literal["auto", "dry", "rain"]] = Field(
        None, description="Rain mode: auto follows OpenWeather, dry and rain are forced from the dashboard")
    description: Optional[str] = Field(None, description="OpenWeather's conditions at the field, e.g. light rain")
    place: Optional[str] = Field(None, description="The field's place, to name the zones")


class Messages(BaseModel):
    messages: list[str] = Field(description="Plain text, the first line the title; none: nothing to tell")


# ---- text
def zones_text(zones, place, every=()):
    """The zones by name, or "all zones" when they are all of `every` (2 or more)."""
    if len(every) > 1 and set(zones) >= set(every):
        return "all zones"
    return ", ".join(f"{place or 'Zone'} #{zone.removeprefix('zone')}" for zone in sorted(zones))


def _day(at):
    return f"{at:%a} {at.day} {at:%b %H:%M}"         # Sat 5 Dec 14:00


def when(window):
    """Sat 5 Dec 14:00 → 18:00, Sat 5 Dec 14:00 → Sun 6 Dec 08:00 or Every Mon, Thu 06:30 → 06:45."""
    if window.repeat == "weekly":
        days = ", ".join(day.capitalize() for day in window.days or [])
        next_day = " (next day)" if window.end <= window.start else ""
        return f"Every {days} {window.start} → {window.end}{next_day}"
    start, end = datetime.fromisoformat(window.start), datetime.fromisoformat(window.end)
    return f"{_day(start)} → {end:%H:%M}" if end.date() == start.date() else f"{_day(start)} → {_day(end)}"


# ---- API
app = create_app(title="Alert rules",
                 description="Decides which changes are notified and writes the messages. Every route except "
                             "/health needs a service token (`python -m common.tokens <name>`).")
service = [Depends(require_service)]

SCHEDULE_EXAMPLE = {"added": {"summary": "Zone 2 paused until tomorrow 8:00", "value": {
    "action": "added", "place": "Trento", "by": {"email": "anna@example.com", "display_name": "Anna", "role": "operator"},
    "windows": [{"zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-05T14:00",
                 "end": "2026-12-06T08:00", "note": "frost"}]}}}
RAIN_EXAMPLE = {"started": {"summary": "Rain on every zone", "value": {
    "before": {"zone1": False, "zone2": False, "zone3": False}, "after": {"zone1": True, "zone2": True, "zone3": True},
    "mode": "auto", "description": "light rain", "place": "Trento"}}}


@app.post("/rules/schedule", dependencies=service)
def schedule_rule(change: ScheduleChange = Body(openapi_examples=SCHEDULE_EXAMPLE)) -> Messages:
    """Every change of the schedule is notified: one message per group of windows with the
    same fields (one window per zone when added together)."""
    groups = {}
    for window in change.windows:
        groups.setdefault(window.model_dump_json(exclude={"zone"}), []).append(window)
    who = f"{change.by.display_name or change.by.email} ({change.by.role})"
    title = "🗓 Schedule added" if change.action == "added" else "🗑 Schedule removed"
    messages = []
    for windows in groups.values():
        first = windows[0]
        lines = [f"{title} by {who}", f"{MODES[first.mode]} · {zones_text([w.zone for w in windows], change.place)}",
                 when(first)] + ([f"📝 {first.note}"] if first.note else [])
        messages.append("\n".join(lines))
    return {"messages": messages}


@app.post("/rules/rain", dependencies=service)
def rain_rule(change: RainChange = Body(openapi_examples=RAIN_EXAMPLE)) -> Messages:
    """A zone that starts or stops raining is notified, with the cause: OpenWeather in auto,
    the forced rain mode otherwise. A zone missing from `before` (first reading) is not."""
    started = [zone for zone, on in change.after.items() if on and change.before.get(zone) is False]
    stopped = [zone for zone, on in change.after.items() if not on and change.before.get(zone) is True]
    if change.mode in (None, "auto"):
        cause = f"OpenWeather: {change.description}" if change.description else "OpenWeather"
    else:
        cause = f"Rain mode forced to {change.mode}"
    messages = [f"{icon} Rain {what} · {zones_text(zones, change.place, change.after)}\n{cause}"
                for icon, what, zones in (("🌧", "started", started), ("☀️", "stopped", stopped)) if zones]
    return {"messages": messages}


if __name__ == "__main__":
    run(app, PORT)
