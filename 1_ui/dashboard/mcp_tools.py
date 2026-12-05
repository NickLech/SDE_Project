"""What the dashboard can do, one function per action: the MCP tools of the AI assistant,
which the GUI (gui_callbacks.py) calls too, so the browser and the assistant go through
the same code.

Only these @tool functions are exposed over MCP (see app.py). Dash turns their type hints
into the tool's JSON schema (Literal -> enum) and their docstring into its description,
so both are written for the LLM. Every tool acts as its caller, identified
by the MCP client's Bearer token or by the browser's session cookie: irrigation_control
checks the caller's role for the schedule, field_insight that the caller is signed in for
the history and the weather, identity that the caller is an admin for the users, and
set_rain_mode checks it here with current_user(): the role identity has now, not the one
written in the token at sign-in.

A change of the schedule is then passed to the notification service, which tells every
linked Telegram chat.
"""
import json
import logging
import threading
import time
from datetime import datetime
from typing import Annotated, Literal, Optional

import jwt
from dash.mcp import mcp_enabled
from flask import request
from pydantic import Field, validate_call

import core
from common import localtime
from common.tokens import COOKIE_NAME, RANK, decode_token, token_from

log = logging.getLogger("dashboard")
Zone = Literal[tuple(core.ZONES)]        # the schema lists the real zone names
Role = Literal["viewer", "operator", "admin"]
USER_CACHE_S = 30           # how long identity's answer about a session is reused
Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def tool(function):
    """Expose `function` over MCP. Its arguments are checked against its type hints, because
    Dash only describes them to the LLM: an unknown mode or zone is refused, not used."""
    return mcp_enabled(expose_docstring=True)(validate_call(function))


# ---- the caller ---------------------------------------------------------------------

def caller_token():
    """The caller's JWT: Bearer header (MCP clients) or session cookie (browser)."""
    return token_from(request.headers.get("Authorization"), request.cookies.get(COOKIE_NAME))


def caller():
    """Claims of the signed-in user, or None (no token, an invalid or expired one, or a service token)."""
    token = caller_token()
    try:
        claims = decode_token(token) if token else None
    except jwt.PyJWTError:
        return None
    return claims if claims and claims["role"] in RANK else None


_users = {}                 # token -> (monotonic time, the user as identity gave it, or None)
_users_lock = threading.Lock()


def current_user(fresh=False):
    """The signed-in user as identity has them now: {id, email, display_name, role, active,
    telegram_linked}, or None (no valid token, or revoked, or the user deactivated or removed).
    Reused for USER_CACHE_S seconds per session unless `fresh`: a change of role or a
    deactivation reaches the dashboard within that time (at once on an open page, which asks
    for it fresh every second)."""
    token = caller_token()
    if caller() is None:
        return None
    now = time.monotonic()
    with _users_lock:
        at, user = _users.get(token, (None, None))
    if at is not None and now - at < USER_CACHE_S and not fresh:
        return user
    try:
        user = core.request_json("GET", core.IDENTITY_URL + "/users/me", token=token)
    except core.ServiceError:           # 401: revoked, inactive or removed
        user = None
    except OSError:                     # identity unreachable: keep its last answer, ask again next time
        return user
    with _users_lock:
        for old in [t for t, (seen, _) in _users.items() if now - seen >= USER_CACHE_S]:
            del _users[old]
        _users[token] = (now, user)
    return user


def has_role(role):
    """Whether the caller has at least `role` (viewer < operator < admin), as identity says now."""
    return RANK.get((current_user() or {}).get("role"), 0) >= RANK[role]


def _now():
    return localtime.fmt(localtime.now())


def _irrigation_control(method, path, body=None, params=None):
    return core.request_json(method, core.IRRIGATION_CONTROL_URL + path, body, params, caller_token())


def _field_insight(path, params):
    return core.request_json("GET", core.FIELD_INSIGHT_URL + path, params=params, token=caller_token())


def _identity(method, path, body=None):
    return core.request_json(method, core.IDENTITY_URL + path, body, token=caller_token())


