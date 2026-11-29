"""Air-humidity sensor for one zone, served over HTTP.

Env: ZONE (required), PORT (default 5002), MQTT_HOST, MQTT_PORT

GET /zones/<zone>/humidity -> {"zone", "value", "unit", "timestamp"}
GET /health                -> {"status": "ok"}

Each tick humidity drops by DRY_STEP and rises by WET_STEP per active source
(sprinkler, rain), clamped to MIN_HUMIDITY..MAX_HUMIDITY. Source state is read
from MQTT topics field/<zone>/{sprinkler,rain}/state.
"""
import json
import os
import signal
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt

PORT = int(os.environ.get("PORT", 5002))
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ZONE = os.environ["ZONE"]
SOURCES = ["sprinkler", "rain"]

TICK_S = 5
INITIAL_HUMIDITY = 65.0
DRY_STEP = 1.0
WET_STEP = 2.0
MIN_HUMIDITY = 50.0
MAX_HUMIDITY = 80.0

# Shared by the MQTT thread, the tick thread and the HTTP threads: guard with `lock`.
humidity = INITIAL_HUMIDITY
wet = {s: False for s in SOURCES}  # source -> currently active
lock = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def on_connect(client, userdata, flags, reason_code, properties):
    # Subscribing here (not at startup) re-subscribes after every reconnect.
    client.subscribe([(f"field/{ZONE}/{s}/state", 1) for s in SOURCES])


def on_message(client, userdata, msg):
    try:
        # Topic: field/<zone>/<source>/state
        source = msg.topic.split("/")[2]
        state = json.loads(msg.payload).get("state")
    except (ValueError, AttributeError, IndexError):
        return
    with lock:
        if source in wet:
            wet[source] = (state == "on")


def tick_loop():
    global humidity
    while True:
        time.sleep(TICK_S)
        with lock:
            # Constant drying, plus WET_STEP for each active source.
            delta = -DRY_STEP + WET_STEP * sum(wet.values())
            humidity = min(MAX_HUMIDITY, max(MIN_HUMIDITY, humidity + delta))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if parts == ["health"]:
            self.reply(200, {"status": "ok"})
        elif parts == ["zones", ZONE, "humidity"]:
            with lock:
                value = humidity
            self.reply(200, {"zone": ZONE, "value": round(value, 2), "unit": "%", "timestamp": now_iso()})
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
    threading.Thread(target=tick_loop, daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    # shutdown() blocks until serve_forever() returns, so it must not run in the
    # signal handler (same thread as serve_forever): use a helper thread.
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    print(f"humidity started: {ZONE}, port {PORT}", flush=True)
    server.serve_forever()
    client.loop_stop()
    client.disconnect()


if __name__ == "__main__":
    main()