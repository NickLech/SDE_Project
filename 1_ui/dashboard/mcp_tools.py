"""What the dashboard can do, one function per action: the MCP tools of the AI assistant,
which the GUI (gui_callbacks.py) calls too, so the browser and the assistant go through
the same code. One exception: the History window draws every sample (field_history), the
assistant gets a summary and a few samples (get_field_history), which fit in its context.

Only these @tool functions are exposed over MCP (see app.py). Dash turns their type hints
into the tool's JSON schema (Literal -> enum) and their docstring into its description,
so both are written for the LLM. Every tool acts as its caller, identified
by the MCP client's Bearer token or by the browser's session cookie: irrigation_control
checks the caller's role for the schedule and the rain mode, field_insight that the caller
is signed in for the history and the weather, identity that the caller is an admin for the
users.

A change of the schedule is then passed to the notification service, which tells every
linked Telegram chat.
"""
import base64
import logging
import threading
import time
from datetime import datetime
from typing import Annotated, Literal, Optional

import jwt
from dash.mcp import mcp_enabled
from flask import request
from pydantic import Field, validate_call

import charts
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
    """Get the live state of the field (refreshed every second).

    Args:
        zone: only this zone. Default: every zone.

    Returns field_place (where the field is), central_reachable (false: no data), updated_at,
    rain_mode (the rain override) and, for each zone:
      soil.median (%, the median of its sensors); sensors: each one's value (%) and suspect (far
      from the median); air: temperature (°C), humidity (% RH); vpd: kpa and band (low = too humid,
      optimal, stress = too dry); sprinkler.state and rain ("on"/"off"); schedule: mode (auto,
      suspend, irrigate) and until; decision: the central node's last action, reason and
      soil_threshold (in auto, the zone is watered below it).
    """
    zones, reachable, updated = core.snapshot()
    return {
        "updated_at": None if updated is None else updated.astimezone(localtime.TIMEZONE).strftime("%Y-%m-%dT%H:%M:%S"),
        "central_reachable": reachable,
        "rain_mode": core.rain_mode,
        "field_place": core.field_place(),
        "zones": {name: view for name, view in zones.items() if zone in (None, name)},
    }


# @tool
def set_rain_mode(mode: Literal["auto", "dry", "rain"]) -> dict:
    """Override the rain on every zone (a control of the field simulator). Needs an operator or admin.

    Args:
        mode: "auto": it rains when it really rains at the field (OpenWeather, read by the weather adapter);
              "dry": no rain; "rain": rain on every zone. Both last until the mode is set back to "auto".

    Returns the mode set.
    """
    result = _irrigation_control("PUT", "/rain-mode", {"mode": mode})
    core.rain_mode = result["rain_mode"]     # at once, not when the broker echoes it
    return result


@tool
def get_weather(city: Optional[Annotated[str, Field(min_length=1, max_length=100)]] = None) -> dict:
    """Get the current weather (OpenWeather) of a city, or of the field's own place. Only the field's
    place drives the field: its sensors and rain follow it whatever city is looked at.

    Args:
        city: a city name, optionally with the country code, e.g. "Trento" or "Paris,FR".
              Default: the field's place (field_place of get_field_status).

    Returns temperature (°C), humidity (% RH), wind_speed (m/s), description, raining (true/false),
    location (the place found), lat, lon and updated_at (Europe/Rome). An unknown city is an error.
    """
    return _field_insight("/weather", {"city": city})


@tool
def get_weather_forecast(city: Optional[Annotated[str, Field(min_length=1, max_length=100)]] = None,
                         hours: Annotated[int, Field(ge=3, le=120)] = 24) -> dict:
    """Get the weather forecast (OpenWeather) every 3 hours, of a city or of the field's own place.
    For the coming hours or days ("will it rain tomorrow?"); get_weather has the present.

    Args:
        city: a city name, optionally with the country code, e.g. "Trento" or "Paris,FR".
              Default: the field's place (field_place of get_field_status).
        hours: how far ahead, from 3 to 120 (5 days). Count from now: tomorrow evening needs about 48.

    Returns location, lat, lon and steps, each with time (YYYY-MM-DDTHH:MM, Europe/Rome), description,
    raining (true/false), rain_probability (%), temperature (°C), humidity (% RH) and wind_speed (m/s).
    An unknown city is an error.
    """
    return _field_insight("/forecast", {"city": city, "hours": hours})


# ---- field history (field_insight) --------------------------------------------------------
HISTORY_POINTS = 60         # samples get_field_history returns at most: enough to tell a trend
SAMPLE_KEYS = ("at", "soil", "threshold", "temperature", "humidity", "vpd", "sprinkler", "rain", "mode")


