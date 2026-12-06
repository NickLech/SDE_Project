"""Schedule resolution (pure functions, no I/O).

Windows come from the schedule service; times are naive Europe/Rome datetimes.

  occurrences()  one-off windows as they are, weekly windows expanded day by day
  timeline()     the effective mode over a period, as consecutive segments
  mode_at()      the mode at one instant, until when it lasts and what comes next

Precedence when windows overlap: suspend > irrigate > auto. "auto" is the mode
wherever no window applies (the central node decides). A manual command beats
all of them, but that is handled by the central node, not here.
"""
from datetime import datetime, time, timedelta

RANK = {"auto": 0, "irrigate": 1, "suspend": 2}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")    # index = datetime.weekday()


def _spans(window, start, end):
    """(begin, finish) of every occurrence of one window that may touch [start, end)."""
    if window["repeat"] == "once":
        yield datetime.fromisoformat(window["start"]), datetime.fromisoformat(window["end"])
        return
    t0, t1 = time.fromisoformat(window["start"]), time.fromisoformat(window["end"])
    weekdays = {DAYS.index(d) for d in window["days"]}
    day = start.date() - timedelta(days=1)      # yesterday's overnight window may still be running
    while day <= end.date():
        if day.weekday() in weekdays:
            begin, finish = datetime.combine(day, t0), datetime.combine(day, t1)
            if finish <= begin:                 # e.g. 22:00 -> 02:00 ends the next day
                finish += timedelta(days=1)
            yield begin, finish
        day += timedelta(days=1)


def occurrences(windows, start, end):
    """Occurrences overlapping [start, end), sorted by start. Each is the window's fields
    plus window_id and the concrete start/end of that occurrence (datetimes)."""
    found = []
    for w in windows:
        for begin, finish in _spans(w, start, end):
            if begin < end and finish > start:
                fields = {k: v for k, v in w.items() if k != "id"}
                found.append({**fields, "window_id": w["id"], "start": begin, "end": finish})
    return sorted(found, key=lambda o: (o["start"], o["window_id"]))


def timeline(occs, start, end):
    """Effective mode over [start, end) for ONE zone: consecutive segments
    {start, end, mode, window_ids}, with "auto" segments where no window applies.
    window_ids are the windows giving the winning mode (several if they overlap)."""
    cuts = {start, end}
    cuts.update(t for o in occs for t in (o["start"], o["end"]) if start < t < end)
    cuts = sorted(cuts)
    segments = []
    for a, b in zip(cuts, cuts[1:]):
        # Every occurrence boundary is a cut, so an occurrence covers all of [a, b) or none of it.
        active = [o for o in occs if o["start"] < b and o["end"] > a]
        mode = max((o["mode"] for o in active), key=RANK.get, default="auto")
        ids = {o["window_id"] for o in active if o["mode"] == mode}
        if segments and segments[-1]["mode"] == mode:
            segments[-1]["end"] = b
            segments[-1]["window_ids"] = sorted(set(segments[-1]["window_ids"]) | ids)
        else:
            segments.append({"start": a, "end": b, "mode": mode, "window_ids": sorted(ids)})
    return segments


def horizon(windows, at):
    """How far to look ahead from `at` to find the next change of mode: a week and a day
    covers every weekly window; one-off windows may end later, so look past the last one."""
    ends = [datetime.fromisoformat(w["end"]) for w in windows if w["repeat"] == "once"]
    return max([at + timedelta(days=8)] + [e + timedelta(days=1) for e in ends])


def mode_at(occs, at, until):
    """Mode of ONE zone at `at`: {mode, until, next_mode, window_ids}. `until` is when the
    mode changes and `next_mode` what follows; both None if it does not change before the
    look-ahead limit (`until` argument, see horizon())."""
    segments = timeline(occs, at, until)
    current = segments[0]
    following = segments[1] if len(segments) > 1 else None
    return {
        "mode": current["mode"],
        "until": following and following["start"],
        "next_mode": following and following["mode"],
        "window_ids": current["window_ids"],
    }
