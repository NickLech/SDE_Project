"""Central node: fuses the readings of each zone, decides the irrigation, commands the
sprinklers and serves the result to the dashboard. The field is assumed ideal (every
device online, every message delivered), so there is no fault handling.

Env: MQTT_HOST, MQTT_PORT, ZONES, TEMPERATURE_URL, HUMIDITY_URL, PORT

Inputs, MQTT (all under field/<zone>/):
- soil/<sensor_id>   {"value": %}
- sprinkler/state    {"state": "on"|"off"}
- sprinkler/cmd      {"action": "on"|"off", "duration_s": N}: central adds "source": "central"
                     to its own commands, any other command is manual
- rain/state         {"state": "on"|"off"} (from the weather adapter, or the dashboard's override)
- irrigation/mode    {"mode": "auto"|"suspend"|"irrigate", "until": "YYYY-MM-DDTHH:MM"|null}
                     (from the field adapter)
and, from the weather adapter, the OpenWeather reading of the field's place, served as it is:
- field/weather/field
Inputs, HTTP (every TICK_S; "{zone}" in the base URL is replaced by the zone name):
- GET <TEMPERATURE_URL>/zones/<zone>/temperature   {"value": degC}
- GET <HUMIDITY_URL>/zones/<zone>/humidity         {"value": %RH}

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

HTTP API (PORT):
- GET /health         {"status": "ok"}
- GET /zones          {"field_weather", "zones": {<zone>: <view>}}
- GET /zones/<zone>   <view> with "zone" added
  <view> = {"soil": {"median"}, "sensors": {<sensor_id>: {"state", "value", "suspect"}},
            "air": {"temperature", "humidity"}, "vpd": {"kpa", "band"}, "sprinkler": {"state"},
            "rain", "schedule": {"mode", "until"}, "decision": {"action", "reason", "soil_threshold"}}
"""
import json
import math
import os
import signal
import statistics
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt

MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", 1883))
ZONES = os.environ.get("ZONES", "zone1,zone2,zone3").split(",")
TEMPERATURE_URL = os.environ.get("TEMPERATURE_URL", "http://{zone}:5001")
HUMIDITY_URL = os.environ.get("HUMIDITY_URL", "http://{zone}:5002")
PORT = int(os.environ.get("PORT", 5000))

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
weather = {"field_weather": None}                  # latest field/weather/field reading

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="central")


def on_message(client, userdata, msg):
    data, now = json.loads(msg.payload), time.monotonic()
    match msg.topic.split("/"):
        case ["field", "weather", "field"]:
            weather["field_weather"] = data
        case ["field", zone, "soil", sensor_id]:
            field[zone]["soil"][sensor_id] = data["value"]
        case ["field", zone, ("sprinkler" | "rain") as kind, "state"]:
            field[zone][kind] = data["state"]
        case ["field", zone, "sprinkler", "cmd"] if data.get("source") != "central":    # a manual command
            end = now + data.get("duration_s", SPRINKLER_DEFAULT_S) if data["action"] == "on" else now
            field[zone]["manual_until"], field[zone]["next_start"] = end, end + COOLDOWN_S
        case ["field", zone, "irrigation", "mode"]:
            field[zone]["schedule"] = data


def read(zone, name, base_url):
    with urllib.request.urlopen(f"{base_url.format(zone=zone)}/zones/{zone}/{name}", timeout=2) as response:
        return json.load(response)["value"]


def vpd_kpa(t, rh):
    """Vapour pressure deficit (kPa), Tetens formula for the saturation pressure."""
    return 0.6108 * math.exp(17.27 * t / (t + 237.3)) * (1 - rh / 100)


def vpd_band(kpa):
    """"low" (too humid) < VPD_LOW <= "ok" < VPD_OK <= "optimal" <= VPD_HIGH < "ok" <= VPD_STRESS < "stress"."""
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
        t, rh = read(zone, "temperature", TEMPERATURE_URL), read(zone, "humidity", HUMIDITY_URL)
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


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        match self.path.strip("/").split("/"):
            case ["health"]:
                self.reply(200, {"status": "ok"})
            case ["zones"]:
                self.reply(200, {**weather, "zones": views})
            case ["zones", zone] if zone in views:
                self.reply(200, {"zone": zone, **views[zone]})
            case _:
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
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())   # docker stop (python as PID 1 ignores SIGTERM)
    client.on_message = on_message
    client.connect(MQTT_HOST, MQTT_PORT)
    client.subscribe([(f"field/+/{topic}", 1) for topic in
                      ("soil/+", "sprinkler/state", "sprinkler/cmd", "rain/state", "irrigation/mode")]
                     + [("field/weather/field", 1)])
    client.loop_start()
    threading.Thread(target=control_loop, daemon=True).start()
    print(f"central started: zones {ZONES}, port {PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
