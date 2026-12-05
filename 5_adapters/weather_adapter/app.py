"""Weather adapter: real weather from OpenWeather, for the field and for any city.

Env: MQTT_HOST, MQTT_PORT, OPENWEATHER_API_KEY, WEATHER_LAT, WEATHER_LON, WEATHER_POLL_S (600),
     OPENWEATHER_URL (tests only), PORT, JWT_SECRET. API docs: http://localhost:5510/docs

The field: every WEATHER_POLL_S seconds the current weather of the field's place
(WEATHER_LAT/WEATHER_LON, fixed) is read from the OpenWeather "Current weather" API and
published (QoS 1, retained):
- field/weather/field      {"raining", "description", "temperature", "humidity", "wind_speed",
                            "location", "lat", "lon", "updated_at"}: read by the temperature and
                            humidity sensors and by central
- field/<zone>/rain/state  {"state": "on"|"off"}: it is raining when the condition is
                            thunderstorm (2xx), drizzle (3xx) or rain (5xx), or rain volume is reported
rain/state is published only in rain mode "auto" (field/rain/mode, set by the dashboard). In
"dry"/"rain" the dashboard owns it: polling goes on but rain/state is left alone; switching
back to "auto" republishes the last reading. If the API cannot be reached the last reading
is kept; until the first one nothing is published.

Any city, REST (service token), for the dashboard where each user picks the city shown:
- GET /weather?city=Paris   the same fields for that city (geocoded first); 404 if unknown
- GET /weather              the field's last reading
Readings are kept WEATHER_POLL_S seconds per place, so many users on one city cost one call.
"""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

import paho.mqtt.client as mqtt
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query

from common.auth import require_service
from common.tokens import secret

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
PORT = int(os.environ.get("PORT", 5510))
ZONES = ["zone1", "zone2", "zone3"]
MODE_TOPIC = "field/rain/mode"
FIELD_TOPIC = "field/weather/field"

API_KEY = os.environ.get("OPENWEATHER_API_KEY", "").strip()
LAT = os.environ.get("WEATHER_LAT", "").strip()
LON = os.environ.get("WEATHER_LON", "").strip()
POLL_S = int(os.environ.get("WEATHER_POLL_S", 600))
OPENWEATHER_URL = os.environ.get("OPENWEATHER_URL", "https://api.openweathermap.org").rstrip("/")
API_URL = f"{OPENWEATHER_URL}/data/2.5/weather"
GEO_URL = f"{OPENWEATHER_URL}/geo/1.0/direct"
MAX_CITY_LEN = 100
HTTP_TIMEOUT_S = 10

TICK_S = 5

log = logging.getLogger("weather_adapter")


def _get_json(url, params, what):
    """GET a JSON document; None on any failure. The URL (so the key) is never logged."""
    try:
        with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(params)}", timeout=HTTP_TIMEOUT_S) as resp:
            return json.load(resp)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.warning("%s: request failed (%s: %s)", what, type(exc).__name__, getattr(exc, "reason", exc))
        return None


