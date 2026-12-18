"""Field insight (process-centric): the field now and over time, and the weather and the
forecast of any place.

Every SAMPLE_S seconds it reads what the central node reports on every zone (through the
field adapter) and stores one sample per zone in the history service. The user interfaces
(dashboard, and through it the MCP assistant) then ask for the samples of one zone:

  GET /field     the field now: each zone as the central node reports it, the field's weather
                 and the rain mode (field adapter); the dashboard reads it every second
  GET /history   every sample of a period, as recorded (by default the last 6 hours)
  GET /weather   the current weather of a city, or of the field's place (weather adapter):
                 each user picks the city the dashboard shows them
  GET /forecast  the 3-hourly forecast of a city, or of the field's place (weather adapter)

Any signed-in user may ask (checked with identity); /field also takes a service token (the
dashboard's poller, which has no user). Times are Europe/Rome: the query takes
'YYYY-MM-DDTHH:MM', the answers give 'YYYY-MM-DDTHH:MM:SS'.

Env: IDENTITY_URL, HISTORY_URL, FIELD_ADAPTER_URL, WEATHER_ADAPTER_URL, ZONES (the zones that exist).
API docs: http://localhost:5800/docs
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import Depends, HTTPException, Query

from common import localtime
from common.auth import get_principal, user_token
from common.calls import Calls
from common.service import create_app, example, run

PORT = 5800
SAMPLE_S = 10                        # one sample per zone every SAMPLE_S seconds
DEFAULT_PERIOD = timedelta(hours=6)  # without a start, the period is this long
IDENTITY_URL = os.environ.get("IDENTITY_URL", "http://localhost:5200").rstrip("/")
HISTORY_URL = os.environ.get("HISTORY_URL", "http://localhost:5700").rstrip("/")
FIELD_ADAPTER_URL = os.environ.get("FIELD_ADAPTER_URL", "http://localhost:5500").rstrip("/")
WEATHER_ADAPTER_URL = os.environ.get("WEATHER_ADAPTER_URL", "http://localhost:5510").rstrip("/")
ZONES = os.environ.get("ZONES", "zone1,zone2,zone3").split(",")

UTC_FMT = "%Y-%m-%dT%H:%M:%SZ"      # the history service's times
OUT_FMT = "%Y-%m-%dT%H:%M:%S"       # our answers' times (Rome)

Zone = Literal[tuple(ZONES)]        # an unknown zone is refused with 422

log = logging.getLogger("field_insight")
# identity is called with the user's token, the other services with our service token
services = Calls("field_insight", timeout=5)


# ---- times: Rome (naive) for our callers, UTC for the history service
def to_utc(rome):
    return rome.replace(tzinfo=localtime.TIMEZONE).astimezone(timezone.utc).strftime(UTC_FMT)


def to_rome(utc):
    return datetime.fromisoformat(utc).astimezone(localtime.TIMEZONE).strftime(OUT_FMT)


def period(start, end):
    """The asked period as naive Rome datetimes: `end` default the end of the current minute (so
    that what happened this second is in), `start` default DEFAULT_PERIOD before the end."""
    try:
        end = localtime.parse(end) if end else localtime.now() + timedelta(minutes=1)
        start = localtime.parse(start) if start else end - DEFAULT_PERIOD
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if start >= end:
        raise HTTPException(422, f"the start ({start:%Y-%m-%d %H:%M}) must be before the end ({end:%Y-%m-%d %H:%M})")
    return start, end


# ---- recording
def sample(zone, view, at):
    """One row of the history from central's view of a zone."""
    return {"zone": zone, "at": at,
            "soil": view["soil"]["median"], "threshold": view["decision"]["soil_threshold"],
            "temperature": view["air"]["temperature"], "humidity": view["air"]["humidity"],
            "vpd": view["vpd"]["kpa"], "sprinkler": view["sprinkler"]["state"] == "on", "rain": view["rain"] == "on",
            "mode": view["schedule"]["mode"], "reason": view["decision"]["reason"],
            "sensors": {sid: s["value"] for sid, s in view["sensors"].items()}}


