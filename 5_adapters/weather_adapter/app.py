"""Weather adapter (formerly the rain service): real weather from OpenWeather for all zones, single MQTT client.

Env: MQTT_HOST, MQTT_PORT, OPENWEATHER_API_KEY, WEATHER_LAT, WEATHER_LON, WEATHER_POLL_S (600)

Topics (QoS 1, retained):
- field/<zone>/rain/state  {"state": "on"|"off"}          (published here)
- field/rain/mode          {"mode": "auto"|"dry"|"rain"}  (published by the dashboard)
- field/weather/location   {"city": "Trento,IT"}           (published by the dashboard)
- field/weather            {"raining", "description", "temperature", "humidity", "wind_speed",
                            "location", "lat", "lon", "error", "updated_at"}   (published here)
                           weather SHOWN on the dashboard: follows the searched city
- field/weather/field      same payload, for the FIXED field place WEATHER_LAT/WEATHER_LON
                           (published here): read by the temperature and humidity sensors,
                           and the source of rain/state

Every WEATHER_POLL_S seconds the current weather is read from the OpenWeather "Current
weather" API for the field place (field/weather/field) and for the displayed place
(field/weather), whatever the mode: the dashboard shows the latter and central serves it
(GET /weather) to the dashboard and to the bot. It is raining when
the condition is thunderstorm (2xx), drizzle (3xx) or rain (5xx), or rain volume is reported.

The field place is always WEATHER_LAT/WEATHER_LON and never changes. The displayed place
starts there; a city sent on field/weather/location is resolved with the OpenWeather
Geocoding API and used for the display from then on (the topic is retained, so it survives
restarts). If the city is unknown the displayed place is kept and the last reading is
republished with an "error" message. The city never affects sensors or rain/state.

rain/state follows the field place and is published only in "auto". In "dry"/"rain" the dashboard owns it: polling
goes on but rain/state is left alone. Switching back to "auto" republishes the last known
weather. If the API cannot be reached the last reading is kept; until the first one
nothing is published.
"""
import json
import os
import signal
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ZONES = ["zone1", "zone2", "zone3"]
MODE_TOPIC = "field/rain/mode"
WEATHER_TOPIC = "field/weather"
LOCATION_TOPIC = "field/weather/location"
FIELD_TOPIC = "field/weather/field"

API_KEY = os.environ.get("OPENWEATHER_API_KEY", "").strip()
LAT = os.environ.get("WEATHER_LAT", "").strip()
LON = os.environ.get("WEATHER_LON", "").strip()
POLL_S = int(os.environ.get("WEATHER_POLL_S", 600))
API_URL = "https://api.openweathermap.org/data/2.5/weather"
GEO_URL = "https://api.openweathermap.org/geo/1.0/direct"
MAX_CITY_LEN = 100
HTTP_TIMEOUT_S = 10

TICK_S = 5


def _get_json(url, params, what):
    """GET a JSON document; None on any failure. The URL (so the key) is never printed."""
    try:
        with urllib.request.urlopen(f"{url}?{urllib.parse.urlencode(params)}", timeout=HTTP_TIMEOUT_S) as resp:
            return json.load(resp)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"{what}: request failed ({type(exc).__name__}: {getattr(exc, 'reason', exc)})")
        return None


def geocode(city):
    """Return (lat, lon, name) for a city name, or None if it is unknown or the call failed."""
    data = _get_json(GEO_URL, {"q": city, "limit": 1, "appid": API_KEY}, "geocoding")
    if not data or not isinstance(data, list) or not isinstance(data[0], dict):
        return None
    place = data[0]
    if "lat" not in place or "lon" not in place:
        return None
    name = ", ".join(x for x in (place.get("name"), place.get("country")) if x)
    return place["lat"], place["lon"], name or city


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
        "error": None,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    print(f"{label}: {weather['description'] or 'n/a'}, {weather['temperature']}C -> "
          f"{'rain' if raining else 'dry'}")
    return weather


