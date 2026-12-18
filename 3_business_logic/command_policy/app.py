"""Command policy (business logic): may this user give this command, and does it make sense?

Stateless: irrigation_control describes a command (the action, the user's role as identity
gives it, the request) and gets back a decision, which it enforces:

  POST /check   {action, role, request} -> {allowed: true, request}  the request, cleaned up
                                        or {allowed: false, status, reason}  status is the
                                           HTTP error the caller should get: 403 role,
                                           404 unknown zone, 422 invalid request

Actions and their rules:
  schedule.read     any signed-in role; the zone, if given, must exist
  schedule.add      operator or admin; known zones (duplicates removed); once: the window
                    must not be over already, its start defaults to now; weekly: a start time
  schedule.delete   operator or admin
  rain.set          operator or admin (the rain override of the field simulator)

Env: ZONES (the zones that exist). API docs: http://localhost:5420/docs
"""
import os
from typing import Literal, Optional

from fastapi import Body, Depends
from pydantic import BaseModel, Field

from common import localtime
from common.auth import require_service
from common.service import create_app, example, run
from common.tokens import RANK

PORT = 5420
ZONES = [z.strip() for z in os.environ.get("ZONES", "zone1,zone2,zone3").split(",") if z.strip()]
MIN_ROLE = {"schedule.read": "viewer", "schedule.add": "operator", "schedule.delete": "operator",
            "rain.set": "operator"}


class Denied(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status, self.reason = status, reason


class Command(BaseModel):
    action: Literal[tuple(MIN_ROLE)]
    role: Literal["viewer", "operator", "admin"] = Field(description="The user's current role (identity)")
    request: dict = Field(default_factory=dict, description="The command's fields: schedule.read {zone}; "
                                                            "schedule.add {zones, repeat, start, end, ...}")


class Decision(BaseModel):
    allowed: bool
    request: Optional[dict] = Field(None, description="Allowed: the request, cleaned up")
    status: Optional[int] = Field(None, description="Not allowed: the HTTP error the caller should give, "
                                                    "403 role, 404 unknown zone, 422 invalid request")
    reason: Optional[str] = Field(None, description="Not allowed: why")


EXAMPLES = {
    "add": {"summary": "An operator pauses zone 2 until tomorrow at 8:00",
            "value": {"action": "schedule.add", "role": "operator",
                      "request": {"zones": ["zone2", "zone2"], "mode": "suspend", "repeat": "once", "end": "2026-12-19T08:00"}}},
    "denied": {"summary": "A viewer tries to delete a window",
               "value": {"action": "schedule.delete", "role": "viewer"}},
}


# ---- the rules
def _role(role, action):
    needed = MIN_ROLE[action]
    if RANK.get(role, 0) < RANK[needed]:
        raise Denied(403, f"requires role {needed} (you are {role})")


def _zone(zone):
    if zone not in ZONES:
        raise Denied(404, f"unknown zone '{zone}', zones are {', '.join(ZONES)}")


def _new_window(request):
    """Known zones, duplicates removed; a one-off window not over already, starting now if no
    start is given; a weekly window with a start time."""
    zones = list(dict.fromkeys(request.get("zones") or []))
    if not zones:
        raise Denied(422, "no zone given")
    for zone in zones:
        _zone(zone)
    start = request.get("start")
    if request.get("repeat", "once") == "once":
        now = localtime.now()
        try:
            begin = localtime.parse(start) if start else now
            end = localtime.parse(request.get("end"))
        except ValueError as exc:
            raise Denied(422, str(exc))
        if end <= now:
            raise Denied(422, f"the window ends in the past ({localtime.fmt(end)}, now is {localtime.fmt(now)})")
        start = localtime.fmt(begin)
    elif not start:
        raise Denied(422, "a weekly window needs a start time (HH:MM)")
    return {**request, "zones": zones, "start": start}


def decide(command):
    _role(command.role, command.action)
    request = command.request
    if command.action == "schedule.read" and request.get("zone") is not None:
        _zone(request["zone"])
    if command.action == "schedule.add":
        request = _new_window(request)
    return request


# ---- API
DESCRIPTION = """\
**Business-logic layer.** Decides whether a user may run a command and whether the command makes sense: the
role is high enough, the zones exist, the times are valid and not already past.

**Called by:** **irrigation_control**, before every read or change.

**Access:** a service token."""

app = create_app(title="Command policy",
                 description=DESCRIPTION)


DECISIONS = example(   # the answers to the two EXAMPLES
    add={"allowed": True, "request": {"zones": ["zone2"], "mode": "suspend", "repeat": "once",
                                      "end": "2026-12-19T08:00", "start": "2026-12-18T15:43"},
         "status": None, "reason": None},
    denied={"allowed": False, "request": None, "status": 403, "reason": "requires role operator (you are viewer)"})


@app.post("/check", summary="Check a command", dependencies=[Depends(require_service)], responses=DECISIONS)
def check(command: Command = Body(openapi_examples=EXAMPLES)) -> Decision:
    """Returns `allowed: true` with the request cleaned up, or `allowed: false` with the reason and the
    HTTP status to give the user."""
    try:
        return {"allowed": True, "request": decide(command)}
    except Denied as denied:
        return {"allowed": False, "status": denied.status, "reason": denied.reason}


if __name__ == "__main__":
    run(app, PORT)
