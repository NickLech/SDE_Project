import json
import time
import urllib.request
from datetime import datetime, timezone
from functools import partial

from dash import ALL, Input, Output, State, callback, clientside_callback, ctx
from dash.exceptions import PreventUpdate

import core
import auth
from flask import request
import dash_mantine_components as dmc
from components.header import status_rows, user_panel
from components.toolbar import weather_badge
from components.zone_card import decision_row, modal_title, weather_class, zone_facts, zone_hero, zone_title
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
    Output({"type": "zone-title", "zone": ALL}, "children"),
    Output("conn", "color"),
    Output("status-details", "children"),
    Output("weather-badge", "children"),
    Input("tick", "n_intervals"),
)
def refresh(_n_intervals):
    """Refresh the zone cards, the connection status and the weather from the latest data."""
    zones, central_up, wall = core.snapshot()
    zone_ids = [output["id"]["zone"] for output in ctx.outputs_list[0]]
    info = partial(_zone_info, zones)

    place = core.field_place()
    rows = [_zone_row(zone, info(zone), place) for zone in zone_ids]
    per_zone = [list(column) for column in zip(*rows)]

    checks = health_checks(zone_ids, info, central_up, core.connected.is_set())
    issues = sum(not ok for _, ok, _ in checks)
    color = "red" if issues else "green"
    last_update = wall.strftime("%H:%M:%S") if wall else "--:--:--"

    return (*per_zone, color, status_rows(checks, last_update), weather_badge(core.weather()))


def _zone_row(zone, info, place):
    color, variant, pulse = sprinkler_state(info)
    data, lines, areas = chart_props(zone)
    return (
        weather_class(info), color, variant, "sp-pulse" if pulse else "",
        zone_hero(info), data, lines, areas, decision_row(info), zone_facts(zone, info),
        zone_title(zone, place),
    )


@callback(
    Output("weather-city", "error"),
    Input("weather-city-btn", "n_clicks"),
    Input("weather-city", "n_submit"),   # Enter key
    State("weather-city", "value"),
    prevent_initial_call=True,
)
def change_city(_n_clicks, _n_submit, city):
    """Ask the weather adapter to read the weather of another city (it resolves the coordinates)."""
    city = (city or "").strip()
    if not city:
        return "Enter a city"
    if not core.connected.is_set():
        return "Broker offline"
    # Retained, so the choice survives a restart of the weather adapter.
    core.client.publish("field/weather/location", json.dumps({"city": city[:100]}), qos=1, retain=True)
    return False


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
        modal_title(zone, info, core.field_place()), zone_hero(info, big=True), data, chart_series(zone),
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
    Output("user-details", "display"),
    Output("user-scrim", "style"),
    Input("conn", "n_clicks"),
    Input("scrim", "n_clicks"),
    Input("user-menu-btn", "n_clicks"),
    Input("user-scrim", "n_clicks"),
    State("status-details", "display"),
    State("user-details", "display"),
    prevent_initial_call=True,
)
def toggle_popover(_conn, _scrim, _btn, _user_scrim, status_display, user_display):
    """Open a popover on its button's click; an outside click closes it. One at a time."""
    status_open = status_display not in (None, "none")
    user_open = user_display not in (None, "none")

    trigger = ctx.triggered_id
    if trigger == "conn":
        status_open = not status_open
        user_open = False
    elif trigger == "scrim":
        status_open = False
    elif trigger == "user-menu-btn":
        user_open = not user_open
        status_open = False
    elif trigger == "user-scrim":
        user_open = False

    return (
        "block" if status_open else "none", {"display": "block" if status_open else "none"},
        "block" if user_open else "none", {"display": "block" if user_open else "none"},
    )


@callback(
    Output("user-details", "children"),
    Output("user-menu-btn", "children"),
    Input("tick", "n_intervals"),
)
def render_user(_n_intervals):
    """Populate the account panel and the trigger letter with the current user."""
    claims = _user_claims()
    trigger = dmc.Text(
        (claims.get("display_name") or claims.get("email", "?"))[:1].upper(), fw=700, size="md"
    )
    return user_panel(claims), trigger


def _user_claims():
    data = auth.claims() or {}
    exp = data.get("exp")
    remaining = max(0, exp - time.time()) if exp else None
    expires_in = "-"
    if remaining is not None:
        h, rem = divmod(int(remaining), 3600)
        m = rem // 60
        expires_in = f"{h}h {m}m" if h else f"{m}m"

    me = _identity_me()
    email = (me or {}).get("email") or data.get("email", "")
    return {
        "display_name": (me or {}).get("display_name"),
        "email": email,
        "role": (me or {}).get("role") or data.get("role", "-"),
        "expires_in": expires_in,
    }


def _identity_me():
    token = auth.token_from(request.headers.get("Authorization"), request.cookies.get("session"))
    if not token:
        return None
    req = urllib.request.Request(
        auth.IDENTITY_URL + "/users/me",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:
            return json.loads(resp.read())
    except Exception:
        return None


# Login page: runs in the browser, because server callbacks need a signed-in user.
clientside_callback(
    f"""function(search) {{
        const messages = {json.dumps(auth.MESSAGES)};
        const message = messages[new URLSearchParams(search || "").get("error")];
        return [message || "", !message];
    }}""",
    Output("login-error", "children"),
    Output("login-error", "hide"),
    Input("login-url", "search"),
)