async def record_loop():
    """Every SAMPLE_S seconds, on the multiples of SAMPLE_S (10:00:00, 10:00:10...), so that the
    samples of every zone share the same times."""
    while True:
        await asyncio.sleep(SAMPLE_S - time.time() % SAMPLE_S)
        at = datetime.fromtimestamp(round(time.time() / SAMPLE_S) * SAMPLE_S, timezone.utc).strftime(UTC_FMT)
        try:
            field = await services.call("GET", f"{FIELD_ADAPTER_URL}/zones")
            samples = [sample(zone, view, at) for zone, view in field["zones"].items()]
            if samples:     # none until central has its first readings
                await services.call("POST", f"{HISTORY_URL}/samples", json=samples)
        except Exception as exc:     # a lower service not up yet: this sample is lost, try the next one
            log.warning("sample %s not recorded: %s", at, getattr(exc, "detail", exc))


# ---- API
async def signed_in(token=Depends(user_token)):
    """Any active user (401 if the token is invalid, revoked or the user inactive)."""
    return await services.call("GET", f"{IDENTITY_URL}/users/me", token=token)


async def signed_in_or_service(principal=Depends(get_principal), token=Depends(user_token)):
    """A service (its token is enough), or any active user (checked with identity)."""
    return principal if principal["role"] == "service" else await signed_in(token)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(record_loop())
    yield
    task.cancel()
    await services.aclose()


DESCRIPTION = """\
**Process-centric layer.** Shows the field to the user interfaces, now and in the past, with the weather:

1. reads the field through the **field adapter**, and every 10 seconds records a sample of each zone in
**history**;
2. serves the current field, the recorded history, and the weather and forecast from the **weather adapter**;
3. checks the caller with **identity**.

**Called by:** the **dashboard**: its cards, charts, weather and the AI assistant's tools.

**Access:** a user token (any role); `/field` also accepts a service token.

**Times:** Europe/Rome."""

app = create_app(title="Field insight",
                 description=DESCRIPTION,
                 lifespan=lifespan)


# The examples in /docs, real answers
FIELD_EXAMPLE = {
    "field_weather": {"raining": False, "description": "broken clouds", "temperature": 4.2, "humidity": 81,
                      "wind_speed": 1.5, "location": "Trento", "lat": 46.07, "lon": 11.12,
                      "updated_at": "2026-12-18T14:37:11Z"},
    "zones": {"zone2": {
        "soil": {"median": 38.9},
        "sensors": {"soil-zone2-1": {"state": "online", "value": 44.35, "suspect": False},
                    "soil-zone2-2": {"state": "online", "value": 36.36, "suspect": False},
                    "soil-zone2-3": {"state": "online", "value": 38.92, "suspect": False}},
        "air": {"temperature": 4.36, "humidity": 80.02},
        "vpd": {"kpa": 0.167, "band": "low"},
        "sprinkler": {"state": "off"},
        "rain": "on",
        "schedule": {"mode": "suspend", "until": "2026-12-19T08:00"},
        "decision": {"action": None, "reason": "suspend by schedule: no irrigation", "soil_threshold": 25.5}}},
    "rain_mode": "rain",
}
HISTORY_EXAMPLE = {
    "zone": "zone2", "from": "2026-12-18T14:42:00", "to": "2026-12-18T15:44:00", "sample_s": 10, "samples": [
        {"at": "2026-12-18T15:43:40", "soil": 39.9, "threshold": 25.5, "temperature": 4.36, "humidity": 80.02,
         "vpd": 0.167, "sprinkler": False, "rain": False, "mode": "auto", "reason": "soil 40% >= threshold 25%",
         "sensors": {"soil-zone2-1": 45.47, "soil-zone2-2": 37.42, "soil-zone2-3": 39.94}},
        {"at": "2026-12-18T15:43:50", "soil": 38.9, "threshold": 25.5, "temperature": 4.36, "humidity": 80.02,
         "vpd": 0.167, "sprinkler": False, "rain": True, "mode": "suspend",
         "reason": "suspend by schedule: no irrigation",
         "sensors": {"soil-zone2-1": 44.35, "soil-zone2-2": 36.36, "soil-zone2-3": 38.92}}]}
