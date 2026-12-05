"""The GUI's callbacks. They only draw: whatever reads or changes the system goes through
mcp_tools, the same functions the AI assistant calls. None of them is exposed over MCP."""
import json
from datetime import date, datetime, timedelta
from functools import partial

import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, clientside_callback, ctx, no_update
from dash.exceptions import PreventUpdate

import core
import mcp_tools
from common import localtime
from common.tokens import RANK
from components.header import status_rows, telegram_code, user_panel
from components.login import ERRORS
from components.schedule_panel import day_marks, day_props, day_timeline, day_title, day_windows
from components.toolbar import RAIN_MODE_COLORS, weather_badge
from components.users_panel import users_table
from components.zone_card import decision_row, modal_title, weather_class, zone_facts, zone_hero, zone_name, zone_title
from viewmodel import chart_props, chart_series, health_checks, history_charts, sprinkler_state


def _zone_info(zones, zone):
    return zones.get(zone) or {"zone": zone}


def _can_edit():
    return mcp_tools.has_role("operator")     # the role identity has now; the services check it too


# ---- zones and status -----------------------------------------------------------------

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
    Input("tick", "n_intervals"),
)
def refresh(_n_intervals):
    """Refresh the zone cards and the connection status from the latest data."""
    status = mcp_tools.get_field_status()
    zone_ids = [output["id"]["zone"] for output in ctx.outputs_list[0]]
    info = partial(_zone_info, status["zones"])

    rows = [_zone_row(zone, info(zone), status["field_place"]) for zone in zone_ids]
    per_zone = [list(column) for column in zip(*rows)]

    checks = health_checks(zone_ids, info, status["central_reachable"], core.connected.is_set())
    color = "red" if any(not ok for _, ok, _ in checks) else "green"
    last_update = status["updated_at"][11:] if status["updated_at"] else "--:--:--"
    return (*per_zone, color, status_rows(checks, last_update))


def _zone_row(zone, info, place):
    color, variant, pulse = sprinkler_state(info)
    data, lines, areas = chart_props(zone)
    return (
        weather_class(info), color, variant, "sp-pulse" if pulse else "",
        zone_hero(info), data, lines, areas, decision_row(info), zone_facts(zone, info),
        zone_title(zone, place),
    )


# ---- weather: each browser shows the city its user chose (kept in its local storage) -------

@callback(
    Output("weather-badge", "children"),
    Output("weather-city", "placeholder"),
    Input("weather-tick", "n_intervals"),
    Input("weather-choice", "data"),
)
def show_weather(_n_intervals, city):
    """The weather of the chosen city (none: the field's place), its name as the search's placeholder."""
    try:
        weather = mcp_tools.get_weather(city)
    except core.ServiceError:
        return weather_badge(None), city or "City"
    return weather_badge(weather), weather["location"] or city or "City"


@callback(
    Output("weather-choice", "data"),
    Output("weather-city", "value"),
    Output("weather-city", "error"),
    Input("weather-city-btn", "n_clicks"),
    Input("weather-city", "n_submit"),   # Enter key
    State("weather-city", "value"),
    prevent_initial_call=True,
)
def change_city(_n_clicks, _n_submit, city):
    """Choose the city typed in the toolbar, if OpenWeather knows it; empty: back to the field's
    place. The box is emptied, so that its placeholder shows the city chosen."""
    city = (city or "").strip()
    if not city:
        return None, "", False
    try:
        mcp_tools.get_weather(city)
    except core.ServiceError as exc:
        return no_update, no_update, str(exc)
    return city, "", False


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
    status = mcp_tools.get_field_status(zone)
    info = _zone_info(status["zones"], zone)
    data, lines, areas = chart_props(zone)
    return (
        modal_title(zone, info, status["field_place"]), zone_hero(info, big=True), data, chart_series(zone),
        lines, areas, decision_row(info, big=True), zone_facts(zone, info, big=True),
        weather_class(info, "zone zone-modal"),
    )


@callback(
    Output("clear-tip", "label"),
    Input("clear-history", "n_clicks"),
    prevent_initial_call=True,
)
def clear_history(_n_clicks):
    """Clear the charts' history (kept by the dashboard) and report when it happened."""
    core.clear_history()
    return f"Cleared at {datetime.now(localtime.TIMEZONE):%H:%M:%S}"


@callback(
    Output("rain-mode", "color"),
    Input("rain-mode", "value"),
    prevent_initial_call=True,      # the selector starts on the current mode: nothing to set
)
def rain_override(mode):
    """Set the selected rain mode and tint the selector to match it."""
    mcp_tools.set_rain_mode(mode)
    return RAIN_MODE_COLORS[mode]


