"""Alert rules (business logic): which changes deserve a notification, and its text.

Stateless: the notification service describes a change and gets back the messages to
send, none if it is not worth telling. Messages are plain text: a title, a sentence, then
"Label: value" lines; times Europe/Rome, zones named like the dashboard's cards ("<place> #2").

  POST /rules/schedule   a schedule window was added or removed
  POST /rules/rain       the rain of each zone at two consecutive readings

API docs: http://localhost:5410/docs
"""
from datetime import datetime, time
from typing import Literal, Optional

from fastapi import Body, Depends
from pydantic import BaseModel, Field, model_validator

from common.auth import require_service
from common.service import create_app, example, run

PORT = 5410
ADDED = {"suspend": "suspended irrigation", "irrigate": "scheduled irrigation"}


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
    messages: list[str] = Field(description='Plain text: the title, a sentence, then "Label: value" lines; '
                                            'none: nothing to tell')


# ---- text
def zones_text(zones, place):
    return ", ".join(f"{place or 'Zone'} #{zone.removeprefix('zone')}" for zone in sorted(zones))


def message(title, sentence, fields):
    """Title, sentence, then a "Label: value" line per field that has a value."""
    return f"{title}\n\n{sentence}\n\n" + "\n".join(f"{label}: {value}" for label, value in fields if value)


def window_fields(window):
    """Repeat (weekly only), Start and End: Sat 5 Dec, 14:00, or 06:30 every week."""
    if window.repeat == "weekly":
        days = ", ".join(day.capitalize() for day in window.days or [])
        next_day = " (next day)" if window.end <= window.start else ""
        return [("Repeat", f"Every {days}"), ("Start", window.start), ("End", window.end + next_day)]
    day = lambda value: f"{datetime.fromisoformat(value):%a %-d %b, %H:%M}"
    return [("Start", day(window.start)), ("End", day(window.end))]


# ---- API
DESCRIPTION = """\
**Business-logic layer.** Decides which changes of the field deserve a notification, and writes the messages.

**Called by:** **notification**.

**Access:** a service token."""

app = create_app(title="Alert rules",
                 description=DESCRIPTION)
service = [Depends(require_service)]

SCHEDULE_EXAMPLE = {"added": {"summary": "Zone 2 paused until tomorrow 8:00", "value": {
    "action": "added", "place": "Trento",
    "by": {"email": "anna.rossi@example.com", "display_name": "Anna Rossi", "role": "operator"},
    "windows": [{"zone": "zone2", "mode": "suspend", "repeat": "once", "start": "2026-12-18T15:43",
                 "end": "2026-12-19T08:00", "note": "frost"}]}}}
RAIN_EXAMPLE = {"started": {"summary": "Rain on every zone", "value": {
    "before": {"zone1": False, "zone2": False, "zone3": False}, "after": {"zone1": True, "zone2": True, "zone3": True},
    "mode": "auto", "description": "light rain", "place": "Trento"}}}


@app.post("/rules/schedule", summary="Messages for a schedule change", dependencies=service, responses=example(
    {"messages": ["Schedule changed\n\nAnna Rossi (operator) suspended irrigation.\n\nZones: Trento #2\n"
                  "Start: Fri 18 Dec, 15:43\nEnd: Sat 19 Dec, 08:00\nNote: frost"]}))
def schedule_rule(change: ScheduleChange = Body(openapi_examples=SCHEDULE_EXAMPLE)) -> Messages:
    """One message for every window added or removed (windows added together on several zones share one)."""
    groups = {}
    for window in change.windows:
        groups.setdefault(window.model_dump_json(exclude={"zone"}), []).append(window)
    who = f"{change.by.display_name or change.by.email} ({change.by.role})"
    messages = []
    for windows in groups.values():
        first, zones = windows[0], zones_text([w.zone for w in windows], change.place)
        if change.action == "added":
            sentence, fields = f"{who} {ADDED[first.mode]}.", [("Zones", zones)]
        else:
            sentence, fields = f"{who} removed an irrigation window.", [("Mode", first.mode.capitalize()), ("Zones", zones)]
        messages.append(message("Schedule changed", sentence, fields + window_fields(first) + [("Note", first.note)]))
    return {"messages": messages}


@app.post("/rules/rain", summary="Messages for a rain change", dependencies=service, responses=example(
    {"messages": ["Rain started\n\nIt started raining on the field.\n\n"
                  "Zones: Trento #1, Trento #2, Trento #3\nCause: OpenWeather, light rain"]}))
def rain_rule(change: RainChange = Body(openapi_examples=RAIN_EXAMPLE)) -> Messages:
    """One message when rain starts and one when it stops on some zones, with the cause: the real weather
    or the forced rain mode."""
    started = [zone for zone, on in change.after.items() if on and change.before.get(zone) is False]
    stopped = [zone for zone, on in change.after.items() if not on and change.before.get(zone) is True]
    if change.mode in (None, "auto"):
        cause = f"OpenWeather, {change.description}" if change.description else "OpenWeather"
    else:
        cause = f"Rain mode set to {change.mode}"
    messages = [message(f"Rain {what}", f"It {what} raining on the field.",
                        [("Zones", zones_text(zones, change.place)), ("Cause", cause)])
                for what, zones in (("started", started), ("stopped", stopped)) if zones]
    return {"messages": messages}


if __name__ == "__main__":
    run(app, PORT)