WEATHER_EXAMPLE = {"raining": False, "description": "broken clouds", "temperature": 4.2, "humidity": 81,
                   "wind_speed": 1.5, "location": "Trento", "lat": 46.07, "lon": 11.12,
                   "updated_at": "2026-12-18T15:37:11"}
FORECAST_EXAMPLE = {"location": "Trento", "lat": 46.07, "lon": 11.12, "steps": [
    {"time": "2026-12-18T16:00", "raining": False, "description": "broken clouds", "temperature": 3.0,
     "humidity": 81, "wind_speed": 1.5, "rain_probability": 5},
    {"time": "2026-12-18T19:00", "raining": False, "description": "broken clouds", "temperature": 3.1,
     "humidity": 80, "wind_speed": 1.8, "rain_probability": 20},
    {"time": "2026-12-18T22:00", "raining": True, "description": "light rain", "temperature": 3.2,
     "humidity": 87, "wind_speed": 2.1, "rain_probability": 71}]}


@app.get("/field", summary="The field now", dependencies=[Depends(signed_in_or_service)],
         responses=example(FIELD_EXAMPLE))
async def field():
    """Each zone's current state, the field's weather and the rain mode. The dashboard reads it every
    second."""
    return await services.call("GET", f"{FIELD_ADAPTER_URL}/zones")


@app.get("/history", summary="History of a zone", dependencies=[Depends(signed_in)],
         responses=example(HISTORY_EXAMPLE))
async def history(zone: Zone,
                  start: Optional[str] = Query(None, alias="from",
                                               description="YYYY-MM-DDTHH:MM, default 6 hours before `to`"),
                  end: Optional[str] = Query(None, alias="to", description="YYYY-MM-DDTHH:MM (excluded), default now")):
    """The samples of a zone in a period (default the last 6 hours), for charts and questions about the
    past: soil and threshold (%), temperature, humidity, VPD, sprinkler, rain, mode, decision and each
    sensor. A gap means the system was off."""
    start, end = period(start, end)
    params = {"zone": zone, "from": to_utc(start), "to": to_utc(end)}
    samples = [{k: v for k, v in s.items() if k != "zone"} | {"at": to_rome(s["at"])}
               for s in await services.call("GET", f"{HISTORY_URL}/samples", params=params)]
    return {"zone": zone, "from": start.strftime(OUT_FMT), "to": end.strftime(OUT_FMT), "sample_s": SAMPLE_S,
            "samples": samples}


City = Query(None, min_length=1, max_length=100,
             description="A city, optionally with the country: Paris or Paris,FR. Default: the field's place")


@app.get("/weather", summary="Current weather", dependencies=[Depends(signed_in)],
         responses=example(WEATHER_EXAMPLE))
async def weather(city: Optional[str] = City):
    """Current weather of a city, or of the field's place, from the weather adapter. 404 if the city is
    unknown."""
    reading = await services.call("GET", f"{WEATHER_ADAPTER_URL}/weather", params={"city": city} if city else None)
    return reading | {"updated_at": to_rome(reading["updated_at"])}


@app.get("/forecast", summary="Weather forecast", dependencies=[Depends(signed_in)],
         responses=example(FORECAST_EXAMPLE))
async def forecast(city: Optional[str] = City,
                   hours: int = Query(24, ge=3, le=120, description="How far ahead, in hours (steps of 3 h)")):
    """3-hourly forecast of a city, or of the field's place, from the weather adapter. 404 if the city is
    unknown."""
    params = {"hours": hours} | ({"city": city} if city else {})
    return await services.call("GET", f"{WEATHER_ADAPTER_URL}/forecast", params=params)


if __name__ == "__main__":
    run(app, PORT)
