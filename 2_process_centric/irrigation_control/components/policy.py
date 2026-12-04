"""Command policy for schedules: who may do what, and which requests make sense.

Kept in one module so it can later move to the command_policy service
(3_business_logic) behind a REST call, without touching the routes.
"""
from fastapi import HTTPException

from common import localtime
from common.tokens import RANK
from components.config import ZONES


def require_role(user, role):
    if RANK.get(user.get("role"), 0) < RANK[role]:
        raise HTTPException(403, f"requires role {role} (you are {user.get('role')})")


def check_zone(zone):
    if zone is not None and zone not in ZONES:
        raise HTTPException(404, f"unknown zone '{zone}', zones are {', '.join(ZONES)}")


def check_new_schedule(user, request):
    """Operators and admins only; known zones; a one-off window must not be over already.
    Returns the zones (duplicates removed) and the start, `now` when a one-off has none."""
    require_role(user, "operator")
    zones = list(dict.fromkeys(request.zones))
    for zone in zones:
        check_zone(zone)
    start = request.start
    if request.repeat == "once":
        now = localtime.now()
        try:
            begin = localtime.parse(start) if start else now
            end = localtime.parse(request.end)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if end <= now:
            raise HTTPException(422, f"the window ends in the past ({localtime.fmt(end)}, now is {localtime.fmt(now)})")
        start = localtime.fmt(begin)
    elif not start:
        raise HTTPException(422, "a weekly window needs a start time (HH:MM)")
    return zones, start
