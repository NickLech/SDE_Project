import time
from datetime import datetime, timedelta

from common import localtime
from core import SENSOR_IDS, history, lock

# Wording of the VPD bands reported by central.
VPD_TEXT = {"low": "too humid", "ok": "ok", "optimal": "optimal", "stress": "too dry"}

# Modes of the irrigation schedule: label and colour (badges use the hue, the schedule bars the shade).
MODES = {"auto": ("Auto", "gray.3"), "suspend": ("Suspend", "red.5"), "irrigate": ("Irrigate", "blue.5")}


def air_text(info):
    air = info.get("air") or {}
    temperature, humidity = air.get("temperature"), air.get("humidity")
    if temperature is None and humidity is None:
        return "missing"
    if temperature is None:
        return f"{humidity:.0f}% RH, temp missing"
    if humidity is None:
        return f"{temperature:.1f}°C, humidity missing"
    return f"{temperature:.1f}°C, {humidity:.0f}% RH"


def vpd_text(info):
    vpd = info.get("vpd")
    if not vpd or vpd.get("kpa") is None:
        return "– (no air reading)"
    band = vpd.get("band", "unknown")
    return f"{vpd['kpa']:.2f} kPa ({VPD_TEXT.get(band, band)})"


def spread_text(info):
    sensors = (info.get("sensors") or {}).values()
    readings = [s["value"] for s in sensors
                if s.get("state") == "online" and s.get("value") is not None]
    text = f"± {(max(readings) - min(readings)) / 2:.1f}%" if len(readings) > 1 else "–"
    suspects = sum(1 for s in sensors if s.get("suspect"))
    return text + (f" ({suspects} suspect/s)" if suspects else " (no suspects)")


def decision_info(info):
    decision = info.get("decision") or {}
    action, threshold = decision.get("action"), decision.get("soil_threshold")
    mode = schedule_info(info)[0]
    # The schedule mode has its own badge (schedule_info), so central's prefix is dropped.
    reason = (decision.get("reason") or "").removeprefix(f"{mode} by schedule: ")
    running = (info.get("sprinkler") or {}).get("state") == "on"

    # A stop that was just commanded (rain, stop level, end of a window) outranks the still-open valve.
    if action == "off":
        return "Stopped", reason, "gray", False
    if running or action == "on":
        if mode == "irrigate":                      # on for the whole window, whatever the soil
            return "Irrigating", "by schedule", "blue", True
        detail = f"soil below {threshold:.0f}%" if threshold is not None else reason
        return "Irrigating", detail, "blue", True
    if mode in ("suspend", "irrigate"):
        return "Hold", reason, "gray", False        # e.g. "no irrigation", whatever the threshold
    if threshold is not None:
        return "Hold", f"irrigate below {threshold:.0f}%", "gray", False
    return "Idle", reason or "no decision yet", "gray", False


def schedule_info(info):
    """(mode, text) of the zone's irrigation schedule: auto, suspend or irrigate, and until when."""
    schedule = info.get("schedule") or {}
    mode, until = schedule.get("mode", "auto"), schedule.get("until")
    when = f" until {datetime.fromisoformat(until):%a %-d %b %H:%M}" if until else ""
    return mode, f"Schedule: {MODES[mode][0].lower()}{when}"


def sprinkler_state(info):
    """Return (color, variant, pulse) of the SPRINKLER badge from the live valve state."""
    if (info.get("sprinkler") or {}).get("state") == "on":
        return "blue", "dot", True
    return "gray", "dot", False


# charts
def chart_series(zone):
    sensors = [{"name": f"s{i}", "color": "gray.5", "type": "line"}
               for i in range(1, len(SENSOR_IDS[zone]) + 1)]
    return [{"name": "median", "color": "blue.6", "type": "area"}] + sensors


def chart_props(zone):
    with lock:
        points = list(history.get(zone, []))

    names = {sid: f"s{i}" for i, sid in enumerate(SENSOR_IDS[zone], 1)}
    data, times = [], []
    for point in points:
        label = datetime.fromtimestamp(point["t"], localtime.TIMEZONE).strftime("%H:%M:%S")
        row = {"t": label, "median": point["median"]}
        row.update({name: point["s"].get(sid) for sid, name in names.items()})
        data.append(row)
        times.append(label)

    threshold = points[-1]["thr"] if points else None
    lines = [{"y": threshold, "color": "orange.6"}] if threshold is not None else []
    return data, lines, bands(times, [point["on"] for point in points], "blue.1")[-6:]


