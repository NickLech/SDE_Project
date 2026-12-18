"""Weather adapter: real weather from OpenWeather, current and forecast, for the field and any city.

The field: every WEATHER_POLL_S seconds the current weather of the field's place (WEATHER_LAT,
WEATHER_LON) is published, retained, on

  field/weather/field   {"raining", "description", "temperature", "humidity", "wind_speed",
                         "location", "lat", "lon", "updated_at"}

read by the temperature and humidity sensors, by central and by the field adapter, which sets
the rain of every zone from "raining". If OpenWeather cannot be reached the last reading stays.

REST (service token), for the dashboard and the assistant through field_insight:
- GET /weather[?city=]    the current weather of a city, or the field's last reading
- GET /forecast[?city=]   the 3-hourly forecast of a city or of the field's place
A city's answers are kept WEATHER_POLL_S seconds too, so many users on one city cost one call.
API docs: http://localhost:5510/docs
"""
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Optional

import paho.mqtt.client as mqtt
from fastapi import Depends, HTTPException, Query

from common import localtime
from common.auth import require_service
from common.service import create_app, example, run

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = 5510
FIELD_TOPIC = "field/weather/field"
API_KEY = os.environ["OPENWEATHER_API_KEY"]
FIELD_PLACE = {"lat": os.environ["WEATHER_LAT"], "lon": os.environ["WEATHER_LON"]}
POLL_S = int(os.environ.get("WEATHER_POLL_S", 600))
OPENWEATHER_URL = os.environ.get("OPENWEATHER_URL", "https://api.openweathermap.org")   # a fake API in tests

log = logging.getLogger("weather_adapter")
field_weather = None    # last reading of the field's place
cache = {}              # (path, place) -> (monotonic time, OpenWeather answer)


def openweather(path, place):
    """GET data/2.5/<path> ("weather" or "forecast") for {"q": city} or {"lat", "lon"}: the JSON
    answer, or None if OpenWeather cannot be reached; 404 for an unknown city. The URL holds
    the API key, so it is never logged."""
    query = urllib.parse.urlencode(place | {"appid": API_KEY, "units": "metric"})
    try:
        with urllib.request.urlopen(f"{OPENWEATHER_URL}/data/2.5/{path}?{query}", timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(404, f"City not found: {place.get('q')}")
        log.warning("%s: OpenWeather answered %s", path, exc.code)
    except OSError as exc:
        log.warning("%s: OpenWeather cannot be reached (%s)", path, exc)
    return None


def cached(path, place):
    """openweather(), asked again only after WEATHER_POLL_S; 502 if OpenWeather cannot be reached."""
    key = (path, json.dumps(place).lower())
    at, data = cache.get(key, (0, None))
    if data is None or time.monotonic() - at >= POLL_S:
        data = openweather(path, place)
        if data is None:
            raise HTTPException(502, "OpenWeather cannot be reached")
        cache[key] = (time.monotonic(), data)
    return data


def conditions(data):
    """The fields kept of one OpenWeather condition (the current weather or a forecast step)."""
    return {
        # 2xx thunderstorm, 3xx drizzle, 5xx rain, or a rain volume reported
        "raining": any(200 <= w["id"] < 600 for w in data["weather"]) or bool(data.get("rain")),
        "description": ", ".join(w["description"] for w in data["weather"]),
        "temperature": data["main"]["temp"],
        "humidity": data["main"]["humidity"],
        "wind_speed": data["wind"]["speed"],
    }


def current(data):
    return conditions(data) | {
        "location": data["name"] or None, "lat": data["coord"]["lat"], "lon": data["coord"]["lon"],
        "updated_at": datetime.fromtimestamp(data["dt"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def forecast(data, hours):
    end = time.time() + hours * 3600
    city = data["city"]
    return {"location": city["name"] or None, "lat": city["coord"]["lat"], "lon": city["coord"]["lon"],
            "steps": [{"time": datetime.fromtimestamp(step["dt"], localtime.TIMEZONE).strftime(localtime.FMT),
                       **conditions(step), "rain_probability": round(step["pop"] * 100)}
                      for step in data["list"] if step["dt"] <= end]}


# ---- the field
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="weather-adapter")


def publish_field():
    client.publish(FIELD_TOPIC, json.dumps(field_weather), qos=1, retain=True)


def on_connect(client, userdata, flags, reason_code, properties):
    if field_weather:       # again, in case the broker restarted without its retained messages
        publish_field()


def poll_field():
    global field_weather
    while True:
        data = openweather("weather", FIELD_PLACE)
        if data:
            field_weather = current(data)
            publish_field()
            log.info("field: %s, %sC", field_weather["description"], field_weather["temperature"])
        time.sleep(POLL_S)


# ---- API
DESCRIPTION = """\
**Adapter layer.** Gets the current weather and the forecast from **OpenWeather**, for the field's place or
any city. It also publishes the field's weather over MQTT, where the simulated sensors and the central node
read it.

**Called by:** **field_insight**.

**Access:** a service token."""

app = create_app(title="Weather adapter",
                 description=DESCRIPTION)
City = Query(None, min_length=1, max_length=100,
             description="A city, optionally with the country: Paris or Paris,FR. Default: the field's place")


WEATHER_EXAMPLE = {"raining": False, "description": "broken clouds", "temperature": 4.2, "humidity": 81,
                   "wind_speed": 1.5, "location": "Trento", "lat": 46.07, "lon": 11.12,
                   "updated_at": "2026-12-18T14:37:11Z"}
FORECAST_EXAMPLE = {"location": "Trento", "lat": 46.07, "lon": 11.12, "steps": [
    {"time": "2026-12-18T16:00", "raining": False, "description": "broken clouds", "temperature": 3.0,
     "humidity": 81, "wind_speed": 1.5, "rain_probability": 5},
    {"time": "2026-12-18T19:00", "raining": False, "description": "broken clouds", "temperature": 3.1,
     "humidity": 80, "wind_speed": 1.8, "rain_probability": 20},
    {"time": "2026-12-18T22:00", "raining": True, "description": "light rain", "temperature": 3.2,
     "humidity": 87, "wind_speed": 2.1, "rain_probability": 71}]}


@app.get("/weather", summary="Current weather", dependencies=[Depends(require_service)],
         responses=example(WEATHER_EXAMPLE))
def get_weather(city: Optional[str] = City):
    """Current conditions of a city, or of the field's place: `raining`, `description`, `temperature` (°C),
    `humidity` (%), `wind_speed` (m/s), `location`, `lat`, `lon`, `updated_at`. 404 if the city is
    unknown."""
    if city:
        return current(cached("weather", {"q": city.strip()}))
    if field_weather is None:
        raise HTTPException(503, "no reading of the field yet")
    return field_weather


@app.get("/forecast", summary="Weather forecast", dependencies=[Depends(require_service)],
         responses=example(FORECAST_EXAMPLE))
def get_forecast(city: Optional[str] = City,
                 hours: int = Query(24, ge=3, le=120, description="How far ahead, in hours (steps of 3 h)")):
    """3-hourly forecast of a city, or of the field's place, up to `hours` ahead. Each step has `time`
    (Rome), `raining`, `description`, `temperature`, `humidity`, `wind_speed` and `rain_probability`
    (%). 404 if the city is unknown."""
    return forecast(cached("forecast", {"q": city.strip()} if city else FIELD_PLACE), hours)


if __name__ == "__main__":
    client.on_connect = on_connect
    client.connect_async(MQTT_HOST)     # the adapter starts even if the broker is not up yet
    client.loop_start()
    threading.Thread(target=poll_field, daemon=True).start()
    run(app, PORT)
