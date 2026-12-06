"""The dashboard's configuration and its links to the rest of the system: the poller of
the field (field_insight's /field, with the history drawn by the zone charts) and
request_json() for the REST services."""
import collections
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from common import localtime
from common.tokens import create_token

log = logging.getLogger("dashboard")


def _url(name, default):
    return os.environ.get(name, default).rstrip("/")


IDENTITY_URL = _url("IDENTITY_URL", "http://localhost:5200")                  # server to server
IDENTITY_PUBLIC_URL = _url("IDENTITY_PUBLIC_URL", "http://localhost:5200")    # as seen by the browser
IRRIGATION_CONTROL_URL = _url("IRRIGATION_CONTROL_URL", "http://localhost:5600")
FIELD_INSIGHT_URL = _url("FIELD_INSIGHT_URL", "http://localhost:5800")
LLM_ADAPTER_URL = _url("LLM_ADAPTER_URL", "http://localhost:5530")                # its /config, for the status
TELEGRAM_BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")   # for "Open the bot"
DEV_LOGIN = os.environ.get("DEV_LOGIN", "0") == "1"      # testing only: login by email, no Google
ZONES = [z.strip() for z in os.environ.get("ZONES", "zone1,zone2,zone3").split(",") if z.strip()]

PORT = 8050
COOKIE_SECURE = False       # True behind HTTPS
SESSION_TTL_S = 3600        # the session cookie lasts as long as identity's token
SERVICE_TIMEOUT_S = 10
REFRESH_MS = 1000           # how often the page redraws
POLL_S = 1                  # how often the field is read
POLL_TIMEOUT_S = 1.5
STALE_S = 5                 # older field data counts as unreachable
HISTORY_N = 150             # points of the zone charts (one per poll)
STATUS_S = 10               # how often the other services' status is asked (for every browser)
RADIUS = "xl"               # of every surface
SHADOW = "lg"               # of the zone cards and the toolbar boxes: xs, sm, md, lg, xl

lock = threading.Lock()
history = collections.defaultdict(lambda: collections.deque(maxlen=HISTORY_N))

_field = None               # latest answer of field_insight's /field
_field_at = None            # when it arrived, on the monotonic clock
_field_wall = None          # and on the UTC wall clock


class ServiceError(Exception):
    """A service refused the request; the message is meant for the user."""


def request_json(method, url, body=None, params=None, token=None, timeout=SERVICE_TIMEOUT_S):
    """Call a JSON REST API; an error answer raises ServiceError with its `detail`."""
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    req = urllib.request.Request(url + (f"?{query}" if query else ""), method=method, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        detail = json.loads(exc.read() or b"{}").get("detail")
        if isinstance(detail, list):        # FastAPI validation errors: their messages in one sentence
            detail = "; ".join(d["msg"].removeprefix("Value error, ") for d in detail)
        raise ServiceError(detail or f"HTTP {exc.code}") from None


def _record_history(view):
    now = time.time()
    for zone, info in view["zones"].items():
        history[zone].append({
            "t": now,
            "median": info["soil"]["median"],
            "thr": info["decision"]["soil_threshold"],
            "on": info["sprinkler"]["state"] == "on",
            "s": {sid: reading["value"] for sid, reading in info["sensors"].items()},
        })


def clear_history():
    with lock:
        history.clear()


def _poll_field():
    """Every POLL_S seconds, read the field from field_insight with our service token (this
    thread serves every browser, so it has no user)."""
    global _field, _field_at, _field_wall
    unreachable = False
    while True:
        try:
            view = request_json("GET", f"{FIELD_INSIGHT_URL}/field", token=create_token("dashboard", "service", 60),
                                timeout=POLL_TIMEOUT_S)
        except Exception as exc:
            if not unreachable:
                unreachable = True
                log.warning("cannot read the field: %s", exc)
        else:
            if unreachable:
                unreachable = False
                log.info("field readable again")
            with lock:
                _field, _field_at, _field_wall = view, time.monotonic(), datetime.now(timezone.utc)
                _record_history(view)
        time.sleep(POLL_S)


def field():
    """(the latest /field, or None if older than STALE_S; when it arrived, UTC)."""
    with lock:
        view, at, wall = _field, _field_at, _field_wall
    up = at is not None and time.monotonic() - at <= STALE_S
    return (view if up else None), wall


def field_place():
    """City name of the field's place (OpenWeather), or None while unknown."""
    view, _ = field()
    return ((view or {}).get("field_weather") or {}).get("location")


def rain_mode():
    """The rain override: auto, dry or rain (auto while the field is unknown)."""
    view, _ = field()
    return (view or {}).get("rain_mode") or "auto"


_status, _status_at = {}, None
_status_lock = threading.Lock()


def _get(url, token=None, params=None):
    try:
        return request_json("GET", url, params=params, token=token, timeout=3)
    except (ServiceError, OSError, ValueError):
        return None


def services_status(token):
    """For the status popover: {irrigation_control: reachable, weather_at: the field's weather
    reading time, history: readable, sample_at: the latest sample (last 5 min), model: the LLM's}, {} until
    first asked. Asked at most every STATUS_S seconds, with the token of the user who asks
    (field_insight's /weather and /history need one); the answer is the same for everyone."""
    global _status, _status_at
    with _status_lock:
        if _status_at is not None and time.monotonic() - _status_at < STATUS_S:
            return _status
        _status_at = time.monotonic()           # the others reuse the old answer meanwhile
    since = localtime.fmt(localtime.now() - timedelta(minutes=5))
    history = _get(f"{FIELD_INSIGHT_URL}/history", token, {"zone": ZONES[0], "from": since})
    weather = _get(f"{FIELD_INSIGHT_URL}/weather", token)
    status = {"irrigation_control": _get(f"{IRRIGATION_CONTROL_URL}/health") is not None,
              "weather_at": (weather or {}).get("updated_at"),
              "history": history is not None,
              "sample_at": history["samples"][-1]["at"] if history and history["samples"] else None,
              "model": (_get(f"{LLM_ADAPTER_URL}/config") or {}).get("model")}
    with _status_lock:
        _status = status
    return status


def start():
    threading.Thread(target=_poll_field, daemon=True, name="field-poller").start()