def _notify_schedule(action, windows):
    """Pass a done schedule change to the notification service, which sends it to every linked
    Telegram chat. Best effort: the change stands even if this fails."""
    try:
        core.request_json("POST", core.NOTIFICATION_URL + "/notify/schedule",
                          {"action": action, "windows": windows}, token=caller_token())
    except (core.ServiceError, OSError) as exc:
        log.warning("schedule %s not notified: %s", action, exc)


# ---- field ----------------------------------------------------------------------------

@tool
def get_field_status(zone: Optional[Zone] = None) -> dict:
    """Get the live state of the field, refreshed every second from the central node.

    For each zone:
      soil        median: soil moisture (%), the median of the zone's sensors
      sensors     each soil sensor: value (%) and suspect (far from the median)
      air         temperature (°C) and humidity (% RH)
      vpd         vapour pressure deficit: kpa, and band ("low" = too humid, "optimal", "stress" = too dry)
      sprinkler   state: "on" or "off"
      rain        "on" or "off"
      schedule    mode from the irrigation schedule ("auto", "suspend" or "irrigate") and until when
      decision    the central node's latest decision: action ("on", "off" or null), reason, and
                  soil_threshold (the moisture below which it irrigates)

    Args:
        zone: only this zone. Default: every zone.

    Returns:
        updated_at: when the data arrived (Europe/Rome). central_reachable: false means no data.
        rain_mode: the rain override set with set_rain_mode.
        field_place: where the field is (the place of its weather, OpenWeather; see get_weather).
        zones: the state of each zone.
    """
    zones, reachable, updated = core.snapshot()
    return {
        "updated_at": None if updated is None else updated.astimezone(localtime.TIMEZONE).strftime("%Y-%m-%dT%H:%M:%S"),
        "central_reachable": reachable,
        "rain_mode": core.rain_mode,
        "field_place": core.field_place(),
        "zones": {name: view for name, view in zones.items() if zone in (None, name)},
    }


@tool
def set_rain_mode(mode: Literal["auto", "dry", "rain"]) -> dict:
    """Override the rain on every zone (a control of the field simulator). Needs an operator or admin.

    Args:
        mode: "auto": it rains when it really rains at the field (OpenWeather, read by the weather adapter);
              "dry": no rain; "rain": rain on every zone. Both last until the mode is set back to "auto".

    Returns the mode set.
    """
    if not has_role("operator"):
        raise core.ServiceError(f"requires role operator (you are {(current_user() or {}).get('role', 'nobody')})")
    # The weather adapter reads field/rain/mode to know whether it controls the rain itself.
    core.client.publish("field/rain/mode", json.dumps({"mode": mode}), qos=1, retain=True)
    if mode != "auto":
        state = json.dumps({"state": "on" if mode == "rain" else "off"})
        for zone in core.ZONES:
            core.client.publish(f"field/{zone}/rain/state", state, qos=1, retain=True)
    return {"rain_mode": mode}


@tool
def get_weather(city: Optional[Annotated[str, Field(min_length=1, max_length=100)]] = None) -> dict:
    """Get the current weather (OpenWeather) of a city, or of the field's own place. Only the field's
    place drives the field: its sensors and rain follow it whatever city is looked at.

    Args:
        city: a city name, optionally with the country code, e.g. "Trento" or "Paris,FR".
              Default: the field's place (field_place of get_field_status).

    Returns temperature (°C), humidity (% RH), wind_speed (m/s), description, raining (true/false),
    location (the place found), lat, lon and updated_at (UTC). An unknown city is an error.
    """
    return _field_insight("/weather", {"city": city})


# ---- field history (field_insight) --------------------------------------------------------

