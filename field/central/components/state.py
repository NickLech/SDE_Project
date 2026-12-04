"""Shared in-memory state of the central node.

Written by comms.py (MQTT/HTTP threads), read by control.py and api.py.
Take `lock` whenever these objects are touched from more than one thread.
"""
import threading
from datetime import datetime, timezone

from components.config import ZONES

lock = threading.Lock()

# ---- Soil sensors (MQTT push)
soil = {}                                     # (zone, sensor_id) -> (value, received_at)
status = {}                                   # (zone, sensor_id) -> "online" | "offline"

# ---- Air sensors (HTTP pull): zone -> deque of the last AIR_WINDOW samples
# (value, received_at); their median filters out spikes.
temp = {}                                     # degC
humid = {}                                    # %RH

# ---- Actuators and weather (MQTT push)
sprinkler = {z: {"state": None, "until": None} for z in ZONES}  # "until": expected end of the current "on"
sprinkler_status = {z: None for z in ZONES}   # "online" | "offline": liveness, independent of on/off
rain = {z: None for z in ZONES}               # "on" | "off"
weather = None                                # last OpenWeather reading shown on the dashboard (field/weather), or None
field_weather = None                          # last reading of the fixed field place (field/weather/field), or None

# ---- Command tracking (from sprinkler/cmd messages)
cmd_until = {}                                # zone -> expected end of the last "on" command
manual_until = {}                             # zone -> end of the last MANUAL command (central does not interfere)

# ---- Runtime
connected = threading.Event()                 # set while the MQTT link is up
latest = None                                 # last computed view, served over HTTP (set by control.py)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_number(x):
    # bool is a subclass of int: reject it explicitly.
    return isinstance(x, (int, float)) and not isinstance(x, bool)