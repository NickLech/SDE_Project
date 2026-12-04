import dash_mantine_components as dmc
from dash import dcc, get_asset_url, html
from dash_iconify import DashIconify

from components.header import header
from core import RADIUS

BACKGROUND = "San-Michele-all_Adige.jpg"
ERRORS = {      # ?error=... set by identity, shown by the login page's clientside callback (gui_callbacks.py)
    "not_allowed": "This account is not allowed to access the system. Ask an administrator to add it.",
    "unverified": "Your Google email is not verified.",
    "failed": "Google sign-in failed. Please try again.",
}


def login_page(google_url, dev_login=False):
    return dmc.AppShell(header={"height": 72}, padding=0, children=[
        dcc.Location(id="login-url", refresh=False),
        dmc.AppShellHeader(header(actions=False)),
        dmc.AppShellMain(dmc.BackgroundImage(src=get_asset_url(BACKGROUND), children=dmc.Center(
            # The visible area below the header: the photo covers it whatever the aspect ratio.
            mih="calc(100dvh - var(--app-shell-header-offset, 0rem))", p="md",
            children=_card(google_url, dev_login),
        ))),
    ])


def _card(google_url, dev_login):
    return dmc.Paper(
        withBorder=True, shadow="md", radius=RADIUS, p="xl", w="100%", maw=380,
        children=dmc.Stack(align="center", gap="md", children=[
            dmc.Avatar(DashIconify(icon="tabler:user", width=40), size="xl", variant="light"),
            dmc.Text("Sign in to connect to your field.", size="sm", c="dimmed", ta="center"),
            dmc.Alert(id="login-error", hide=True, color="red", variant="light", radius=RADIUS, w="100%",
                      icon=DashIconify(icon="tabler:alert-circle", width=18)),
            dmc.Button(
                "Sign in with Google", fullWidth=True, variant="default", radius=RADIUS, size="md",
                leftSection=DashIconify(icon="logos:google-icon", width=18),
                buttonProps={"component": "a", "href": google_url},     # a plain link to identity
            ),
            _dev_form() if dev_login else None,
        ]),
    )


def _dev_form():
    # A native form POST to /dev-login (app.py), which sets the session cookie and redirects.
    return html.Form(method="post", action="/dev-login", style={"width": "100%"}, children=dmc.Stack(gap="xs", children=[
        dmc.Divider(label="Test login (DEV_LOGIN=1), no Google", labelPosition="center", variant="dashed", my="xs"),
        dmc.TextInput(name="email", placeholder="allowed email", required=True, radius=RADIUS,
                      inputProps={"type": "email"}, leftSection=DashIconify(icon="tabler:mail", width=16)),
        dmc.Button("Sign in", fullWidth=True, variant="light", radius=RADIUS, buttonProps={"type": "submit"}),
    ]))
