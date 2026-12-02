import json
from datetime import datetime, timezone
from functools import partial

from dash import ALL, Input, Output, State, callback, ctx
from dash.exceptions import PreventUpdate

import core
from components.header import status_rows
from components.zone_card import decision_row, modal_title, weather_class, zone_facts, zone_hero
from viewmodel import (chart_props, chart_series, health_checks,
                       sprinkler_state)

RAIN_MODE_COLORS = {"auto": "green", "dry": "orange", "rain": "cyan"}


def _zone_info(zones, zone):
    return zones.get(zone) or {"zone": zone}


@callback(
    Output({"type": "zone-card", "zone": ALL}, "className"),
    Output({"type": "zone-sprinkler", "zone": ALL}, "color"),
    Output({"type": "zone-sprinkler", "zone": ALL}, "variant"),
    Output({"type": "zone-sprinkler", "zone": ALL}, "className"),
    Output({"type": "zone-hero", "zone": ALL}, "children"),
    Output({"type": "zone-chart", "zone": ALL}, "data"),
    Output({"type": "zone-chart", "zone": ALL}, "referenceLines"),
    Output({"type": "zone-chart", "zone": ALL}, "referenceAreas"),
    Output({"type": "zone-decision", "zone": ALL}, "children"),
    Output({"type": "zone-facts", "zone": ALL}, "children"),
    Output("conn", "children"),
    Output("conn", "color"),
    Output("status-details", "children"),
    Input("tick", "n_intervals"),
)
def refresh(_n_intervals):
    """Refresh the zone cards and the connection status from the latest data."""
    zones, central_up, wall = core.snapshot()
    zone_ids = [output["id"]["zone"] for output in ctx.outputs_list[0]]
    info = partial(_zone_info, zones)

    rows = [_zone_row(zone, info(zone)) for zone in zone_ids]
    per_zone = [list(column) for column in zip(*rows)]

    checks = health_checks(zone_ids, info, central_up, core.connected.is_set())
    issues = sum(not ok for _, ok, _ in checks)
    # The button stays compact: the timestamp is in the status panel.
    if issues:
        label, color = f"{issues} issue{'s' if issues > 1 else ''}", "red"
    else:
        label, color = "LIVE", "green"
    last_update = wall.strftime("%H:%M:%S") if wall else "--:--:--"

    return (*per_zone, label, color, status_rows(checks, last_update))


def _zone_row(zone, info):
    color, variant, pulse = sprinkler_state(info)
    data, lines, areas = chart_props(zone)
    return (
        weather_class(info), color, variant, "sp-pulse" if pulse else "",
        zone_hero(info), data, lines, areas, decision_row(info), zone_facts(zone, info),
    )


@callback(
    Output("zone-modal", "opened"),
    Output("expanded-zone", "data"),
    Input({"type": "zone-expand", "zone": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def open_zone(_n_clicks):
    """Open the fullscreen modal of the zone whose expand button was clicked."""
    # The value is empty when the buttons are rendered, not clicked.
    if not ctx.triggered_id or not ctx.triggered[0]["value"]:
        raise PreventUpdate
    return True, ctx.triggered_id["zone"]


@callback(
    Output("zone-modal-title", "children"),
    Output("zone-modal-hero", "children"),
    Output("zone-modal-chart", "data"),
    Output("zone-modal-chart", "series"),
    Output("zone-modal-chart", "referenceLines"),
    Output("zone-modal-chart", "referenceAreas"),
    Output("zone-modal-decision", "children"),
    Output("zone-modal-facts", "children"),
    Output("zone-modal-card", "className"),
    Input("tick", "n_intervals"),
    Input("expanded-zone", "data"),
    State("zone-modal", "opened"),
    prevent_initial_call=True,
)
def refresh_modal(_n_intervals, zone, opened):
    """Refresh the fullscreen modal of the opened zone."""
    if not zone or not opened:
        raise PreventUpdate
    info = _zone_info(core.snapshot()[0], zone)
    data, lines, areas = chart_props(zone)
    return (
        modal_title(zone, info), zone_hero(info, big=True), data, chart_series(zone),
        lines, areas, decision_row(info, big=True), zone_facts(zone, info, big=True),
        weather_class(info, "zone zone-modal"),
    )


@callback(
    Output("clear-tip", "label"),
    Input("clear-history", "n_clicks"),
    prevent_initial_call=True,
)
def clear_history(_n_clicks):
    """Clear the charts' history and report when it happened."""
    core.clear_history()
    return f"Cleared at {datetime.now(timezone.utc).strftime('%H:%M:%S')} UTC"


@callback(
    Output("rain-mode", "color"),
    Input("rain-mode", "value"),
)
def rain_override(mode):
    """Publish the selected rain mode and tint the selector to match it."""
    if core.connected.is_set():
        _publish_rain_mode(mode)
    return RAIN_MODE_COLORS.get(mode, "gray")


def _publish_rain_mode(mode):
    # The rain service reads this topic to know whether it controls the rain itself.
    core.client.publish("field/rain/mode", json.dumps({"mode": mode}), qos=1, retain=True)
    if mode == "auto":
        return
    payload = json.dumps({"state": "on" if mode == "rain" else "off"})
    for zone in core.ZONES:
        core.client.publish(f"field/{zone}/rain/state", payload, qos=1, retain=True)


@callback(
    Output("status-details", "display"),
    Output("scrim", "style"),
    Input("conn", "n_clicks"),
    Input("scrim", "n_clicks"),
    State("status-details", "display"),
    prevent_initial_call=True,
)
def toggle_status(_conn, _scrim, status_display):
    """Toggle the status panel; an outside click closes it."""
    status_open = status_display not in (None, "none")

    if ctx.triggered_id == "conn":
        status_open = not status_open
    elif ctx.triggered_id == "scrim":
        status_open = False

    display = "block" if status_open else "none"
    return display, {"display": display}