def fetch_weather(lat, lon, label="weather"):
    """Return the current weather as a dict, or None if the reading failed."""
    data = _get_json(API_URL, {"lat": lat, "lon": lon, "appid": API_KEY, "units": "metric"}, label)
    if not isinstance(data, dict):
        return None
    conditions = [w for w in data.get("weather", []) if isinstance(w, dict)]
    main, wind = data.get("main") or {}, data.get("wind") or {}
    raining = any(200 <= w.get("id", 0) < 600 for w in conditions)  # 2xx storm, 3xx drizzle, 5xx rain
    raining = raining or bool(data.get("rain"))
    weather = {
        "raining": raining,
        "description": ", ".join(w.get("description", "?") for w in conditions) or None,
        "temperature": main.get("temp"),
        "humidity": main.get("humidity"),
        "wind_speed": wind.get("speed"),
        "location": data.get("name") or None,
        "lat": lat,
        "lon": lon,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    log.info("%s: %s, %sC -> %s", label, weather["description"] or "n/a", weather["temperature"],
             "rain" if raining else "dry")
    return weather


class Field:
    """The field's place: polls OpenWeather and publishes the field weather and the rain."""

    def __init__(self):
        self.lat, self.lon = float(LAT or 0), float(LON or 0)     # checked at startup
        self.next_poll = 0.0               # monotonic time of the next reading: now
        self.weather = None                # last reading; drives sensors and rain/state
        # None until the retained mode arrives; step() falls back to "auto".
        self.mode = None
        # on_message runs on the MQTT thread, step() on the poller thread, the API in others.
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="rain-service")
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def publish_state(self, zone, state):
        return self.client.publish(
            f"field/{zone}/rain/state", json.dumps({"state": state}), qos=1, retain=True
        )

    def publish_field(self, weather):
        self.client.publish(FIELD_TOPIC, json.dumps(weather), qos=1, retain=True)

    def publish_all(self):
        if self.weather is None:           # no reading yet: nothing to say
            return
        state = "on" if self.weather["raining"] else "off"
        for zone in ZONES:
            self.publish_state(zone, state)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        client.subscribe(MODE_TOPIC, qos=1)
        with self.lock:
            if self.weather:
                self.publish_field(self.weather)
            # Republish only if already in auto; otherwise on_message / step() decides.
            if self.mode == "auto":
                self.publish_all()

    def on_message(self, client, userdata, msg):
        try:
            mode = json.loads(msg.payload).get("mode")
        except (ValueError, AttributeError):
            return
        if mode not in ("auto", "dry", "rain"):
            return
        with self.lock:
            previous, self.mode = self.mode, mode
            log.info("mode: %s -> %s", previous, mode)
            if mode == "auto":
                self.publish_all()  # realign with the real weather

    def step(self):
        # The HTTP call happens outside the lock so the MQTT thread is never blocked.
        now = time.monotonic()
        weather = None
        if now >= self.next_poll:
            weather = fetch_weather(self.lat, self.lon, "field")
            self.next_poll = now + (POLL_S if weather else min(POLL_S, 30))

        with self.lock:
            if self.mode is None:  # no retained mode received: default to auto
                self.mode = "auto"
                self.publish_all()
            if weather is not None:
                changed = self.weather is None or weather["raining"] != self.weather["raining"]
                self.weather = weather
                self.publish_field(weather)
                if changed:
                    log.info("rain %s (mode=%s)", "ON" if weather["raining"] else "OFF", self.mode)
                    if self.mode == "auto":  # manual modes: polling goes on, nothing is published
                        self.publish_all()

    def run(self):
        # Async connect: the service starts even if the broker is not up yet.
        self.client.connect_async(MQTT_HOST, MQTT_PORT)
        self.client.loop_start()
        log.info("started: %s, OpenWeather at (%s, %s) every %ss", ZONES, LAT, LON, POLL_S)
        while not self.stop.wait(TICK_S):
            self.step()
        with self.lock:
            # On shutdown reset to "off" only if we own the state (auto).
            if self.mode in (None, "auto"):
                for zone in ZONES:
                    self.publish_state(zone, "off").wait_for_publish(2)
        self.client.loop_stop()
        self.client.disconnect()


# ---- any city, on demand
cache = {}                  # key -> (monotonic time, value): geocoded cities and readings
cache_lock = threading.Lock()


def cached(key, compute):
    """compute() once per POLL_S for the same key (a failure, None, is not kept)."""
    with cache_lock:
        at, value = cache.get(key, (None, None))
    if at is not None and time.monotonic() - at < POLL_S:
        return value
    value = compute()
    if value is not None:
        with cache_lock:
            cache[key] = (time.monotonic(), value)
    return value


def geocode(city):
    """(lat, lon, name) of a city; 404 if it is unknown, 502 if OpenWeather cannot be reached."""
    places = cached(("city", city.lower()), lambda: _get_json(GEO_URL, {"q": city, "limit": 1, "appid": API_KEY},
                                                              "geocoding"))
    if places is None:
        raise HTTPException(502, "OpenWeather cannot be reached")
    if not places or "lat" not in places[0] or "lon" not in places[0]:
        raise HTTPException(404, f"City not found: {city}")
    return places[0]["lat"], places[0]["lon"], places[0].get("name") or city


field = Field()


@asynccontextmanager
async def lifespan(_app):
    poller = threading.Thread(target=field.run, name="field-poller")
    poller.start()
    yield
    field.stop.set()
    poller.join(10)


app = FastAPI(title="Weather adapter",
              description="Current weather from OpenWeather, for the field's place or any city. Every route "
                          "except /health needs a service token (`python -m common.tokens <name>`).",
              lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/weather", dependencies=[Depends(require_service)])
def get_weather(city: Optional[str] = Query(None, min_length=1, max_length=MAX_CITY_LEN,
                                            description="A city, optionally with the country: Paris or Paris,FR. "
                                                        "Default: the field's place")):
    """Current weather: {raining, description, temperature (degC), humidity (% RH), wind_speed (m/s),
    location, lat, lon, updated_at}. 404 if the city is unknown, 503 before the field's first reading."""
    if not city:
        with field.lock:
            if field.weather is None:
                raise HTTPException(503, "no reading of the field yet")
            return field.weather
    lat, lon, name = geocode(city.strip())
    weather = cached(("weather", lat, lon), lambda: fetch_weather(lat, lon, f"city {name}"))
    if weather is None:
        raise HTTPException(502, "OpenWeather cannot be reached")
    return {**weather, "location": name}       # the name found, rather than the nearest station's


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not (API_KEY and LAT and LON):
        raise SystemExit("OPENWEATHER_API_KEY, WEATHER_LAT and WEATHER_LON must be set in .env")
    secret()    # fail at startup, not at the first request, if JWT_SECRET is missing
    uvicorn.run(app, host="0.0.0.0", port=PORT)