@tool
def get_field_history(zone: Zone, start: Optional[str] = None, end: Optional[str] = None) -> dict:
    """Get what a zone did over a period: every sample recorded, one every 10 seconds (360 per hour),
    kept for 30 days. Use it for questions about the past ("how was zone 1 in the last hour?");
    get_field_status has the present. Ask for a short period: a long one returns many samples.

    Args:
        zone: the zone.
        start: "YYYY-MM-DDTHH:MM" (Europe/Rome). Default: 6 hours before end.
        end: same format, excluded. Default: now.

    Returns:
        current_time: the current Europe/Rome time; use it to turn "yesterday" or "this morning" into dates.
        sample_s: seconds between two samples.
        samples: oldest first, each {at, soil, threshold, temperature, humidity, vpd, sprinkler, rain, mode,
                 reason, sensors}: soil (median of the sensors) and threshold (below it the zone is watered)
                 in %, temperature in °C, humidity in % RH, vpd in kPa, sprinkler and rain on (true) or off,
                 the schedule mode, the central node's decision reason and each soil sensor's value.
                 A missing sample means the system was off.
    """
    return {"current_time": _now(), **_field_insight("/history", {"zone": zone, "from": start, "to": end})}


# ---- irrigation schedule (irrigation_control) -------------------------------------------

@tool
def get_irrigation_schedule(start: Optional[str] = None, end: Optional[str] = None,
                            zone: Optional[Zone] = None) -> dict:
    """Get the irrigation schedule of the field: the current mode of each zone and the planned windows.

    Every zone is always in one mode:
      auto      the default: the central node decides from soil moisture and air conditions
      suspend   no irrigation at all
      irrigate  the zone is watered up to the stop level of soil moisture
    A window sets suspend or irrigate for a period; outside every window a zone is in auto.
    When windows overlap, suspend wins over irrigate, which wins over auto.

    Args:
        start: first day or time to show, "YYYY-MM-DD" or "YYYY-MM-DDTHH:MM" (Europe/Rome). Default: today.
        end: end of the period (excluded), same format. Default: 7 days after start.
        zone: only this zone. Default: every zone.

    Returns:
        current_time: the current Europe/Rome time; use it to turn "tomorrow" or "tonight" into dates.
        now: the mode of each zone right now, until when it lasts (null: no change planned) and the next mode.
        timeline: the effective mode of each zone over the period, as consecutive segments.
        windows: what was scheduled in the period, with the window_id that delete_irrigation_window needs.
    """
    return {"current_time": _now(),
            **_irrigation_control("GET", "/schedules", params={"from": start, "to": end, "zone": zone})}


@tool
def add_irrigation_window(zones: list[Zone], mode: Literal["suspend", "irrigate"], end: str,
                          start: Optional[str] = None, repeat: Literal["once", "weekly"] = "once",
                          days: Optional[list[Day]] = None, note: Optional[str] = None) -> dict:
    """Schedule a window that suspends or forces irrigation on one or more zones. Needs an operator or admin.

    Times are Europe/Rome. Check current_time with get_irrigation_schedule to resolve words like "tomorrow".
    Overlapping windows are allowed: suspend wins over irrigate.

    Args:
        zones: the zones, e.g. ["zone2"].
        mode: "suspend" (no irrigation) or "irrigate" (water up to the stop level).
        end: when the window ends. once: "YYYY-MM-DDTHH:MM"; weekly: "HH:MM" (earlier than start = the next day).
        start: when it starts. once: "YYYY-MM-DDTHH:MM", omit it to start now; weekly: "HH:MM", required.
        repeat: "once" for a single period, "weekly" to repeat it every week on `days`.
        days: weekly only, e.g. ["mon", "thu"].
        note: optional reason, shown in the calendar.

    Examples:
        "Pause zone 2 until tomorrow at 8:00" (when current_time is 2026-12-03T…):
            zones=["zone2"], mode="suspend", end="2026-12-04T08:00"
        "Water zone 1 every Monday and Thursday at 6:30 for 15 minutes":
            zones=["zone1"], mode="irrigate", repeat="weekly", days=["mon", "thu"], start="06:30", end="06:45"

    Returns the stored windows (with their window_id) and the resulting mode of each zone.
    """
    body = {"zones": zones, "mode": mode, "repeat": repeat, "start": start, "end": end, "days": days, "note": note}
    result = _irrigation_control("POST", "/schedules", body=body)
    _notify_schedule("added", result["windows"])
    return {"current_time": _now(), **result}


