"""Soil-moisture sensor: one process, one MQTT connection, one Last Will.

Env: ZONE (e.g. zone1), SENSOR_INDEX (1..N) -> sensor_id = soil-<zone>-<index>
     MQTT_HOST, MQTT_PORT

Publishes:
- field/<zone>/soil/<sensor_id>         (QoS 0)            {"zone","sensor_id","value","unit","timestamp"}
- field/<zone>/soil/<sensor_id>/status  (QoS 1, retained)  "online" | "offline"

"offline" is the Last Will (crash, kill, network loss); on SIGTERM it is
published manually, since a clean disconnect does not fire the Will.

Subscribes to field/<zone>/{sprinkler,rain}/state. Each tick moisture drops by a
random DRY_MIN..DRY_MAX and rises by WET_STEP per active source, clamped to
MIN_MOISTURE..MAX_MOISTURE.
"""
import json
import os
import random
import signal
import threading
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ZONE = os.environ["ZONE"]
INDEX = int(os.environ["SENSOR_INDEX"])
SENSOR_ID = f"soil-{ZONE}-{INDEX}"
SOURCES = ["sprinkler", "rain"]

TICK_S = 5
KEEPALIVE_S = 10  # short keepalive: the broker fires the Will within seconds of a crash
INITIAL_MIN, INITIAL_MAX = 45.0, 55.0
# Per tick. With the central node's defaults a zone in auto is watered about every 4 minutes
# (3.5-5 min depending on the weather): it dries from the stop level (70%) to the threshold
# in a few minutes and an irrigation brings it back up in 10-20 s.
DRY_MIN, DRY_MAX = 0.35, 0.75
WET_STEP = 8.0      # sprinkler or rain
MIN_MOISTURE, MAX_MOISTURE = 10.0, 85.0

STATUS_TOPIC = f"field/{ZONE}/soil/{SENSOR_ID}/status"
VALUE_TOPIC = f"field/{ZONE}/soil/{SENSOR_ID}"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SoilSensor:
    def __init__(self):
        # Random start so sensors of the same zone do not move in lockstep.
        self.moisture = random.uniform(INITIAL_MIN, INITIAL_MAX)
        self.wet = {s: False for s in SOURCES}  # source -> currently active
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=SENSOR_ID)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.will_set(STATUS_TOPIC, "offline", qos=1, retain=True)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        # Runs on every (re)connect: re-subscribe and mark the sensor online again.
        client.subscribe([(f"field/{ZONE}/{s}/state", 1) for s in SOURCES])
        client.publish(STATUS_TOPIC, "online", qos=1, retain=True)

    def on_message(self, client, userdata, msg):
        try:
            # Topic: field/<zone>/<source>/state
            source = msg.topic.split("/")[2]
            state = json.loads(msg.payload).get("state")
        except (ValueError, AttributeError, IndexError):
            return
        if source in self.wet:
            self.wet[source] = (state == "on")

    def step(self):
        # Random drying, plus WET_STEP for each active source.
        delta = -random.uniform(DRY_MIN, DRY_MAX) + WET_STEP * sum(self.wet.values())
        self.moisture = min(MAX_MOISTURE, max(MIN_MOISTURE, self.moisture + delta))

    def publish_reading(self):
        payload = {"zone": ZONE, "sensor_id": SENSOR_ID, "value": round(self.moisture, 2),
                   "unit": "%", "timestamp": now_iso()}
        self.client.publish(VALUE_TOPIC, json.dumps(payload), qos=0)

    def run(self, stop):
        # Async connect: the sensor starts even if the broker is not up yet.
        self.client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=KEEPALIVE_S)
        self.client.loop_start()
        print(f"{SENSOR_ID} started", flush=True)
        while not stop.wait(TICK_S):
            self.step()
            self.publish_reading()
        # Graceful stop: the Will will not fire, so publish "offline" ourselves.
        try:
            self.client.publish(STATUS_TOPIC, "offline", qos=1, retain=True).wait_for_publish(2)
        except (RuntimeError, ValueError):
            pass  # not connected: nothing to publish
        self.client.loop_stop()
        self.client.disconnect()
        print(f"{SENSOR_ID} stopped", flush=True)


def main():
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    SoilSensor().run(stop)


if __name__ == "__main__":
    main()