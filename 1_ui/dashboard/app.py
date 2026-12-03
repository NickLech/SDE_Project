import logging
import os

# dash-mantine-components v3 needs React 19, but Dash 4 still ships React 18.3.1 by default.
from dash._dash_renderer import _set_react_version

_set_react_version("19.2.4", "19.2.4")

import dash_mantine_components as dmc
from dash import Dash, dcc, html
from flask import has_request_context
from waitress import serve

import auth
import core
from components.header import header
from components.login import login_page
from components.panels import zone_modal
from components.toolbar import toolbar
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

try:
    from dash.mcp import configure_mcp_server
    configure_mcp_server(expose_callback_docstrings=True)
except ImportError:
    pass


def serve_layout():
    if has_request_context() and not auth.claims():
        page = login_page(auth.GOOGLE_LOGIN_URL, auth.DEV_LOGIN)
    else:
        page = dashboard()
    return dmc.MantineProvider(theme=THEME, children=page)


def dashboard():
    zone_cards = [zone_card(zone) for zone in core.ZONES]
    return [
        dmc.AppShell(header={"height": 72}, padding="md", children=[
            dmc.AppShellHeader(header(), zIndex=940),   # above the scrim (900), below the modal layer (950)
            dmc.AppShellMain(dmc.Container(size="xl", children=dmc.Stack(gap="md", children=[
                toolbar(),
                dmc.SimpleGrid(cols={"base": 1, "md": 2, "xl": 3}, children=zone_cards),
            ]))),
        ]),
        zone_modal(),
        dmc.Space(h="8rem"),    # clearance below the page
        # Transparent full-screen layer behind the status popover: clicking it closes it.
        # See `.scrim` in dashboard.css and toggle_status() in callbacks.py.
        html.Div(id="scrim", className="scrim", style={"display": "none"}),
        html.Div(id="user-scrim", className="scrim", style={"display": "none"}),
        dcc.Store(id="expanded-zone"),
        dcc.Interval(id="tick", interval=core.REFRESH_MS),
    ]


auth.install(app.server)
app.layout = serve_layout

import callbacks  # noqa: E402,F401  (registers all callbacks)


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    core.start()
    log.info("serving on port %d, central at %s", core.PORT, core.CENTRAL_URL)
    serve(app.server, host="0.0.0.0", port=core.PORT, threads=16)


if __name__ == "__main__":
    main()