class Rain:
    def __init__(self):
        self.lat, self.lon = float(LAT), float(LON)  # displayed place; changed by field/weather/location
        self.pending_city = None           # city asked for, resolved by step() (never in the MQTT thread)
        self.next_poll = 0.0               # monotonic time of the next displayed-place reading: now
        self.next_field_poll = 0.0         # same, for the fixed field place
        self.field_weather = None          # last field-place reading; drives sensors and rain/state
        self.wake = threading.Event()      # cuts the wait short when a city arrives
        self.weather = None                # last displayed-place reading; None until the first one
        # None until the retained mode arrives; step() falls back to "auto".
        self.mode = None
        # on_message runs on the MQTT thread, step() on the main thread.
        self.lock = threading.Lock()
        self.field_lat, self.field_lon = self.lat, self.lon  # fixed sensor place, from .env
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="rain-service")
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def publish_weather(self, weather):
        self.client.publish(WEATHER_TOPIC, json.dumps(weather), qos=1, retain=True)

    def publish_state(self, zone, state):
        return self.client.publish(
            f"field/{zone}/rain/state", json.dumps({"state": state}), qos=1, retain=True
        )

    def publish_field(self, weather):
        self.client.publish(FIELD_TOPIC, json.dumps(weather), qos=1, retain=True)

    def publish_all(self):
        if self.field_weather is None:     # no reading yet: nothing to say
            return
        state = "on" if self.field_weather["raining"] else "off"
        for zone in ZONES:
            self.publish_state(zone, state)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        client.subscribe([(MODE_TOPIC, 1), (LOCATION_TOPIC, 1)])
        with self.lock:
            if self.weather:
                self.publish_weather(self.weather)
            if self.field_weather:
                self.publish_field(self.field_weather)
            # Republish only if already in auto; otherwise on_message / step() decides.
            if self.mode == "auto":
                self.publish_all()

    def on_message(self, client, userdata, msg):
        if msg.topic == LOCATION_TOPIC:
            return self.on_location(msg)
        try:
            mode = json.loads(msg.payload).get("mode")
        except (ValueError, AttributeError):
            return
        if mode not in ("auto", "dry", "rain"):
            return
        with self.lock:
            previous, self.mode = self.mode, mode
            print(f"mode: {previous} -> {mode}")
            if mode == "auto":
                self.publish_all()  # realign with the real weather

    def on_location(self, msg):
        try:
            city = json.loads(msg.payload).get("city")
        except (ValueError, AttributeError):
            return
        if not isinstance(city, str) or not city.strip():
            return
        with self.lock:
            self.pending_city = city.strip()[:MAX_CITY_LEN]
        self.wake.set()

    def change_city(self, city):
        """Resolve a city; on success switch place and read now, otherwise report the error."""
        found = geocode(city)
        with self.lock:
            if found:
                self.lat, self.lon, name = found
                self.next_poll = 0.0
                print(f"location: {name} ({self.lat}, {self.lon})")
            else:
                print(f"location: {city!r} not found, keeping ({self.lat}, {self.lon})")
                if self.weather:
                    self.weather = {**self.weather, "error": f"City not found: {city}"}
                    self.publish_weather(self.weather)

    def step(self):
        # HTTP calls happen outside the lock so the MQTT thread is never blocked.
        with self.lock:
            city, self.pending_city = self.pending_city, None
        if city:
            self.change_city(city)

        now = time.monotonic()
        field = None
        if now >= self.next_field_poll:
            field = fetch_weather(self.field_lat, self.field_lon, "field")
            self.next_field_poll = now + (POLL_S if field else min(POLL_S, 30))

        shown = None
        if now >= self.next_poll:
            with self.lock:
                lat, lon = self.lat, self.lon
            if (lat, lon) == (self.field_lat, self.field_lon):
                shown = field or self.field_weather  # same place: no second API call
            else:
                shown = fetch_weather(lat, lon, "display")
            self.next_poll = now + (POLL_S if shown else min(POLL_S, 30))

        with self.lock:
            if self.mode is None:  # no retained mode received: default to auto
                self.mode = "auto"
                self.publish_all()

            if field is not None:
                changed = self.field_weather is None or field["raining"] != self.field_weather["raining"]
                self.field_weather = field
                self.publish_field(field)
                if changed:
                    print(f"rain {'ON' if field['raining'] else 'OFF'} (mode={self.mode})")
                    if self.mode == "auto":  # manual modes: polling goes on, nothing is published
                        self.publish_all()

            if shown is not None:
                self.weather = shown
                self.publish_weather(shown)

    def run(self, stop):
        # Async connect: the service starts even if the broker is not up yet.
        self.client.connect_async(MQTT_HOST, MQTT_PORT)
        self.client.loop_start()
        print(f"rain started: {ZONES}, OpenWeather at ({LAT}, {LON}) every {POLL_S}s")
        while not stop.is_set():
            self.wake.wait(TICK_S)
            self.wake.clear()
            if not stop.is_set():
                self.step()
        with self.lock:
            # On shutdown reset to "off" only if we own the state (auto).
            if self.mode in (None, "auto"):
                for zone in ZONES:
                    self.publish_state(zone, "off").wait_for_publish(2)
        self.client.loop_stop()
        self.client.disconnect()


def main():
    if not (API_KEY and LAT and LON):
        raise SystemExit("OPENWEATHER_API_KEY, WEATHER_LAT and WEATHER_LON must be set in .env")
    stop = threading.Event()
    rain = Rain()

    def shutdown(*_):
        stop.set()
        rain.wake.set()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    rain.run(stop)


if __name__ == "__main__":
    main()
