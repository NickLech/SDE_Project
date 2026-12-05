"""The dashboard's configuration and its links to the rest of the system: the MQTT
client, the poller of the central node (with the history drawn by the charts) and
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
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

log = logging.getLogger("dashboard")


def _env(name, default, cast=str):
    return cast(os.environ.get(name, default))


def _env_list(name, default):
    return [item.strip() for item in _env(name, default).split(",") if item.strip()]


MQTT_HOST = _env("MQTT_HOST", "localhost")
MQTT_PORT = _env("MQTT_PORT", 1883, int)
CENTRAL_URL = _env("CENTRAL_URL", "http://localhost:5100").rstrip("/")
IRRIGATION_CONTROL_URL = _env("IRRIGATION_CONTROL_URL", "http://localhost:5600").rstrip("/")
FIELD_INSIGHT_URL = _env("FIELD_INSIGHT_URL", "http://localhost:5800").rstrip("/")
IDENTITY_URL = _env("IDENTITY_URL", "http://localhost:5200").rstrip("/")                  # server to server
IDENTITY_PUBLIC_URL = _env("IDENTITY_PUBLIC_URL", "http://localhost:5200").rstrip("/")    # as seen by the browser
SERVICE_TIMEOUT_S = 10

DEV_LOGIN = _env("DEV_LOGIN", "0") == "1"     # testing only: login by email, no Google
COOKIE_SECURE = _env("COOKIE_SECURE", "0") == "1"
SESSION_TTL_S = _env("JWT_TTL_S", 3600, int)

ZONES = _env_list("ZONES", "zone1,zone2,zone3")
SENSORS_PER_ZONE = _env("SENSORS_PER_ZONE", 3, int)

HISTORY_N = _env("HISTORY_N", 150, int)
REFRESH_MS = _env("REFRESH_MS", 1000, int)
POLL_S = _env("POLL_S", 1, float)
HTTP_TIMEOUT_S = _env("HTTP_TIMEOUT_S", 1.5, float)
CENTRAL_STALE_S = _env("CENTRAL_STALE_S", 5, float)
PORT = _env("PORT", 8050, int)

RADIUS = _env("RADIUS", "xl")

SENSOR_IDS = {
    zone: [f"soil-{zone}-{i}" for i in range(1, SENSORS_PER_ZONE + 1)] for zone in ZONES
}


lock = threading.Lock()
connected = threading.Event()

history = collections.defaultdict(lambda: collections.deque(maxlen=HISTORY_N))
water_s = collections.defaultdict(float)                # seconds of irrigation per zone

_central_view = None        # latest answer of central's GET /zones
_central_at = None          # when it arrived, on the monotonic clock
_central_wall = None        # and on the UTC wall clock
_last_sample_at = None
rain_mode = "auto"          # retained on field/rain/mode: auto | dry | rain


def _on_connect(client, userdata, flags, reason_code, properties):
    log.info("connected to broker (%s)", reason_code)
    client.subscribe("field/rain/mode", qos=1)
    connected.set()


def _on_message(client, userdata, msg):
    global rain_mode
    rain_mode = json.loads(msg.payload)["mode"]


def _on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
    log.warning("disconnected from broker (%s)", reason_code)
    connected.clear()


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="dashboard")
client.on_connect = _on_connect
client.on_disconnect = _on_disconnect
client.on_message = _on_message
client.reconnect_delay_set(1, 10)


class ServiceError(Exception):
    """A service refused the request; the message is meant for the user."""


def request_json(method, url, body=None, params=None, token=None):
    """Call a JSON REST API; an error answer raises ServiceError with its `detail`."""
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    req = urllib.request.Request(url + (f"?{query}" if query else ""), method=method, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=SERVICE_TIMEOUT_S) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        detail = json.loads(exc.read() or b"{}").get("detail")
        if isinstance(detail, list):        # FastAPI validation errors: their messages in one sentence
            detail = "; ".join(d["msg"].removeprefix("Value error, ") for d in detail)
        raise ServiceError(detail or f"HTTP {exc.code}") from None


def _record_history(view):
    global _last_sample_at
    now = time.time()
    # Capped, so that a long gap (central unreachable) is not counted as watering time.
    elapsed = 0.0 if _last_sample_at is None else min(now - _last_sample_at, 5.0)
    _last_sample_at = now

    for zone, info in (view.get("zones") or {}).items():
        sensors = info.get("sensors") or {}
        sprinkler_on = (info.get("sprinkler") or {}).get("state") == "on"
        if sprinkler_on:
            water_s[zone] += elapsed
        history[zone].append({
            "t": now,
            "median": (info.get("soil") or {}).get("median"),
            "thr": (info.get("decision") or {}).get("soil_threshold"),
            "on": sprinkler_on,
            "s": {sid: reading.get("value") for sid, reading in sensors.items()
                  if reading.get("state") == "online"},
        })


def clear_history():
    global _last_sample_at
    with lock:
        history.clear()
        water_s.clear()
        _last_sample_at = None


def _poll_central():
    global _central_view, _central_at, _central_wall
    url = f"{CENTRAL_URL}/zones"
    unreachable = False

    while True:
        try:
            with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_S) as response:
                view = json.load(response)
        except Exception as exc:
            if not unreachable:
                unreachable = True
                log.warning("cannot read %s: %s", url, exc)
        else:
            if unreachable:
                unreachable = False
                log.info("central reachable again")
            with lock:
                _central_view = view
                _central_at = time.monotonic()
                _central_wall = datetime.now(timezone.utc)
                _record_history(view)

        time.sleep(max(0.05, POLL_S))


def snapshot():
    with lock:
        view, at, wall = _central_view, _central_at, _central_wall
    up = at is not None and time.monotonic() - at <= CENTRAL_STALE_S
    return (view.get("zones", {}) if up else {}), up, wall


def weather():
    """Latest OpenWeather reading relayed by central, or None if central is down or has none."""
    with lock:
        view, at = _central_view, _central_at
    if at is None or time.monotonic() - at > CENTRAL_STALE_S:
        return None
    return (view or {}).get("weather")


def field_place():
    """City name of the fixed field place (OpenWeather), or None while unknown."""
    with lock:
        view, at = _central_view, _central_at
    if at is None or time.monotonic() - at > CENTRAL_STALE_S:
        return None
    return ((view or {}).get("field_weather") or {}).get("location")


def start():
    threading.Thread(target=_poll_central, daemon=True, name="central-poller").start()
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()