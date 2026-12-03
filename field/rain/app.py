"""Rain service: real weather from OpenWeather for all zones, single MQTT client.

Env: MQTT_HOST, MQTT_PORT, OPENWEATHER_API_KEY, WEATHER_LAT, WEATHER_LON,
     WEATHER_POLL_S (600)

Topics (QoS 1, retained):
- field/<zone>/rain/state  {"state": "on"|"off"}          (published here)
- field/rain/mode          {"mode": "auto"|"dry"|"rain"}  (published by the dashboard)
- field/weather            {"raining", "description", "temperature", "feels_like", "humidity",
                            "wind_speed", "clouds", "location", "updated_at"}   (published here)

field/weather always carries the real OpenWeather reading, whatever the mode: the
dashboard shows it and central serves it (GET /weather) to the dashboard and to the bot.

Every WEATHER_POLL_S seconds the current weather at WEATHER_LAT/WEATHER_LON is read
from the OpenWeather "Current weather" API. It is raining when the condition code is
drizzle (3xx), rain (5xx) or thunderstorm (2xx), or when the response reports rain
volume in the last hour.

The state is published only in "auto". In "dry"/"rain" the dashboard owns it:
polling keeps running but nothing is published. Switching back to "auto"
republishes the last known weather. If the API cannot be reached the last known
state is kept; until the first successful reading nothing is published.
"""
import json
import os
import signal
import threading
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

API_KEY = os.environ.get("OPENWEATHER_API_KEY", "").strip()
LAT = os.environ.get("WEATHER_LAT", "").strip()
LON = os.environ.get("WEATHER_LON", "").strip()
POLL_S = int(os.environ.get("WEATHER_POLL_S", 600))
API_URL = "https://api.openweathermap.org/data/2.5/weather"
HTTP_TIMEOUT_S = 10

TICK_S = 5
POLL_TICKS = max(1, POLL_S // TICK_S)


def fetch_weather():
    """Return the current weather as a dict, or None if the reading failed."""
    query = urllib.parse.urlencode({"lat": LAT, "lon": LON, "appid": API_KEY, "units": "metric"})
    try:
        with urllib.request.urlopen(f"{API_URL}?{query}", timeout=HTTP_TIMEOUT_S) as resp:
            data = json.load(resp)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        # The URL (and so the key) is not printed on purpose.
        print(f"weather: request failed ({type(exc).__name__}: {getattr(exc, 'reason', exc)})")
        return None
    conditions = [w for w in data.get("weather", []) if isinstance(w, dict)]
    main, wind = data.get("main") or {}, data.get("wind") or {}
    raining = any(200 <= w.get("id", 0) < 600 for w in conditions)  # 2xx storm, 3xx drizzle, 5xx rain
    raining = raining or bool(data.get("rain"))
    weather = {
        "raining": raining,
        "description": ", ".join(w.get("description", "?") for w in conditions) or None,
        "temperature": main.get("temp"),
        "feels_like": main.get("feels_like"),
        "humidity": main.get("humidity"),
        "wind_speed": wind.get("speed"),
        "clouds": (data.get("clouds") or {}).get("all"),
        "location": data.get("name") or None,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    print(f"weather: {weather['description'] or 'n/a'}, {weather['temperature']}C -> "
          f"{'rain' if raining else 'dry'}")
    return weather


class Rain:
    def __init__(self):
        self.ticks = POLL_TICKS            # poll immediately on the first step
        self.raining = None                # last known weather; None until the first reading
        self.weather = None                # last full reading, republished on reconnect
        # None until the retained mode arrives; step() falls back to "auto".
        self.mode = None
        # on_message runs on the MQTT thread, step() on the main thread.
        self.lock = threading.Lock()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="rain-service")
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def publish_weather(self, weather):
        self.client.publish(WEATHER_TOPIC, json.dumps(weather), qos=1, retain=True)

    def publish_state(self, zone, state):
        return self.client.publish(
            f"field/{zone}/rain/state", json.dumps({"state": state}), qos=1, retain=True
        )

    def publish_all(self):
        if self.raining is None:           # no reading yet: nothing to say
            return
        state = "on" if self.raining else "off"
        for zone in ZONES:
            self.publish_state(zone, state)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        client.subscribe(MODE_TOPIC, qos=1)
        with self.lock:
            if self.weather:
                self.publish_weather(self.weather)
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
            print(f"mode: {previous} -> {mode}")
            if mode == "auto":
                self.publish_all()  # realign with the real weather

    def step(self):
        # The HTTP call happens outside the lock so the MQTT thread is never blocked.
        self.ticks += 1
        weather = None
        if self.ticks >= POLL_TICKS:
            self.ticks = 0
            weather = fetch_weather()

        with self.lock:
            if self.mode is None:  # no retained mode received: default to auto
                self.mode = "auto"
                self.publish_all()

            if weather is not None:
                self.weather = weather
                self.publish_weather(weather)
            raining = None if weather is None else weather["raining"]
            if raining is not None and raining != self.raining:
                self.raining = raining
                print(f"rain {'ON' if raining else 'OFF'} (mode={self.mode})")
                if self.mode == "auto":  # manual modes: polling goes on, nothing is published
                    self.publish_all()

    def run(self, stop):
        # Async connect: the service starts even if the broker is not up yet.
        self.client.connect_async(MQTT_HOST, MQTT_PORT)
        self.client.loop_start()
        print(f"rain started: {ZONES}, OpenWeather at ({LAT}, {LON}) every {POLL_TICKS * TICK_S}s")
        while not stop.wait(TICK_S):
            self.step()
        with self.lock:
            # On shutdown reset to "off" only if we own the state (auto).
            if self.mode in (None, "auto"):
                self.raining = False
                for zone in ZONES:
                    self.publish_state(zone, "off").wait_for_publish(2)
        self.client.loop_stop()
        self.client.disconnect()


def main():
    if not (API_KEY and LAT and LON):
        raise SystemExit("OPENWEATHER_API_KEY, WEATHER_LAT and WEATHER_LON must be set in .env")
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    Rain().run(stop)


if __name__ == "__main__":
    main()
