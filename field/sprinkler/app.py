"""Sprinkler valve of one zone, commanded over MQTT (QoS 1).

- field/<zone>/sprinkler/cmd    in:  {"action": "on", "duration_s": 30} | {"action": "off"}
- field/<zone>/sprinkler/state  out: {"state": "on" | "off"}, retained

"on" opens the valve for duration_s seconds (default 30), then it closes by itself; a new "on"
restarts the countdown. The valve starts closed.
"""
import json
import os
import signal
import sys
import threading

import paho.mqtt.client as mqtt

ZONE = os.environ["ZONE"]
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
CMD_TOPIC = f"field/{ZONE}/sprinkler/cmd"
STATE_TOPIC = f"field/{ZONE}/sprinkler/state"

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sprinkler-{ZONE}")
state = None   # "on" or "off" once published
timer = None   # closes the open valve when its duration ends


def set_state(new):
    global state
    client.publish(STATE_TOPIC, json.dumps({"state": new}), qos=1, retain=True)
    if new != state:  # an irrigate window renews "on" every 30 s: log changes only
        print(f"{ZONE}: {new}", flush=True)
    state = new


def turn_on(duration_s):
    global timer
    if timer:
        timer.cancel()
    timer = threading.Timer(duration_s, turn_off)
    timer.daemon = True  # does not delay the exit
    timer.start()
    set_state("on")


def turn_off():
    if timer:
        timer.cancel()
    set_state("off")


def on_connect(client, userdata, flags, reason_code, properties):
    client.subscribe(CMD_TOPIC, qos=1)  # here, so it is renewed after every reconnect
    set_state("off")


def on_message(client, userdata, msg):
    cmd = json.loads(msg.payload)
    if cmd["action"] == "on":
        turn_on(cmd.get("duration_s", 30))
    else:
        turn_off()


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # supervisord stops it: exit cleanly
    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(MQTT_HOST)  # the valve starts even if the broker is not up yet
    print(f"sprinkler started: {ZONE}", flush=True)
    client.loop_forever()


if __name__ == "__main__":
    main()