def field_history(zone, start=None, end=None):
    """Every sample of a zone over a period, one every 10 s (the History window draws them all)."""
    return _field_insight("/history", {"zone": zone, "from": start, "to": end})


@tool
def get_field_history(zone: Zone, start: Optional[str] = None, end: Optional[str] = None) -> dict:
    """Get what a zone did over a period: a summary of it and up to 60 samples, evenly spaced.
    For questions about the past ("how was zone 1 this morning?", "when was it last watered?");
    get_field_status has the present.

    Args:
        zone: the zone.
        start: "YYYY-MM-DDTHH:MM" (Europe/Rome). Default: 6 hours before end.
        end: same format, excluded. Default: now.

    Example: "When was zone 1 last watered?": zone="zone1", then summary.watered.latest[-1];
        if watered.times is 0, ask again with an earlier start (e.g. 24 hours before).

    Returns:
        current_time: now (Europe/Rome), to turn "yesterday" or "this morning" into dates.
        summary: the whole period: soil, threshold, temperature, humidity ({min, max, last});
                 watered and rained ({times, total, latest: the last 10 periods as [start, end, duration]}).
        samples: oldest first, each {at, soil, threshold, temperature, humidity, vpd, sprinkler, rain,
                 mode} in %, °C, % RH and kPa. A short irrigation may fall between two samples: the
                 summary has every one.
    """
    history = field_history(zone, start, end)
    step = -(-len(history["samples"]) // HISTORY_POINTS) or 1
    return {"current_time": _now(), "from": history["from"], "to": history["to"], "summary": charts.summary(history),
            "samples": [{key: sample.get(key) for key in SAMPLE_KEYS} for sample in history["samples"][::step]]}


@tool
def get_history_chart(zone: Zone, start: str, end: Optional[str] = None) -> dict:
    """Draw what a zone did over a period, as a picture: soil moisture with its threshold and the
    irrigation periods, then air temperature and humidity with the rain periods. Use it when the
    user wants to see a chart or a trend.

    Args:
        zone: the zone.
        start: "YYYY-MM-DDTHH:MM" (Europe/Rome): the start of the period asked, or of the period
               the conversation is about; if none was said, 6 hours ago.
        end: same format, excluded. Default: now.

    Examples, asked at 14:30 on 2026-12-05:
        "Show me zone 1 in the last hour": zone="zone1", start="2026-12-05T13:30"
        "Can you show me the plot?", after talking about the last 3 hours: start="2026-12-05T11:30"

    Returns:
        image: the chart, {mime_type: "image/png", data: base64}. A chat client shows it to the user.
        title, from, to: what it shows.
        summary: figures to comment on it, as in get_field_history.
    """
    history = field_history(zone, start, end)
    first, last = (datetime.fromisoformat(history[key]) for key in ("from", "to"))
    period = f"{first:%a %-d %b} · {first:%H:%M} → {last:%H:%M}" if first.date() == last.date() \
        else f"{first:%a %-d %b %H:%M} → {last:%a %-d %b %H:%M}"
    name = f"{core.field_place() or 'Zone'} #{zone.removeprefix('zone')}"
    title = f"{name} · {period}"
    try:
        image = charts.png(charts.history_figure(history, name, period))
    except Exception as exc:       # Kaleido or its Chrome missing or failing
        log.warning("chart not drawn: %s: %s", type(exc).__name__, exc)
        raise core.ServiceError(f"the chart could not be drawn ({type(exc).__name__})")
    return {"title": title, "from": history["from"], "to": history["to"], "summary": charts.summary(history),
            "image": {"mime_type": "image/png", "data": base64.b64encode(image).decode("ascii")}}


# ---- irrigation schedule (irrigation_control) -------------------------------------------

@tool
def get_irrigation_schedule(start: Optional[str] = None, end: Optional[str] = None,
                            zone: Optional[Zone] = None) -> dict:
    """Get the irrigation schedule: the current mode of each zone and the planned windows.

    Modes: auto (the default: the central node waters from soil moisture and air), suspend (no
    irrigation), irrigate (sprinklers on for the whole window, whatever the soil and the rain).
    A window sets suspend or irrigate for a period; outside every window a zone is in auto.
    Where windows overlap, suspend wins.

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
    Times are Europe/Rome; the user's message has the current date and time, to resolve "tomorrow".

    Args:
        zones: the zones, e.g. ["zone2"].
        mode: "suspend" (no irrigation) or "irrigate" (sprinklers on for the whole window).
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
