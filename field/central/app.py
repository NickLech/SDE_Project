"""Central node: fuses the readings of each zone, decides the irrigation, commands the
sprinklers and serves the result over HTTP: GET /zones, read by the field adapter.
API docs: http://localhost:5100/docs (5000 in the compose network).
The field is assumed ideal (every device online, every message delivered), so there is no
fault handling.

Inputs: the MQTT topics under field/<zone>/ (soil, sprinkler state and commands, rain,
irrigation mode), field/weather/field, and every TICK_S the air sensors of each zone over HTTP.
A sprinkler command without "source": "central" is a manual one.

Decision, every TICK_S for each zone. Precedence: manual > suspend > irrigate > auto.
- manual    central leaves the zone alone until the command ends
- suspend   no irrigation: a running one is stopped
- irrigate  the sprinkler stays on for the whole window, whatever the soil and the rain
            (an "on" for IRRIGATE_S, renewed halfway); it is turned off when the window ends
- auto      water when the soil drops below a threshold; the drier the air (higher VPD),
            the earlier and the longer:
              threshold = SOIL_DRY_BASE + VPD_GAIN * (VPD - VPD_REF)
              duration  = IRRIGATION_S * (1 + max(0, VPD - VPD_REF)), at most SPRINKLER_MAX_S
            and stop at SOIL_STOP; rain stops and blocks it
A new irrigation starts at least COOLDOWN_S after the last command (for a manual one,
after its end).
"""
import json
import math
import os
import statistics
import threading
import time
import urllib.request
from contextlib import asynccontextmanager
from typing import Literal, Optional

import paho.mqtt.client as mqtt
import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel, Field

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
ZONES = ["zone1", "zone2", "zone3"]
PORT = 5000

TICK_S = 1                  # fusion + decision cycle
SUSPECT_DELTA = 15          # %: a soil sensor this far from the zone median is suspect
VPD_LOW, VPD_OK, VPD_HIGH, VPD_STRESS = 0.4, 0.8, 1.2, 1.6   # kPa, see vpd_band()
SOIL_DRY_BASE = 35          # %: auto threshold at VPD = VPD_REF
VPD_REF = 0.8               # kPa
VPD_GAIN = 15               # % of threshold per kPa of VPD
SOIL_STOP = 70              # %: irrigation stops at this moisture
IRRIGATION_S = 20           # s: auto irrigation at VPD <= VPD_REF
SPRINKLER_MAX_S = 120       # s: longest irrigation started by central
SPRINKLER_DEFAULT_S = 30    # s: a command without duration_s (same default as the sprinkler)
COOLDOWN_S = 60             # s: from a command to the next start
IRRIGATE_S = 60             # s: "on" command of an irrigate window, renewed every IRRIGATE_S / 2

# What central knows about each zone (time.monotonic() times), updated by MQTT messages.
field = {zone: {
    "soil": {},                                    # sensor_id -> %
    "sprinkler": "off",
    "rain": "off",
    "schedule": {"mode": "auto", "until": None},
    "manual_until": 0.0,                           # end of the last manual command
    "next_start": 0.0,                             # end of the cooldown
    "renew_at": 0.0,                               # irrigate window: when to renew the "on" (0: none)
} for zone in ZONES}
views = {}                                         # zone -> view served by the API, updated every tick
field_weather = None                               # latest field/weather/field reading

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="central")


def on_connect(client, userdata, flags, reason_code, properties):
    # here, so it is renewed after every reconnect
    topics = ("soil/+", "sprinkler/state", "sprinkler/cmd", "rain/state", "irrigation/mode")
    client.subscribe([(f"field/+/{topic}", 1) for topic in topics] + [("field/weather/field", 1)])


def on_message(client, userdata, msg):
    global field_weather
    data, now = json.loads(msg.payload), time.monotonic()
    match msg.topic.split("/"):
        case ["field", "weather", "field"]:
            field_weather = data
        case ["field", zone, "soil", sensor_id]:
            field[zone]["soil"][sensor_id] = data["value"]
        case ["field", zone, ("sprinkler" | "rain") as kind, "state"]:
            field[zone][kind] = data["state"]
        case ["field", zone, "sprinkler", "cmd"] if data.get("source") != "central":    # a manual command
            end = now + data.get("duration_s", SPRINKLER_DEFAULT_S) if data["action"] == "on" else now
            field[zone]["manual_until"], field[zone]["next_start"] = end, end + COOLDOWN_S
        case ["field", zone, "irrigation", "mode"]:
            field[zone]["schedule"] = data