# ---- header popovers --------------------------------------------------------------------

@callback(
    Output("status-details", "display"),
    Output("scrim", "style"),
    Output("user-details", "display"),
    Output("user-scrim", "style"),
    Input("conn", "n_clicks"),
    Input("scrim", "n_clicks"),
    Input("user-menu-btn", "n_clicks"),
    Input("user-scrim", "n_clicks"),
    Input("users-open", "n_clicks"),
    State("status-details", "display"),
    State("user-details", "display"),
    prevent_initial_call=True,
)
def toggle_popover(_conn, _scrim, _btn, _user_scrim, _users, status_display, user_display):
    """Open a popover on its button's click; an outside click closes it. One at a time. Manage
    users closes the user menu, which would otherwise stay above the Users modal."""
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
    elif trigger in ("user-scrim", "users-open"):
        user_open = False

    return (
        "block" if status_open else "none", {"display": "block" if status_open else "none"},
        "block" if user_open else "none", {"display": "block" if user_open else "none"},
    )


@callback(
    Output("user-info", "children"),
    Output("user-menu-btn", "children"),
    Output("telegram-link", "display"),
    Output("telegram-unlink", "display"),
    Output("telegram-code", "display"),
    Output("users-open", "display"),
    Output("rain-mode", "disabled"),
    Output("go-to", "href"),
    Input("tick", "n_intervals"),
)
def render_user(_n_intervals):
    """Populate the account panel and the trigger letter with the current user, and show the
    Telegram button that applies (a code shown is hidden once the chat is linked). The role is
    read fresh, so a change made by an admin shows within a second: Manage users, rain mode.
    A user deactivated or removed meanwhile is signed out."""
    try:
        user = mcp_tools.get_current_user()
    except core.ServiceError:
        return (no_update,) * 7 + ("/logout",)
    minutes = max(0, int((datetime.fromisoformat(user["session_expires_at"]) - localtime.now()).total_seconds()) // 60)
    h, m = divmod(minutes, 60)
    initial = dmc.Text((user["display_name"] or user["email"])[:1].upper(), fw=700, size="md")
    linked, rank = user["telegram_linked"], RANK[user["role"]]
    return (user_panel({**user, "expires_in": f"{h}h {m}m" if h else f"{m}m"}), initial,
            "none" if linked else "block", "block" if linked else "none", "none" if linked else "block",
            "block" if rank >= RANK["admin"] else "none", rank < RANK["operator"], no_update)


# ---- users (admins) ---------------------------------------------------------------------------

@callback(
    Output("users-modal", "opened"),
    Input("users-open", "n_clicks"),
    prevent_initial_call=True,
)
def open_users(_n_clicks):
    return True


@callback(
    Output("users-list", "children"),
    Output("users-shown", "data"),
    Input("users-modal", "opened"),
    Input("users-refresh", "data"),
)
def render_users(opened, _refresh):
    """The table of users, read again after every change."""
    if not opened:
        raise PreventUpdate
    try:
        users = mcp_tools.list_users()["users"]
    except core.ServiceError as exc:
        return dmc.Alert(str(exc), color="red", variant="light", radius=core.RADIUS), {}
    shown = {str(user["id"]): {"role": user["role"], "active": user["active"]} for user in users}
    return users_table(users, (mcp_tools.current_user() or {}).get("id")), shown


@callback(
    Output("users-refresh", "data"),
    Output("users-alert", "children"),
    Output("users-alert", "color"),
    Output("users-alert", "hide"),
    Output("users-email", "value"),
    Output("users-name", "value"),
    Input("users-add", "n_clicks"),
    Input({"type": "user-role", "id": ALL}, "value"),
    Input({"type": "user-active", "id": ALL}, "checked"),
    Input({"type": "user-delete", "id": ALL}, "submit_n_clicks"),
    State("users-email", "value"),
    State("users-name", "value"),
    State("users-role", "value"),
    State("users-refresh", "data"),
    State("users-shown", "data"),
    prevent_initial_call=True,
)
def change_user(_add, _roles, _active, _delete, email, name, role, refresh, shown):
    """Add a user, change a role, (de)activate or remove one; then the table is read again (so a
    refused change shows the real state) and the result is reported."""
    trigger, value = ctx.triggered_id, ctx.triggered[0]["value"]
    if value is None:                   # a delete button just drawn, not clicked
        raise PreventUpdate
    if trigger != "users-add" and trigger["type"] != "user-delete":
        field = "role" if trigger["type"] == "user-role" else "active"
        if (shown or {}).get(str(trigger["id"]), {}).get(field) == value:
            raise PreventUpdate         # a row just drawn: the value is the one shown, nothing changed
    clear = no_update, no_update
    try:
        if trigger == "users-add":
            if not (email or "").strip():
                return no_update, "Enter the Google account to add.", "red", False, *clear
            user = mcp_tools.add_user((email or "").strip(), role, (name or "").strip() or None)
            message, clear = f"{user['email']} can now sign in as {user['role']}.", ("", "")
        elif trigger["type"] == "user-role":
            user = mcp_tools.update_user(trigger["id"], role=value)
            message = f"{user['email']} is now {user['role']}."
        elif trigger["type"] == "user-active":
            user = mcp_tools.update_user(trigger["id"], active=value)
            message = f"{user['email']} {'can sign in again' if value else 'can no longer sign in'}."
        else:
            mcp_tools.delete_user(trigger["id"])
            message = "User removed."
    except core.ServiceError as exc:
        return refresh + 1, str(exc), "red", False, no_update, no_update
    return refresh + 1, message, "green", False, *clear


@callback(
    Output("telegram-code", "children"),
    Input("telegram-link", "n_clicks"),
    Input("telegram-unlink", "n_clicks"),
    prevent_initial_call=True,
)
def link_telegram(_link, _unlink):
    """Link: show a one-time code to send to the bot. Unlink: the chat gets no more notifications."""
    try:
        if ctx.triggered_id == "telegram-unlink":
            mcp_tools.unlink_telegram()
            return None
        link = mcp_tools.create_telegram_code()
    except core.ServiceError as exc:
        return dmc.Text(str(exc), size="xs", c="red")
    return telegram_code(link["code"], link["expires_at"], core.TELEGRAM_BOT_USERNAME)


# ---- irrigation schedule modal ------------------------------------------------------------


@callback(
    Output("schedule-modal", "opened"),
    Input("schedule-open", "n_clicks"),
    prevent_initial_call=True,
)
def open_schedule(_n_clicks):
    return True


@callback(
    Output("schedule-once", "display"),
    Output("schedule-weekly", "display"),
    Input("schedule-repeat", "value"),
)
def schedule_repeat_fields(repeat):
    return ("none", "block") if repeat == "weekly" else ("block", "none")


@callback(
    Output("schedule-day", "getDayProps"),
    Input("schedule-modal", "opened"),
    Input("schedule-month", "data"),
    Input("schedule-refresh", "data"),
)
def mark_calendar(opened, month, _refresh):
    """Mark the days with windows in the month the calendar shows. That month ("YYYY-MM") is
    written to schedule-month by assets/schedule-calendar.js whenever the marks are for another."""
    if not opened:
        raise PreventUpdate
    month = month or localtime.now().date().isoformat()[:7]
    first = date.fromisoformat(f"{month}-01")
    try:    # from a week before the 1st to the last day drawn (the grid ends at most 6 weeks after it)
        data = mcp_tools.get_irrigation_schedule(start=(first - timedelta(days=7)).isoformat(),
                                                 end=(first + timedelta(days=43)).isoformat())
    except core.ServiceError:
        return day_props(month, {})     # the day view shows the error
    return day_props(month, day_marks(data["timeline"]))


@callback(
    Output("schedule-day-title", "children"),
    Output("schedule-day-timeline", "children"),
    Output("schedule-day-windows", "children"),
    Output("schedule-add", "disabled"),
    Output("schedule-zones", "data"),
    Input("schedule-modal", "opened"),
    Input("schedule-day", "value"),
    Input("schedule-refresh", "data"),
)
def render_day(opened, day, _refresh):
    """The selected day: one bar per zone and the windows touching it; the zones of the form,
    named like the cards."""
    if not opened:
        raise PreventUpdate
    today = localtime.now().date().isoformat()
    day = day or today
    can_edit = _can_edit()
    place = mcp_tools.get_field_status()["field_place"]
    zones = [{"value": zone, "label": zone_name(zone, place)} for zone in core.ZONES]
    try:
        data = mcp_tools.get_irrigation_schedule(start=day, end=(date.fromisoformat(day) + timedelta(days=1)).isoformat())
    except core.ServiceError as exc:
        error = dmc.Alert(str(exc), color="red", variant="light", radius=core.RADIUS)
        return day_title(day, today), [], [error], not can_edit, zones
    return (day_title(day, today), day_timeline(data, day, place), day_windows(data, day, can_edit, place),
            not can_edit, zones)


@callback(
    Output("schedule-alert", "children"),
    Output("schedule-alert", "color"),
    Output("schedule-alert", "hide"),
    Output("schedule-refresh", "data"),
    Input("schedule-add", "n_clicks"),
    State("schedule-zones", "value"),
    State("schedule-mode", "value"),
    State("schedule-repeat", "value"),
    State("schedule-start", "value"),
    State("schedule-end", "value"),
    State("schedule-days", "value"),
    State("schedule-start-time", "value"),
    State("schedule-end-time", "value"),
    State("schedule-note", "value"),
    State("schedule-refresh", "data"),
    prevent_initial_call=True,
)
def add_schedule_window(_n_clicks, zones, mode, repeat, start, end, days, start_time, end_time, note, refresh):
    """Form -> mcp_tools.add_irrigation_window(); the result goes in the alert."""
    weekly = repeat == "weekly"
    required = {"zones": zones, "until": end_time if weekly else end}
    if weekly:
        required |= {"days": days, "from": start_time}
    missing = [name for name, value in required.items() if not value]
    if missing:
        return f"Missing: {', '.join(missing)}.", "orange", False, no_update
    try:
        result = mcp_tools.add_irrigation_window(
            zones=zones, mode=mode, repeat=repeat, end=end_time if weekly else end,
            start=start_time if weekly else (start or None), days=days if weekly else None, note=note or None,
        )
    except core.ServiceError as exc:
        return str(exc), "red", False, no_update
    place = mcp_tools.get_field_status()["field_place"]
    names = ", ".join(zone_name(w["zone"], place) for w in result["windows"])
    return f"{mode.capitalize()} window added on {names}.", "green", False, (refresh or 0) + 1


@callback(
    Output("schedule-alert", "children", allow_duplicate=True),
    Output("schedule-alert", "color", allow_duplicate=True),
    Output("schedule-alert", "hide", allow_duplicate=True),
    Output("schedule-refresh", "data", allow_duplicate=True),
    Input({"type": "schedule-delete", "window": ALL}, "n_clicks"),
    State("schedule-refresh", "data"),
    prevent_initial_call=True,
)
def delete_schedule_window(_n_clicks, refresh):
    # Re-rendered delete buttons trigger this with an empty value: only a real click counts.
    if not ctx.triggered_id or not ctx.triggered[0]["value"]:
        raise PreventUpdate
    try:
        result = mcp_tools.delete_irrigation_window(ctx.triggered_id["window"])
    except core.ServiceError as exc:
        return str(exc), "red", False, no_update
    window, place = result["deleted"], mcp_tools.get_field_status()["field_place"]
    return (f"{window['mode'].capitalize()} window of {zone_name(window['zone'], place)} deleted.",
            "green", False, (refresh or 0) + 1)


# ---- field history modal --------------------------------------------------------------------

@callback(
    Output("history-modal", "opened"),
    Output("history-zone", "data"),
    Input("history-open", "n_clicks"),
    prevent_initial_call=True,
)
def open_history(_n_clicks):
    """Open the modal, with the zones named like the cards."""
    place = mcp_tools.get_field_status()["field_place"]
    return True, [{"value": zone, "label": zone_name(zone, place)} for zone in core.ZONES]


@callback(
    Output("history-soil", "data"),
    Output("history-soil", "referenceAreas"),
    Output("history-air", "data"),
    Output("history-air", "referenceAreas"),
    Output("history-alert", "children"),
    Output("history-alert", "hide"),
    Input("history-modal", "opened"),
    Input("history-zone", "value"),
    Input("history-start", "value"),
    Input("history-end", "value"),
    Input("history-tick", "n_intervals"),
)
def render_history(opened, zone, start, end, _n_intervals):
    """The zone from start (empty: 6 hours before the end) to end (empty: now, redrawn every 10 s)."""
    if not opened or (end and ctx.triggered_id == "history-tick"):
        raise PreventUpdate
    try:
        history = mcp_tools.get_field_history(zone, start=start, end=end)
    except core.ServiceError as exc:
        return [], [], [], [], str(exc), False
    return *history_charts(history), "", True


# ---- login page ---------------------------------------------------------------------------
# Runs in the browser, because server callbacks need a signed-in user.
clientside_callback(
    f"""function(search) {{
        const messages = {json.dumps(ERRORS)};
        const message = messages[new URLSearchParams(search || "").get("error")];
        return [message || "", !message];
    }}""",
    Output("login-error", "children"),
    Output("login-error", "hide"),
    Input("login-url", "search"),
)
