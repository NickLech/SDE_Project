"""Calls to the lower layers. Identity is called with the user's token; the other
services with our own short-lived service token (signed with the shared JWT_SECRET).

A 401/403/404/422 from a lower service is passed on to our caller as it is (bad
token, unknown window, invalid time...); anything else becomes a 502.
"""
import httpx
from fastapi import HTTPException

from common.tokens import create_token
from components.config import (COMMAND_POLICY_URL, FIELD_ADAPTER_URL, HTTP_TIMEOUT_S, IDENTITY_URL, SCHEDULE_URL,
                               SCHEDULER_URL)

PASS_THROUGH = {401, 403, 404, 422}
client = httpx.AsyncClient(timeout=HTTP_TIMEOUT_S)


def _service_token():
    return create_token("irrigation_control", "service", 60)


async def _call(method, url, token=None, **kwargs):
    headers = {"Authorization": f"Bearer {token or _service_token()}"}
    try:
        resp = await client.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"{url}: {exc}")
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        raise HTTPException(resp.status_code if resp.status_code in PASS_THROUGH else 502, detail)
    return resp.json() if resp.content else None


# ---- identity (data): who the user is and their current role
async def current_user(user_token):
    """{id, email, display_name, role, active}; 401 if the token is invalid, revoked or the user inactive."""
    return await _call("GET", f"{IDENTITY_URL}/users/me", token=user_token)


# ---- command policy (business logic): may the user do it, does it make sense
async def command_policy(action, role, request):
    """{allowed: true, request} or {allowed: false, status, reason}."""
    return await _call("POST", f"{COMMAND_POLICY_URL}/check", json={"action": action, "role": role, "request": request})


# ---- schedule (data): the stored windows
async def create_window(window):
    return await _call("POST", f"{SCHEDULE_URL}/windows", json=window)


async def get_window(window_id):
    return await _call("GET", f"{SCHEDULE_URL}/windows/{window_id}")


async def delete_window(window_id):
    await _call("DELETE", f"{SCHEDULE_URL}/windows/{window_id}")


# ---- scheduler (business logic): modes, timeline and occurrences
async def scheduler(path, **params):
    """GET /modes, /timeline or /occurrences; `from`/`to` are passed as start/end."""
    query = {"from": params.pop("start", None), "to": params.pop("end", None), **params}
    return await _call("GET", f"{SCHEDULER_URL}/{path}", params={k: v for k, v in query.items() if v is not None})


# ---- field adapter: the modes published to the field
async def field_modes():
    return await _call("GET", f"{FIELD_ADAPTER_URL}/modes")


async def set_field_mode(zone, mode, until):
    return await _call("PUT", f"{FIELD_ADAPTER_URL}/zones/{zone}/mode", json={"mode": mode, "until": until})


async def set_rain_mode(mode):
    return await _call("PUT", f"{FIELD_ADAPTER_URL}/rain-mode", json={"mode": mode})
