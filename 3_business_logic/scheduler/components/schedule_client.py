"""Reads the windows from the schedule data service."""
import httpx
from fastapi import HTTPException

from common.tokens import create_token
from components.config import HTTP_TIMEOUT_S, SCHEDULE_URL


def windows(start=None, end=None, zone=None):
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
