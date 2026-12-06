"""Soil-moisture sensor of one zone, publishing over MQTT.

Env: ZONE (e.g. zone1), SENSOR_INDEX (1..3) -> sensor id soil-<zone>-<index>

- field/<zone>/soil/<sensor_id>           out: {"value": 52.3, "unit": "%"} every TICK_S (QoS 0)
- field/<zone>/{sprinkler,rain}/state     in:  {"state": "on" | "off"}

Each tick the moisture drops by a random DRY_MIN..DRY_MAX and rises by WET_STEP for each
active source (sprinkler, rain), within MIN_MOISTURE..MAX_MOISTURE.
"""
import json
import os
import random
import signal
import sys
import time

import paho.mqtt.client as mqtt

ZONE = os.environ["ZONE"]
SENSOR_ID = f"soil-{ZONE}-{os.environ['SENSOR_INDEX']}"
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
VALUE_TOPIC = f"field/{ZONE}/soil/{SENSOR_ID}"

TICK_S = 5
# Per tick. With the central node's defaults a zone in auto is watered about every 4 minutes
# (3.5-5 min depending on the weather): it dries from the stop level (70%) to the threshold
# in a few minutes and an irrigation brings it back up in 10-20 s.
DRY_MIN, DRY_MAX = 0.35, 0.75
WET_STEP = 8.0
MIN_MOISTURE, MAX_MOISTURE = 10.0, 85.0

wet = {"sprinkler": False, "rain": False}  # source -> currently "on"


def on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe([(f"field/{ZONE}/{source}/state", 1) for source in wet])  # renewed after every reconnect


def on_message(client, userdata, msg):
    wet[msg.topic.split("/")[2]] = json.loads(msg.payload)["state"] == "on"


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # supervisord stops it: exit cleanly
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=SENSOR_ID)
    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(MQTT_HOST)  # the sensor starts even if the broker is not up yet
    client.loop_start()
    print(f"{SENSOR_ID} started", flush=True)

    moisture = random.uniform(45.0, 55.0)  # random start: the sensors of a zone do not move in lockstep
    while True:
        time.sleep(TICK_S)
        moisture += WET_STEP * sum(wet.values()) - random.uniform(DRY_MIN, DRY_MAX)
        moisture = min(MAX_MOISTURE, max(MIN_MOISTURE, moisture))
        client.publish(VALUE_TOPIC, json.dumps({"value": round(moisture, 2), "unit": "%"}))


if __name__ == "__main__":
    main()
