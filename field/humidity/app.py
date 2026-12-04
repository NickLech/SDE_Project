"""Air-humidity sensor for one zone, served over HTTP.

Env: ZONE (required), PORT (default 5002), MQTT_HOST, MQTT_PORT

GET /zones/<zone>/humidity -> {"zone", "value", "unit", "timestamp"}; 503 until a reading is known
GET /health                -> {"status": "ok"}

The value is the real relative humidity at the fixed field place (WEATHER_LAT/WEATHER_LON
in .env), read from OpenWeather by the weather adapter and received on field/weather/field.
Each zone applies its own constant offset of -5%..+5% (drawn once from the zone name, so
it is stable across restarts) to simulate sensors placed in different areas; the result
is clamped to 0..100.
"""
import json
import os
import random
import signal
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt

PORT = int(os.environ.get("PORT", 5002))
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ZONE = os.environ["ZONE"]
FIELD_TOPIC = "field/weather/field"
MAX_VARIATION = 0.05  # +/-5% around the OpenWeather value

# Constant per-zone factor: a distant sensor reads a slightly different value.
FACTOR = 1 + random.Random(f"{ZONE}-humidity").uniform(-MAX_VARIATION, MAX_VARIATION)

base = None  # last OpenWeather humidity (%); None until the first reading
lock = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe(FIELD_TOPIC, 1)  # here, so it is renewed after every reconnect


def on_message(client, userdata, msg):
    global base
    try:
        value = json.loads(msg.payload).get("humidity")
    except (ValueError, AttributeError):
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        with lock:
            base = float(value)


def humidity():
    with lock:
        return None if base is None else round(min(100.0, max(0.0, base * FACTOR)), 2)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if parts == ["health"]:
            self.reply(200, {"status": "ok"})
        elif parts == ["zones", ZONE, "humidity"]:
            value = humidity()
            if value is None:
                self.reply(503, {"error": "no weather reading yet"})
            else:
                self.reply(200, {"zone": ZONE, "value": value, "unit": "%", "timestamp": now_iso()})
        else:
            self.reply(404, {"error": "not found"})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass  # silence per-request logging


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"humidity-{ZONE}")
    client.on_connect = on_connect
    client.on_message = on_message
    # Async connect: the service starts even if the broker is not up yet.
    client.connect_async(MQTT_HOST, MQTT_PORT)
    client.loop_start()

    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    # shutdown() blocks until serve_forever() returns, so it must not run in the
    # signal handler (same thread as serve_forever): use a helper thread.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    print(f"humidity started: {ZONE}, port {PORT}, factor {FACTOR:.3f}", flush=True)
    server.serve_forever()
    client.loop_stop()
    client.disconnect()


if __name__ == "__main__":
    main()