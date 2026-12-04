"""Control loop: every TICK_S snapshot the state, fuse it, decide, send commands,
and publish the resulting view for the HTTP API."""
import logging
import math
import time

from components import comms, state
from components.config import TICK_S
from components.decision import decide
from components.fusion import build_view
from components.state import lock, now_iso

log = logging.getLogger("central.control")

# Both are touched only by the control thread, so they need no lock.
last_cmd = {}      # zone -> monotonic time of our last command (drives the cooldown)
last_command = {}  # zone -> {"action", "duration_s", "at"}, shown in the view


def control_step():
    now = time.monotonic()
    # Copy under the lock, compute outside it: MQTT/HTTP threads are never blocked by fusion.
    with lock:
        soil_c, status_c = dict(state.soil), dict(state.status)
        temp_c = {z: list(d) for z, d in state.temp.items()}   # deques -> lists
        humid_c = {z: list(d) for z, d in state.humid.items()}
        sprinkler_c = {z: dict(v) for z, v in state.sprinkler.items()}
        sprinkler_status_c = dict(state.sprinkler_status)
        rain_c, manual_c = dict(state.rain), dict(state.manual_until)
        weather_c, field_weather_c = state.weather, state.field_weather
    zones = build_view(now, soil_c, status_c, temp_c, humid_c, sprinkler_c, sprinkler_status_c, rain_c, manual_c)
    mqtt_up = state.connected.is_set()

    # The cooldown also counts from the end of a manual command.
    for zone, until in manual_c.items():
        last_cmd[zone] = max(last_cmd.get(zone, -math.inf), until)

    for zone, view in zones.items():
        action, reason, thr, duration = decide(zone, view, now, mqtt_up, last_cmd)
        if action:
            comms.send_command(zone, action, duration)
            last_cmd[zone] = now
            last_command[zone] = {"action": action, "duration_s": None if duration is None else round(duration),
                                  "at": now_iso()}
        view["decision"] = {"action": action, "reason": reason, "soil_threshold": round(thr, 1)}
        view["last_command"] = last_command.get(zone)

    # A link is "up" if at least one zone has a usable value.
    links = {"mqtt": mqtt_up,
             "temperature": any(v["air"]["temperature"] is not None for v in zones.values()),
             "humidity": any(v["air"]["humidity"] is not None for v in zones.values())}
    with lock:
        state.latest = {"timestamp": now_iso(), "links": links, "weather": weather_c,
                        "field_weather": field_weather_c, "zones": zones}


def control_loop():
    while True:
        try:
            control_step()
        except Exception:
            log.exception("control step failed")  # a failed step must not kill the loop
        time.sleep(TICK_S)