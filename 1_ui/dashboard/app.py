"""Dashboard entry point: the Dash app and its layout, the login gate of the web server,
and the MCP endpoint (/_mcp) for the AI assistant.

  gui_callbacks.py   what the browser shows (Dash callbacks)
  mcp_tools.py       what the dashboard can do: the assistant's tools, called by the GUI too
  core.py            configuration, the field poller and calls to the REST services
"""
import logging

# dash-mantine-components v3 needs React 19, but Dash 4 still ships React 18.3.1 by default.
from dash._dash_renderer import _set_react_version

_set_react_version("19.2.4", "19.2.4")

import dash_mantine_components as dmc
from dash import Dash, dcc, html
from dash.mcp import configure_mcp_server
from flask import has_request_context, jsonify, redirect, request
from waitress import serve

import core
import mcp_tools
from common import localtime
from common.tokens import COOKIE_NAME, RANK
from components.header import header
from components.history_panel import history_modal
from components.login import login_page
from components.panels import zone_modal
from components.schedule_panel import schedule_modal
from components.toolbar import toolbar
from components.users_panel import users_modal
from components.zone_card import zone_card

log = logging.getLogger("dashboard")

# core.RADIUS is the radius token every surface uses.
THEME = {"radius": {"xl": "1rem"}}

app = Dash(
    __name__,
    title='Conversational Control of a Service Oriented IoT Field',
    enable_mcp=True,
    mcp_path="/_mcp",
    health_endpoint="health",
    suppress_callback_exceptions=True,     # the login page has none of the dashboard's components
)
# The assistant gets only the tools of mcp_tools.py: no GUI callbacks, layout or pages.
configure_mcp_server(include_layout=False, include_callbacks=False, include_clientside_callbacks=False,
                     include_pages=False)


def serve_layout():
    # Without a request (Dash checks the layout at startup) the dashboard is built for a viewer.
    # The role is the one identity has now (it may have changed since the sign-in).
    user = mcp_tools.current_user() if has_request_context() else {"role": "viewer"}
    if user:
        page = dashboard(can_edit=RANK[user["role"]] >= RANK["operator"])
    else:
        page = login_page(f"{core.IDENTITY_PUBLIC_URL}/auth/login?next=/", core.DEV_LOGIN)
    return dmc.MantineProvider(theme=THEME, children=page)


def dashboard(can_edit):
    zone_cards = [zone_card(zone) for zone in core.ZONES]
    return [
        dmc.AppShell(header={"height": 72}, padding="md", children=[
            dmc.AppShellHeader(header(), zIndex=940),   # above the scrim (900), below the modal layer (950)
            dmc.AppShellMain(dmc.Container(size="xl", children=dmc.Stack(gap="md", children=[
                dmc.Box(toolbar(core.rain_mode(), can_edit), mt="md", mb="xs"),     # some air above and below
                dmc.SimpleGrid(cols={"base": 1, "md": 2, "xl": 3}, children=zone_cards),
            ]))),
        ]),
        zone_modal(),
        schedule_modal(today=localtime.now().date().isoformat()),
        history_modal(),
        users_modal(),
        # dmc.Space(h="8rem"),    # clearance below the page
        # Transparent full-screen layer behind the status popover: clicking it closes it.
        # See `.scrim` in dashboard.css and toggle_popover() in gui_callbacks.py.
        html.Div(id="scrim", className="scrim", style={"display": "none"}),
        html.Div(id="user-scrim", className="scrim", style={"display": "none"}),
        dcc.Location(id="go-to", refresh=True),                 # render_user: to /logout when no longer allowed
        dcc.Store(id="expanded-zone"),
        dcc.Store(id="weather-choice", storage_type="local"),   # the city this browser shows (None: the field's)
        dcc.Interval(id="tick", interval=core.REFRESH_MS),
        dcc.Interval(id="weather-tick", interval=60_000),       # the adapter reads OpenWeather every 10 min
    ]


# ---- login gate: the session cookie holds the JWT issued by identity --------------------
OPEN_PATHS = {"/login", "/dev-login", "/logout", "/health",                             # our routes
              "/_dash-layout", "/_dash-dependencies", "/_favicon.ico", "/_reload-hash"}  # Dash's, for the login page
OPEN_PREFIXES = ("/assets/", "/_dash-component-suites/")                                # static JS, CSS and images


@app.server.before_request
def gate():
    if request.path == "/login":        # served by Dash; already signed in -> dashboard
        return redirect("/") if mcp_tools.current_user() else None
    # Signed in = a valid token of a user identity still knows as active (asked every 30 s at most).
    if request.path in OPEN_PATHS or request.path.startswith(OPEN_PREFIXES) or mcp_tools.current_user():
        return None
    if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
        return redirect("/login")
    return jsonify(error="authentication required"), 401        # e.g. /_mcp without a valid token


if core.DEV_LOGIN:
    @app.server.post("/dev-login")
    def dev_login():
        """Testing only: sign in with an allowed email, without Google."""
        try:
            data = core.request_json("POST", core.IDENTITY_URL + "/auth/dev-login", {"email": request.form.get("email", "")})
        except core.ServiceError:
            return redirect("/login?error=not_allowed")
        response = redirect("/")
        response.set_cookie(COOKIE_NAME, data["token"], max_age=core.SESSION_TTL_S, httponly=True, samesite="lax",
                            secure=core.COOKIE_SECURE, path="/")
        return response


@app.server.get("/logout")
def logout():
    if mcp_tools.caller():
        try:
            core.request_json("POST", core.IDENTITY_URL + "/auth/logout", {}, token=mcp_tools.caller_token())  # revokes it
        except (core.ServiceError, OSError):
            pass        # already refused (user deactivated or removed) or identity down: the cookie goes anyway
    response = redirect("/login")
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


app.layout = serve_layout

import gui_callbacks  # noqa: E402,F401  (registers the GUI's callbacks)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    core.start()
    log.info("serving on port %d, field from %s", core.PORT, core.FIELD_INSIGHT_URL)
    serve(app.server, host="0.0.0.0", port=core.PORT, threads=16)


if __name__ == "__main__":
    main()
