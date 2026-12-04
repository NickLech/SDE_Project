"""Irrigation schedule modal, in three columns: the calendar, the selected day (one bar
per zone with its effective modes) and the windows touching that day; the form to add a
window is below. Data comes from mcp_tools.get_irrigation_schedule(); callbacks are in
gui_callbacks.py."""
from datetime import datetime, timedelta

import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from core import RADIUS, ZONES

MODES = {"auto": ("Auto", "gray.3"), "suspend": ("Suspend", "red.5"), "irrigate": ("Irrigate", "blue.5")}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ABOVE_MODAL = {"zIndex": 1100}     # dropdowns of pickers/selects: above the opened modal (z 950, dashboard.css)


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def zone_label(zone):
    return zone.replace("zone", "Zone #")


def schedule_button():
    return dmc.Paper(withBorder=True, radius=RADIUS, p="xs", children=dmc.Button(
        "Schedule", id="schedule-open", variant="light", color="gray", radius=RADIUS, size="compact-md",
        leftSection=_icon("calendar-time"),
    ))


def day_props(month, marks):
    """getDayProps of the calendar: assets/schedule-calendar.js marks the days in `marks`,
    computed for `month` ("YYYY-MM"); when the calendar shows another month it asks for it."""
    return {"function": "scheduleDayProps", "options": {"month": month, "marks": marks}}


def schedule_modal(today):
    return dmc.Modal(
        id="schedule-modal", opened=False, size=1280, radius=RADIUS, padding="lg",
        title=dmc.Group(gap="sm", children=[_icon("calendar-time", 22),
                                             dmc.Text("Irrigation schedule", fw=700, size="lg")]),
        children=dmc.Stack(gap="lg", children=[
            dcc.Store(id="schedule-refresh", data=0),       # bumped after every change
            dcc.Store(id="schedule-month"),                 # "YYYY-MM" shown by the calendar
            dmc.Grid(gap="xl", children=[
                dmc.GridCol(span={"base": 12, "md": "content"}, children=dmc.DatePicker(
                    id="schedule-day", value=today, firstDayOfWeek=1, allowDeselect=False, size="md",
                    getDayProps=day_props(None, {}),
                )),
                dmc.GridCol(span={"base": 12, "md": "auto"}, children=dmc.Stack(gap="md", children=[
                    dmc.Text(id="schedule-day-title", fw=700),
                    dmc.Stack(id="schedule-day-timeline", gap="md"),
                    _legend(),
                ])),
                dmc.GridCol(span={"base": 12, "lg": 4}, children=dmc.Stack(gap="md", children=[
                    dmc.Text("Windows on this day", fw=700),
                    dmc.ScrollAreaAutosize(mah=310, offsetScrollbars=True,
                                           children=dmc.Stack(id="schedule-day-windows", gap="xs")),
                ])),
            ]),
            dmc.Divider(label="New window", labelPosition="left"),
            _form(),
        ]),
    )


def _legend():
    return dmc.Group(gap=6, children=[dmc.Badge(label, color=color.split(".")[0], variant="dot", size="sm")
                                      for label, color in MODES.values()])


def _form():
    """Three rows on a 6/3/3 grid. The second row is either the dates of a single window or
    the days and times of a weekly one (schedule-once / schedule-weekly, shown by Repeat)."""
    col = lambda span, child: dmc.GridCol(span={"base": 12, "sm": span}, children=child)
    return dmc.Stack(gap="sm", children=[
        dmc.Grid(align="flex-end", children=[
            col(6, dmc.MultiSelect(id="schedule-zones", label="Zones", placeholder="Pick zones", radius=RADIUS,
                                   data=[{"value": z, "label": zone_label(z)} for z in ZONES],
                                   comboboxProps=ABOVE_MODAL)),
            col(3, dmc.InputWrapper(label="Mode", children=dmc.SegmentedControl(
                id="schedule-mode", value="suspend", fullWidth=True, radius=RADIUS,
                data=[{"value": "suspend", "label": "Suspend"}, {"value": "irrigate", "label": "Irrigate"}]))),
            col(3, dmc.InputWrapper(label="Repeat", children=dmc.SegmentedControl(
                id="schedule-repeat", value="once", fullWidth=True, radius=RADIUS,
                data=[{"value": "once", "label": "Once"}, {"value": "weekly", "label": "Weekly"}]))),
        ]),
        dmc.Box(id="schedule-once", children=dmc.Grid(children=[
            col(6, dmc.DateTimePicker(id="schedule-start", label="From", placeholder="Now", clearable=True,
                                      radius=RADIUS, firstDayOfWeek=1, valueFormat="ddd D MMM YYYY, HH:mm",
                                      popoverProps=ABOVE_MODAL)),
            col(6, dmc.DateTimePicker(id="schedule-end", label="Until", placeholder="Pick date and time",
                                      radius=RADIUS, firstDayOfWeek=1, valueFormat="ddd D MMM YYYY, HH:mm",
                                      popoverProps=ABOVE_MODAL)),
        ])),
        dmc.Box(id="schedule-weekly", display="none", children=dmc.Grid(children=[
            col(6, dmc.InputWrapper(label="Days", children=dmc.ChipGroup(
                id="schedule-days", multiple=True, value=[],
                children=dmc.Group(gap=4, children=[dmc.Chip(d.capitalize(), value=d, size="xs") for d in DAYS])))),
            col(3, dmc.TimeInput(id="schedule-start-time", label="From", radius=RADIUS)),
            col(3, dmc.TimeInput(id="schedule-end-time", label="Until", radius=RADIUS)),
        ])),
        dmc.Grid(align="flex-end", children=[
            col(9, dmc.TextInput(id="schedule-note", label="Note", placeholder="Optional", radius=RADIUS)),
            col(3, dmc.Button("Add window", id="schedule-add", radius=RADIUS, fullWidth=True,
                              leftSection=_icon("plus"))),
        ]),
        dmc.Alert(id="schedule-alert", hide=True, radius=RADIUS, variant="light", withCloseButton=True),
    ])


