import time
from datetime import datetime, timedelta

from common import localtime
from core import history, lock

# Wording of the VPD bands reported by central.
VPD_TEXT = {"low": "too humid", "ok": "ok", "optimal": "optimal", "stress": "too dry"}

# Modes of the irrigation schedule: label and colour (badges use the hue, the schedule bars the shade).
MODES = {"auto": ("Auto", "gray.3"), "suspend": ("Suspend", "red.5"), "irrigate": ("Irrigate", "blue.5")}


# A zone's view has every value once central has its first readings; until then it is empty.
def air_text(info):
    air = info.get("air")
    return f"{air['temperature']:.1f}°C, {air['humidity']:.0f}% RH" if air else "–"


def vpd_text(info):
    vpd = info.get("vpd")
    return f"{vpd['kpa']:.2f} kPa ({VPD_TEXT[vpd['band']]})" if vpd else "–"


def spread_text(info):
    sensors = (info.get("sensors") or {}).values()
    readings = [s["value"] for s in sensors]
    text = f"± {(max(readings) - min(readings)) / 2:.1f}%" if len(readings) > 1 else "–"
    suspects = sum(1 for s in sensors if s["suspect"])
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


# charts
def chart_series(names):
    """The median, and a line per sensor (`names`: sensor id -> s1, s2...)."""
    sensors = [{"name": name, "color": "gray.5", "type": "line"} for name in names.values()]
    return [{"name": "median", "color": "blue.6", "type": "area"}] + sensors


def chart_props(zone):
    """(data, series, reference lines, reference areas) of a zone's live chart."""
    with lock:
        points = list(history.get(zone, []))

    names = {sid: f"s{i}" for i, sid in enumerate(sorted(points[-1]["s"]) if points else [], 1)}
    data, times = [], []
    for point in points:
        label = datetime.fromtimestamp(point["t"], localtime.TIMEZONE).strftime("%H:%M:%S")
        row = {"t": label, "median": point["median"]}
        row.update({name: point["s"].get(sid) for sid, name in names.items()})
        data.append(row)
        times.append(label)

    threshold = points[-1]["thr"] if points else None
    lines = [{"y": threshold, "color": "orange.6"}] if threshold is not None else []
    return data, chart_series(names), lines, bands(times, [point["on"] for point in points], "blue.1")[-6:]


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
WEATHER_STALE_S = 20 * 60   # the weather adapter reads OpenWeather every 10 min
SAMPLE_STALE_S = 30         # field_insight records a sample every 10 s


def _ago(text):
    """Seconds since a Rome time 'YYYY-MM-DDTHH:MM:SS'."""
    return (datetime.now(localtime.TIMEZONE).replace(tzinfo=None) - datetime.fromisoformat(text)).total_seconds()


def _since(seconds):
    return f"{seconds:.0f} s ago" if seconds < 90 else f"{seconds / 60:.0f} min ago"


def health_checks(zone_ids, info, field_up, services):
    """(label, ok, detail) rows of the status popover; ok None: neutral (grey, or not asked yet)."""
    missing = [zone for zone in zone_ids if not info(zone).get("soil")]
    rows = [
        ("Field insight", field_up, "connected" if field_up else "unreachable"),
        ("Zones reporting", not missing,
         f"{len(zone_ids) - len(missing)} of {len(zone_ids)}" + (f" [{', '.join(missing)}]" if missing else "")),
    ]
    if not services:
        return rows + [(label, None, "checking…") for label in
                       ("Irrigation control", "Weather (OpenWeather)", "History recording", "AI assistant")]
    weather, sample = services["weather_at"], services["sample_at"]
    weather_s, sample_s = (None if t is None else _ago(t) for t in (weather, sample))
    return rows + [
        ("Irrigation control", services["irrigation_control"],
         "connected" if services["irrigation_control"] else "unreachable"),
        ("Weather (OpenWeather)", weather_s is not None and weather_s <= WEATHER_STALE_S,
         "unavailable" if weather_s is None else f"updated {_since(weather_s)}"),
        ("History recording", sample_s is not None and sample_s <= SAMPLE_STALE_S,
         "unreachable" if not services["history"] else "no sample in 5 min" if sample_s is None
         else f"last sample {_since(sample_s)}"),
        ("AI assistant", None, services["model"] or "not connected"),
    ]