def read(zone, name, port):
    with urllib.request.urlopen(f"http://{zone}:{port}/zones/{zone}/{name}", timeout=2) as response:
        return json.load(response)["value"]


def vpd_kpa(t, rh):
    """Vapour pressure deficit (kPa), Tetens formula for the saturation pressure."""
    return 0.6108 * math.exp(17.27 * t / (t + 237.3)) * (1 - rh / 100)


def vpd_band(kpa):
    """low (too humid) below VPD_LOW, optimal VPD_OK..VPD_HIGH, stress above VPD_STRESS, ok otherwise."""
    if kpa < VPD_LOW:
        return "low"
    if VPD_OK <= kpa <= VPD_HIGH:
        return "optimal"
    return "stress" if kpa > VPD_STRESS else "ok"


def decide(z, soil, threshold, now):
    """Return (action, reason) for one zone: action is "on", "off" or None."""
    on, raining, mode = z["sprinkler"] == "on", z["rain"] == "on", z["schedule"]["mode"]
    if now < z["manual_until"]:
        return None, "manual command active"
    if mode == "suspend":
        return ("off", "stop") if on else (None, "no irrigation")
    if mode == "irrigate":                          # on all along the window: no threshold, no rain check
        if not on and now < z["next_start"]:
            return None, f"cooldown ({z['next_start'] - now:.0f}s left)"
        return ("on", "watering") if not on or now >= z["renew_at"] else (None, "watering")
    if z["renew_at"]:                               # an irrigate window has just ended
        return ("off", "irrigate window over") if on else (None, "irrigate window over")
    if on:
        if raining:
            return "off", "raining: stop"
        if soil >= SOIL_STOP:
            return "off", f"soil {soil:.0f}% >= stop level {SOIL_STOP}%"
        return None, "sprinkler already on"
    if raining:
        return None, "raining: not irrigating"
    if soil >= threshold:
        return None, f"soil {soil:.0f}% >= threshold {threshold:.0f}%"
    if now < z["next_start"]:
        return None, f"soil {soil:.0f}% < threshold {threshold:.0f}%, cooldown ({z['next_start'] - now:.0f}s left)"
    return "on", f"soil {soil:.0f}% < threshold {threshold:.0f}%"


def control_zone(zone, now):
    """Read the air sensors, fuse the readings, decide, send the command and update the view."""
    z = field[zone]
    soil = dict(z["soil"])                         # a copy: the MQTT thread may add a sensor meanwhile
    try:
        t, rh = read(zone, "temperature", 5001), read(zone, "humidity", 5002)
    except OSError:
        return                                     # startup: no zone or no weather reading yet (503)
    if not soil:
        return                                     # startup: no soil reading yet
    median, kpa, mode = round(statistics.median(soil.values()), 1), vpd_kpa(t, rh), z["schedule"]["mode"]

    threshold = SOIL_DRY_BASE + VPD_GAIN * (kpa - VPD_REF)
    duration = IRRIGATE_S if mode == "irrigate" else min(SPRINKLER_MAX_S, IRRIGATION_S * (1 + max(0, kpa - VPD_REF)))
    action, reason = decide(z, median, threshold, now)
    if mode != "auto":
        reason = f"{mode} by schedule: {reason}"
    if action:
        cmd = {"action": action, "source": "central"} | ({"duration_s": round(duration)} if action == "on" else {})
        client.publish(f"field/{zone}/sprinkler/cmd", json.dumps(cmd), qos=1)
        z["next_start"] = now + COOLDOWN_S
        if not (mode == "irrigate" and z["renew_at"]):     # the start of an irrigate window, not each renewal
            print(f"{zone}: {cmd} ({reason})")
    if mode == "irrigate" and action == "on":
        z["renew_at"] = now + IRRIGATE_S / 2
    elif mode != "irrigate":
        z["renew_at"] = 0.0

    views[zone] = {
        "soil": {"median": median},
        "sensors": {sid: {"state": "online", "value": value, "suspect": abs(value - median) > SUSPECT_DELTA}
                    for sid, value in sorted(soil.items())},
        "air": {"temperature": t, "humidity": rh},
        "vpd": {"kpa": round(kpa, 3), "band": vpd_band(kpa)},
        "sprinkler": {"state": z["sprinkler"]},
        "rain": z["rain"],
        "schedule": z["schedule"],
        "decision": {"action": action, "reason": reason, "soil_threshold": round(threshold, 1)},
    }