# ---- rendering of the data returned by mcp_tools.get_irrigation_schedule() -------------------

def _dt(value):
    return datetime.fromisoformat(value)


def day_marks(timeline):
    """{"YYYY-MM-DD": ["suspend", "irrigate"]}: the non-auto modes of every day, all zones."""
    marks = {}
    for segments in timeline.values():
        for seg in segments:
            if seg["mode"] == "auto":
                continue
            day, last = _dt(seg["start"]).date(), (_dt(seg["end"]) - timedelta(minutes=1)).date()
            while day <= last:
                modes = marks.setdefault(day.isoformat(), [])
                if seg["mode"] not in modes:
                    modes.append(seg["mode"])
                day += timedelta(days=1)
    return marks


def day_title(day, today):
    title = datetime.fromisoformat(day).strftime("%A %-d %B %Y")
    return f"{title} (today)" if day == today else title


def day_timeline(schedule, day):
    """One bar per zone over the 24 hours of `day`, plus the hour scale."""
    start = datetime.fromisoformat(day)
    end = start + timedelta(days=1)
    rows = [_zone_bar(zone, schedule["timeline"].get(zone, []), schedule["now"].get(zone, {}), start, end)
            for zone in ZONES]
    scale = dmc.Group(justify="space-between", children=[
        dmc.Text(f"{h:02d}:00", size="xs", c="dimmed") for h in (0, 6, 12, 18, 24)])
    return rows + [scale]


def _zone_bar(zone, segments, now, start, end):
    """The zone's modes over the day as sections of one bar; the tooltip lists them with their times."""
    parts = [(seg["mode"], max(_dt(seg["start"]), start), min(_dt(seg["end"]), end)) for seg in segments]
    parts = [(mode, a, b) for mode, a, b in parts if a < b]
    bar = dmc.ProgressRoot(size="xl", radius=RADIUS, children=[
        dmc.ProgressSection(value=(b - a) / (end - start) * 100, color=MODES[mode][1]) for mode, a, b in parts])
    times = [dmc.Text(f"{MODES[mode][0]} {a:%H:%M}–{'24:00' if b == end else f'{b:%H:%M}'}", size="xs")
             for mode, a, b in parts]
    current = MODES[now.get("mode", "auto")][0].lower()
    until = f" until {_when(now['until'])}" if now.get("until") else ""
    return dmc.Stack(gap=6, children=[
        dmc.Group(justify="space-between", wrap="nowrap", children=[
            dmc.Text(zone_label(zone), size="sm", fw=600),
            dmc.Text(f"now {current}{until}", size="xs", c="dimmed"),
        ]),
        dmc.Tooltip(label=times, boxWrapperProps={"w": "100%"}, children=bar),   # the box would shrink to 0
    ])


def _when(value):
    """'2026-12-04T08:00' -> 'Fri 4 Dec 08:00'."""
    return _dt(value).strftime("%a %-d %b %H:%M")


def day_windows(schedule, day, can_edit):
    """The windows that touch `day` (each once, even if it occurs twice), with a delete button."""
    start = datetime.fromisoformat(day)
    end = start + timedelta(days=1)
    seen, rows = set(), []
    for w in schedule["windows"]:
        if w["window_id"] in seen or not (_dt(w["start"]) < end and _dt(w["end"]) > start):
            continue
        seen.add(w["window_id"])
        rows.append(_window_row(w, can_edit))
    if not rows:
        return [dmc.Text("No windows on this day: every zone follows the automatic decision.",
                         size="sm", c="dimmed")]
    return rows


def _window_row(w, can_edit):
    label, color = MODES[w["mode"]]
    if w["repeat"] == "weekly":
        when = f"{_dt(w['start']):%H:%M} → {_dt(w['end']):%H:%M}"
        detail = ["every " + ", ".join(d.capitalize() for d in w["days"])]
    else:
        when = f"{_when(w['start'])} → {_when(w['end'])}"
        detail = ["once"]
    detail += [w["note"]] if w.get("note") else []
    detail.append(f"by {w['created_by']}")
    return dmc.Paper(withBorder=True, radius=RADIUS, p="sm", children=dmc.Group(
        justify="space-between", align="flex-start", wrap="nowrap", children=[
            dmc.Stack(gap=4, children=[
                dmc.Group(gap="xs", children=[dmc.Badge(label, color=color.split(".")[0], variant="light", size="sm"),
                                              dmc.Text(zone_label(w["zone"]), size="sm", fw=600)]),
                dmc.Text(when, size="sm"),
                dmc.Text(" · ".join(detail), size="xs", c="dimmed"),
            ]),
            dmc.Tooltip(label="Delete window" if can_edit else "Operators and admins only", children=dmc.ActionIcon(
                _icon("trash", 16), id={"type": "schedule-delete", "window": w["window_id"]},
                variant="subtle", color="red", radius=RADIUS, disabled=not can_edit,
            )),
        ]))
