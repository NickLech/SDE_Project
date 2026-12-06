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
from common.service import create_app, run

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
        description="auto: the central node decides; suspend: no irrigation; irrigate: sprinklers on for the whole period")
    until: Optional[str] = Field(None, description="When the mode ends, YYYY-MM-DDTHH:MM (Rome); shown, not enforced")


class ZoneMode(Mode):
    zone: Zone


class RainMode(BaseModel):
    mode: Literal["auto", "dry", "rain"] = Field(
        description="auto: it rains when it really rains at the field (weather adapter); dry: no rain; rain: rain on every zone")


class RainModeOut(BaseModel):
    rain_mode: Literal["auto", "dry", "rain"]


EXAMPLES = {
    "suspend": {"summary": "Suspend until tomorrow 8:00", "value": {"mode": "suspend", "until": "2026-12-04T08:00"}},
    "auto": {"summary": "Back to auto", "value": {"mode": "auto", "until": None}},
}
RAIN_EXAMPLES = {
    "rain": {"summary": "Rain on every zone", "value": {"mode": "rain"}},
    "auto": {"summary": "Follow the real weather again", "value": {"mode": "auto"}},
}

app = create_app(title="Field adapter",
                 description="REST access to the IoT field. Every route except /health needs a service token "
                             "(`python -m common.tokens <name>`).")


@app.get("/modes", dependencies=[Depends(require_service)])
def get_modes() -> dict[str, Mode]:
    """Current mode of every zone (auto if never set)."""
    return modes


@app.get("/zones", dependencies=[Depends(require_service)])
def get_zones():
    """What the central node reports now (its GET /zones: field_weather and the view of each zone, see
    docs/api/central-http.yaml), plus rain_mode. A zone is missing until central has its first readings."""
    with urllib.request.urlopen(f"{CENTRAL_URL}/zones", timeout=3) as response:
        return {**json.load(response), "rain_mode": rain_mode}


@app.put("/zones/{zone}/mode", dependencies=[Depends(require_service)])
def set_mode(zone: Zone, body: Mode = Body(openapi_examples=EXAMPLES)) -> ZoneMode:
    """Set the irrigation mode of a zone, where the central node reads it."""
    modes[zone] = body.model_dump()
    publish(MODE_TOPIC.format(zone=zone), modes[zone]).wait_for_publish()
    return {"zone": zone, **modes[zone]}


@app.put("/rain-mode", dependencies=[Depends(require_service)])
def set_rain_mode(body: RainMode = Body(openapi_examples=RAIN_EXAMPLES)) -> RainModeOut:
    """Override the rain on every zone (a control of the field simulator), or follow the real weather
    again (auto). The rain state of every zone is published at once."""
    global rain_mode
    rain_mode = body.mode
    for message in [publish(RAIN_MODE_TOPIC, {"mode": rain_mode}), *publish_rain()]:
        message.wait_for_publish()
    return {"rain_mode": rain_mode}


if __name__ == "__main__":
    client.connect_async(MQTT_HOST)   # the adapter starts even if the broker is not up yet
    client.loop_start()
    run(app, PORT)