def control_loop():
    while True:
        now = time.monotonic()
        for zone in ZONES:
            control_zone(zone, now)
        time.sleep(TICK_S)


# ---- API
class Soil(BaseModel):
    median: float = Field(description="Median of the zone's soil sensors (%), 1 decimal")


class Sensor(BaseModel):
    state: Literal["online"]
    value: float = Field(description="Moisture (%)")
    suspect: bool = Field(description=f"More than {SUSPECT_DELTA} % from the median")


class Air(BaseModel):
    temperature: float = Field(description="°C, from the zone's temperature sensor")
    humidity: float = Field(description="% RH, from the zone's humidity sensor")


class Vpd(BaseModel):
    kpa: float = Field(description="Vapour pressure deficit (kPa), 3 decimals")
    band: Literal["low", "ok", "optimal", "stress"] = Field(
        description=f"low below {VPD_LOW}, optimal {VPD_OK}..{VPD_HIGH}, stress above {VPD_STRESS}, ok otherwise")


class Sprinkler(BaseModel):
    state: Literal["on", "off"]


class Schedule(BaseModel):
    mode: Literal["auto", "suspend", "irrigate"]
    until: Optional[str] = Field(description="YYYY-MM-DDTHH:MM (Rome), as set through the field adapter")


class Decision(BaseModel):
    action: Optional[Literal["on", "off"]] = Field(description="The command sent this second, if any")
    reason: str
    soil_threshold: float = Field(description="Auto threshold (%) at the current VPD, 1 decimal")


class Zone(BaseModel):
    soil: Soil
    sensors: dict[str, Sensor] = Field(description="Keyed by sensor id (soil-<zone>-<index>)")
    air: Air
    vpd: Vpd
    sprinkler: Sprinkler
    rain: Literal["on", "off"]
    schedule: Schedule
    decision: Decision


EXAMPLE = {     # a real answer (one zone shown)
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
}


class FieldView(BaseModel):
    model_config = {"json_schema_extra": {"examples": [EXAMPLE]}}
    field_weather: Optional[dict] = Field(description="Latest OpenWeather reading of the field's place, as the "
                                                      "weather adapter publishes it on field/weather/field; null "
                                                      "until the first one")
    zones: dict[Literal[tuple(ZONES)], Zone]


@asynccontextmanager
async def lifespan(_app):
    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(MQTT_HOST)  # central starts even if the broker is not up yet
    client.loop_start()
    threading.Thread(target=control_loop, daemon=True).start()
    print(f"central started: zones {ZONES}, port {PORT}")
    yield
    client.loop_stop()


DESCRIPTION = f"""\
**Simulated field.** The central node of the simulated irrigation field. Every second, for each zone, it
combines the soil, temperature and humidity readings, decides whether to water and commands the sprinkler.
It receives the readings and each zone's schedule mode over MQTT (see `central-mqtt.yaml`) and serves the
result here.

**Called by:** the **field adapter**, the only way the rest of the system reaches the field.

**Decision:** manual > suspend > irrigate > auto. In auto a zone is watered when its soil moisture drops below
`{SOIL_DRY_BASE} + {VPD_GAIN} × (VPD − {VPD_REF})` %, until it reaches {SOIL_STOP} % or it rains.

**Access:** no token, the service is only reachable inside the compose network."""

app = FastAPI(title="Central node", lifespan=lifespan,
              description=DESCRIPTION)


@app.get("/health", summary="Health check",
         responses={200: {"content": {"application/json": {"example": {"status": "ok"}}}}})
def health():
    """Used by Docker Compose to know the service is up."""
    return {"status": "ok"}


@app.get("/zones", summary="Current state of every zone")
def zones() -> FieldView:
    """Each zone's soil moisture, sensors, air, VPD, sprinkler, rain, schedule mode and latest decision,
    plus the field's weather. The field adapter reads it every second. A zone appears after its first
    readings."""
    return {"field_weather": field_weather, "zones": views}


def openapi():
    """FastAPI drops every null from the spec, even inside the examples: put EXAMPLE back as written."""
    if app.openapi_schema is None:
        FastAPI.openapi(app)["components"]["schemas"]["FieldView"]["examples"] = [EXAMPLE]
    return app.openapi_schema


app.openapi = openapi


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")   # no line for every request