def bands(times, flags, color):
    """Shaded areas (referenceAreas) over each run of true flags, from its first label to the
    next one after it (to the last label for a run still going)."""
    areas, start = [], None
    for label, flag in zip(times, flags):
        if flag and start is None:
            start = label
        elif not flag and start is not None:
            areas.append({"x1": start, "x2": label, "color": color})
            start = None
    if start is not None:
        areas.append({"x1": start, "x2": times[-1], "color": color})
    return areas


def sample_times(history):
    """Every time a sample can have in the asked period, up to now: the recorder takes one every
    sample_s seconds, on the multiples of sample_s (10:00:00, 10:00:10...)."""
    step, tz = history["sample_s"], localtime.TIMEZONE
    first = -(-int(datetime.fromisoformat(history["from"]).replace(tzinfo=tz).timestamp()) // step) * step
    last = min(datetime.fromisoformat(history["to"]).replace(tzinfo=tz).timestamp(), time.time())
    return [datetime.fromtimestamp(t, tz).replace(tzinfo=None) for t in range(first, int(last), step)]


def history_charts(history):
    """Data of the history modal's charts from field_insight's /history: (soil rows, irrigation
    areas, air rows, rain areas). One row per sample time of the asked period, so the axis starts
    at its start: a time with no sample (before the history begins, or with the system off) is a
    gap. The labels carry only as much of the date as the period needs to keep them unique."""
    recorded = {sample["at"]: sample for sample in history["samples"]}
    times = sample_times(history)
    samples = [recorded.get(f"{at:%Y-%m-%dT%H:%M:%S}", {}) for at in times]
    span = times[-1] - times[0] if times else timedelta(0)
    fmt = "%H:%M:%S" if span < timedelta(days=1) else "%a %H:%M:%S" if span < timedelta(days=7) else "%-d %b %H:%M:%S"
    labels = [at.strftime(fmt) for at in times]
    soil = [{"t": t, "soil": s.get("soil"), "threshold": s.get("threshold")} for t, s in zip(labels, samples)]
    air = [{"t": t, "temperature": s.get("temperature"), "humidity": s.get("humidity")}
           for t, s in zip(labels, samples)]
    irrigation = bands(labels, [s.get("sprinkler", False) for s in samples], "blue.1")
    rain = bands(labels, [s.get("rain", False) for s in samples], "cyan.1")
    return soil, irrigation, air, rain


# health status
def health_checks(zone_ids, info, central_up, mqtt_up):
    return [
        ("Central (HTTP pull)", central_up, "connected" if central_up else "unreachable"),
        ("Broker (MQTT subscribe)", mqtt_up, "connected" if mqtt_up else "disconnected"),
        _soil_check(zone_ids, info),
        _zone_check("Temperature (HTTP pull)", zone_ids, info, _has_air("temperature")),
        _zone_check("Humidity (HTTP pull)", zone_ids, info, _has_air("humidity")),
        _zone_check("Sprinklers (MQTT push)", zone_ids, info, _sprinkler_reports),
        _zone_check("Rain (MQTT push)", zone_ids, info, _rain_reports),
    ]


def _has_air(key):
    return lambda info: (info.get("air") or {}).get(key) is not None


def _sprinkler_reports(info):
    return (info.get("sprinkler") or {}).get("state") in ("on", "off")


def _rain_reports(info):
    return info.get("rain") in ("on", "off")


def _soil_online(info):
    return sum(1 for s in (info.get("sensors") or {}).values() if s.get("state") == "online")


def _soil_check(zone_ids, info):
    online = {zone: _soil_online(info(zone)) for zone in zone_ids}
    total = sum(len(SENSOR_IDS[zone]) for zone in zone_ids)
    degraded = [f"{zone} {online[zone]}/{len(SENSOR_IDS[zone])}" for zone in zone_ids
                if online[zone] < len(SENSOR_IDS[zone])]
    detail = f"{sum(online.values())} of {total} online"
    if degraded:
        detail += f" [{', '.join(degraded)}]"
    return "Soil sensors (MQTT push)", not degraded, detail


def _zone_check(label, zone_ids, info, is_ok):
    down = [zone for zone in zone_ids if not is_ok(info(zone))]
    detail = f"{len(zone_ids) - len(down)} of {len(zone_ids)} online"
    if down:
        detail += f" [{', '.join(down)}]"
    return label, not down, detail