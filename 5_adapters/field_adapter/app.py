"""Field adapter: REST in front of the IoT field, so the other services never talk to the
MQTT broker. It sets the irrigation mode of each zone, published retained on

  field/<zone>/irrigation/mode   {"mode": "auto"|"suspend"|"irrigate", "until": "YYYY-MM-DDTHH:MM"|null}

where the central node reads it. The adapter subscribes to the same topic, so after a
restart it still knows the mode of every zone. The field is assumed ideal (broker always up).

Env: MQTT_HOST, MQTT_PORT, ZONES, PORT, JWT_SECRET. API docs: http://localhost:5500/docs
"""
import json
import os
from typing import Literal, Optional

import paho.mqtt.client as mqtt
import uvicorn
from fastapi import Body, Depends, FastAPI
from pydantic import BaseModel, Field

from common.auth import require_service

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ZONES = os.environ.get("ZONES", "zone1,zone2,zone3").split(",")
PORT = int(os.environ.get("PORT", 5500))
TOPIC = "field/{zone}/irrigation/mode"

Zone = Literal[tuple(ZONES)]            # an unknown zone is refused with 422

modes = {zone: {"mode": "auto", "until": None} for zone in ZONES}   # current mode of each zone


def on_message(client, userdata, msg):
    modes[msg.topic.split("/")[1]] = json.loads(msg.payload)


client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="field-adapter")
client.on_message = on_message


class Mode(BaseModel):
    mode: Literal["auto", "suspend", "irrigate"] = Field(
        description="auto: the central node decides; suspend: no irrigation; irrigate: water up to the stop level")
    until: Optional[str] = Field(None, description="When the mode ends, YYYY-MM-DDTHH:MM (Rome); shown, not enforced")


EXAMPLES = {
    "suspend": {"summary": "Suspend until tomorrow 8:00", "value": {"mode": "suspend", "until": "2026-12-04T08:00"}},
    "auto": {"summary": "Back to auto", "value": {"mode": "auto", "until": None}},
}

app = FastAPI(title="Field adapter",
              description="REST access to the IoT field. Every route except /health needs a service token "
                          "(`python -m common.tokens <name>`).")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/modes", dependencies=[Depends(require_service)])
def get_modes() -> dict[str, Mode]:
    """Current mode of every zone (auto if never set)."""
    return modes


@app.put("/zones/{zone}/mode", dependencies=[Depends(require_service)])
def set_mode(zone: Zone, body: Mode = Body(openapi_examples=EXAMPLES)):
    """Set the irrigation mode of a zone: published retained on field/<zone>/irrigation/mode,
    where the central node reads it. Returns once the broker has it."""
    modes[zone] = body.model_dump()
    client.publish(TOPIC.format(zone=zone), json.dumps(modes[zone]), qos=1, retain=True).wait_for_publish()
    return {"zone": zone, **modes[zone]}


if __name__ == "__main__":
    client.connect(MQTT_HOST, MQTT_PORT)
    client.subscribe(TOPIC.format(zone="+"), qos=1)
    client.loop_start()
    uvicorn.run(app, host="0.0.0.0", port=PORT)
