"""Field adapter: REST in front of the IoT field, so the other services never talk to the
MQTT broker or the central node. It publishes, retained:

  field/<zone>/irrigation/mode   {"mode": "auto"|"suspend"|"irrigate", "until": "YYYY-MM-DDTHH:MM"|null}
  field/rain/mode                {"mode": "auto"|"dry"|"rain"}
  field/<zone>/rain/state        {"state": "on"|"off"}: the override in dry/rain; in auto the real
                                 weather, "raining" of field/weather/field (weather adapter)

The central node reads the irrigation modes, central and the soil sensors the rain state. The
adapter subscribes to its own topics too, so after a restart it still knows them. It also
relays what central reports on every zone (GET /zones). The field is assumed ideal (broker
and central always up).
API docs: http://localhost:5500/docs
"""
import json
import os
import urllib.request
from typing import Literal, Optional

import paho.mqtt.client as mqtt
from fastapi import Body, Depends
from pydantic import BaseModel, Field

from common.auth import require_service
from common.service import create_app, example, run

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
CENTRAL_URL = "http://central:5000"
ZONES = ["zone1", "zone2", "zone3"]
PORT = 5500
MODE_TOPIC = "field/{zone}/irrigation/mode"
RAIN_MODE_TOPIC = "field/rain/mode"
WEATHER_TOPIC = "field/weather/field"

Zone = Literal[tuple(ZONES)]            # an unknown zone is refused with 422

modes = {zone: {"mode": "auto", "until": None} for zone in ZONES}   # current mode of each zone
rain_mode = "auto"
raining = None          # whether it really rains at the field; None until the first weather reading


def publish(topic, payload):
    """Retained; wait_for_publish() on the result returns once the broker has it."""
    return client.publish(topic, json.dumps(payload), qos=1, retain=True)


def publish_rain():
    """The rain state of every zone: the override in dry/rain, the real weather in auto."""
    on = raining if rain_mode == "auto" else rain_mode == "rain"
    if on is None:
        return []
    return [publish(f"field/{zone}/rain/state", {"state": "on" if on else "off"}) for zone in ZONES]


def on_connect(client, userdata, flags, reason_code, properties):
    topics = [MODE_TOPIC.format(zone="+"), RAIN_MODE_TOPIC, WEATHER_TOPIC]
    client.subscribe([(topic, 1) for topic in topics])     # here, so it is renewed after every reconnect


def on_message(client, userdata, msg):
    global rain_mode, raining
    data = json.loads(msg.payload)
    if msg.topic == RAIN_MODE_TOPIC:
        rain_mode = data["mode"]
        publish_rain()
    elif msg.topic == WEATHER_TOPIC:
        raining = data["raining"]
        publish_rain()
    else:
        modes[msg.topic.split("/")[1]] = data


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="field-adapter")
client.on_connect, client.on_message = on_connect, on_message


class Mode(BaseModel):
    mode: Literal["auto", "suspend", "irrigate"] = Field(
        description="auto: the central node decides; suspend: no irrigation; irrigate: sprinklers on for the "
                    "whole period")
    until: Optional[str] = Field(None, description="When the mode ends, YYYY-MM-DDTHH:MM (Rome); shown, not enforced")


class ZoneMode(Mode):
    zone: Zone


class RainMode(BaseModel):
    mode: Literal["auto", "dry", "rain"] = Field(
        description="auto: it rains when it really rains at the field (weather adapter); dry: no rain; rain: rain on every zone")


class RainModeOut(BaseModel):
    rain_mode: Literal["auto", "dry", "rain"]


EXAMPLES = {
    "suspend": {"summary": "Suspend until tomorrow 8:00", "value": {"mode": "suspend", "until": "2026-12-19T08:00"}},
    "auto": {"summary": "Back to auto", "value": {"mode": "auto", "until": None}},
}
RAIN_EXAMPLES = {
    "rain": {"summary": "Rain on every zone", "value": {"mode": "rain"}},
    "auto": {"summary": "Follow the real weather again", "value": {"mode": "auto"}},
}

DESCRIPTION = """\
**Adapter layer.** The REST gateway to the simulated IoT field. It reads the field's state from the
**central node** and sends it commands over **MQTT**: each zone's irrigation mode and the rain override.

**Called by:** **irrigation_control** (applies the schedule, sets the rain override), **field_insight** (shows
and records the field) and **notification** (watches the rain).

**Access:** a service token."""

app = create_app(title="Field adapter",
                 description=DESCRIPTION)


MODES_EXAMPLE = {"zone1": {"mode": "auto", "until": "2026-12-21T06:30"},
                 "zone2": {"mode": "suspend", "until": "2026-12-19T08:00"},
                 "zone3": {"mode": "auto", "until": None}}


@app.get("/modes", summary="Current mode of every zone", dependencies=[Depends(require_service)],
         responses=example(MODES_EXAMPLE))
def get_modes() -> dict[str, Mode]:
    """The irrigation mode last set on each zone (auto if never set). irrigation_control compares it with
    the scheduled one."""
    return modes


ZONES_EXAMPLE = {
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


@app.get("/zones", summary="Current state of the field", dependencies=[Depends(require_service)],
         responses=example(ZONES_EXAMPLE))
def get_zones():
    """Each zone's state as the central node reports it, the field's weather and the rain mode. A zone
    appears after its first readings."""
    with urllib.request.urlopen(f"{CENTRAL_URL}/zones", timeout=3) as response:
        return {**json.load(response), "rain_mode": rain_mode}


@app.put("/zones/{zone}/mode", summary="Set a zone's mode", dependencies=[Depends(require_service)],
         responses=example({"mode": "suspend", "until": "2026-12-19T08:00", "zone": "zone2"}))
def set_mode(zone: Zone, body: Mode = Body(openapi_examples=EXAMPLES)) -> ZoneMode:
    """Sends a zone's irrigation mode (auto, suspend or irrigate) to the central node, which applies it at
    once. Called by irrigation_control when the schedule changes."""
    modes[zone] = body.model_dump()
    publish(MODE_TOPIC.format(zone=zone), modes[zone]).wait_for_publish()
    return {"zone": zone, **modes[zone]}


@app.put("/rain-mode", summary="Override the rain", dependencies=[Depends(require_service)],
         responses=example({"rain_mode": "rain"}))
def set_rain_mode(body: RainMode = Body(openapi_examples=RAIN_EXAMPLES)) -> RainModeOut:
    """Forces rain or dry weather on every zone of the simulator, or goes back to the real weather (auto).
    Called by irrigation_control."""
    global rain_mode
    rain_mode = body.mode
    for message in [publish(RAIN_MODE_TOPIC, {"mode": rain_mode}), *publish_rain()]:
        message.wait_for_publish()
    return {"rain_mode": rain_mode}


if __name__ == "__main__":
    client.connect_async(MQTT_HOST)   # the adapter starts even if the broker is not up yet
    client.loop_start()
    run(app, PORT)