@tool
def delete_irrigation_window(window_id: int) -> dict:
    """Delete a scheduled window (every occurrence of it, if weekly). Needs an operator or admin.

    Args:
        window_id: the window_id of the window, from get_irrigation_schedule.

    Returns the deleted window and the mode of its zone afterwards.
    """
    result = _irrigation_control("DELETE", f"/schedules/{window_id}")
    _notify_schedule("deleted", [result["deleted"]])
    return {"current_time": _now(), **result}


# ---- user ---------------------------------------------------------------------------

@tool
def get_current_user() -> dict:
    """Get who is using the dashboard: email, name and role of the caller, when the session expires,
    and whether a Telegram chat is linked (it receives the notifications of the field).

    Roles: viewer (can only read), operator (can also change the schedule and the rain mode),
    admin (can also manage users).
    """
    me = current_user(fresh=True)
    if me is None:
        raise core.ServiceError("not signed in, or the account is no longer active")
    expires = datetime.fromtimestamp(caller()["exp"], localtime.TIMEZONE)
    return {"email": me["email"], "display_name": me["display_name"], "role": me["role"],
            "session_expires_at": localtime.fmt(expires), "telegram_linked": me["telegram_linked"]}


# ---- users (identity): admins only ----------------------------------------------------------

@tool
def list_users() -> dict:
    """List the users allowed to sign in. Needs an admin.

    Roles: viewer (can only read), operator (can also change the schedule and the rain mode),
    admin (can also manage users).

    Returns users: each with id (for update_user and delete_user), email, display_name, role,
    active (false: cannot sign in), telegram_linked, created_at and last_login_at (UTC).
    """
    return {"users": _identity("GET", "/users")}


@tool
def add_user(email: str, role: Role = "viewer", display_name: Optional[str] = None) -> dict:
    """Allow a Google account to sign in, with a role. Needs an admin.

    Args:
        email: the Google account, e.g. "mario.rossi@gmail.com".
        role: "viewer" (can only read), "operator" (can also change the schedule and the rain mode)
              or "admin" (can also manage users).
        display_name: optional name shown instead of the email.

    Returns the new user, with its id.
    """
    return _identity("POST", "/users", {"email": email, "role": role, "display_name": display_name})


@tool
def update_user(user_id: int, role: Optional[Role] = None, active: Optional[bool] = None,
                display_name: Optional[str] = None) -> dict:
    """Change a user's role or name, or deactivate them (they can no longer sign in, and their
    sessions stop working) or reactivate them. Needs an admin. The last active admin cannot be
    demoted or deactivated.

    Args:
        user_id: the id from list_users.
        role: the new role, "viewer", "operator" or "admin". Default: unchanged.
        active: false to deactivate, true to reactivate. Default: unchanged.
        display_name: the new name. Default: unchanged.

    Returns the user after the change.
    """
    body = {"role": role, "active": active, "display_name": display_name}
    return _identity("PATCH", f"/users/{user_id}", {k: v for k, v in body.items() if v is not None})


@tool
def delete_user(user_id: int) -> dict:
    """Remove a user: they can no longer sign in. Needs an admin. The last active admin cannot be
    removed. To only stop someone for a while, update_user(active=false) keeps them in the list.

    Args:
        user_id: the id from list_users.

    Returns the id removed.
    """
    _identity("DELETE", f"/users/{user_id}")
    return {"deleted": user_id}


# ---- Telegram link: for the GUI only, not MCP tools (the code is used in a browser) -------

def create_telegram_code():
    """A one-time code for the caller to send to the bot, "/start <code>": {code, expires_at (UTC)}."""
    return core.request_json("POST", core.IDENTITY_URL + "/users/me/telegram", {}, token=caller_token())


def unlink_telegram():
    """Unlink the caller's Telegram chat."""
    core.request_json("DELETE", core.IDENTITY_URL + "/users/me/telegram", token=caller_token())
