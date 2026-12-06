"""Air-humidity sensor of one zone, served over HTTP.

GET /zones/<zone>/humidity -> {"value": 63.2, "unit": "%"}; 503 until the first weather reading

The value is the real relative humidity at the field place, read from OpenWeather by the weather
adapter and received on field/weather/field, times a constant factor of 0.95..1.05 drawn from
the zone name (so stable across restarts), at most 100: sensors in different spots read slightly
differently.
"""
import json
import os
import random
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt

ZONE = os.environ["ZONE"]
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = 5002
FACTOR = 1 + random.Random(f"{ZONE}-humidity").uniform(-0.05, 0.05)

base = None  # last OpenWeather humidity (%); None until the first reading


def on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe("field/weather/field", 1)  # here, so it is renewed after every reconnect


def on_message(client, userdata, msg):
    global base
    base = json.loads(msg.payload)["humidity"]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != f"/zones/{ZONE}/humidity":
            self.reply(404, {"error": "not found"})
        elif base is None:
            self.reply(503, {"error": "no weather reading yet"})
        else:
            self.reply(200, {"value": round(min(100, base * FACTOR), 2), "unit": "%"})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass  # no log line per request


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # supervisord stops it: exit cleanly
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"humidity-{ZONE}")
    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(MQTT_HOST)  # the sensor starts even if the broker is not up yet
    client.loop_start()
    print(f"humidity started: {ZONE}, factor {FACTOR:.3f}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
