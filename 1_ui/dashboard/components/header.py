from datetime import datetime

import dash_mantine_components as dmc
from dash import html
from dash_iconify import DashIconify

from common import localtime

from core import RADIUS


def header(actions=True):
    """The app bar; the login page uses it with actions=False (title only)."""
    return dmc.Group(
        h="100%", px="md", justify="space-between", wrap="nowrap",
        children=[
            _title(),
            dmc.Group(gap="sm", wrap="nowrap", children=[_clear_button(), _status_menu(), _user_menu()])
            if actions else None,
        ],
    )


def _title():
    return dmc.Stack(gap=0, children=[
        dmc.Title(['', html.I('"Conversational Control of a Service Oriented IoT Field"'), ''], order=3),
        dmc.Text("Service Design & Engineering @UniTN", size="sm", c="dimmed"),
    ])


def _clear_button():
    return dmc.Tooltip(
        id="clear-tip", label="Clear historical data",
        children=dmc.ActionIcon(
            DashIconify(icon="tabler:rotate-clockwise-2", width=20),
            id="clear-history", variant="default", radius="xl", size="lg",
        ),
    )


def _user_menu():
    # ActionIcon has no href; the popover is a Paper like the status one, and the
    # /logout link is handled by app.py. user-info is redrawn every second, the rest is not
    # (a Telegram code stays on screen).
    return dmc.Box(pos="relative", children=[
        dmc.ActionIcon(
            dmc.Text("?", fw=700, size="md"),
            id="user-menu-btn", variant="light", color="gray", radius="xl", size="lg",
        ),
        dmc.Paper(
            id="user-details", withBorder=True, shadow="md", radius=RADIUS, p="sm",
            display="none", pos="absolute", right=0, top="calc(100% + 10px)", w="280px",
            style={"zIndex": 1000},
            children=dmc.Stack(gap="xs", children=[
                html.Div(id="user-info", children=dmc.Text("loading…", size="sm", c="dimmed")),
                _telegram_section(),
                # Admins only (render_user sets its display); opens the Users modal.
                dmc.Button("Manage users", id="users-open", display="none", fullWidth=True, variant="light",
                           color="gray", leftSection=DashIconify(icon="tabler:users", width=16)),
                dmc.Divider(my="xs"),
                html.A(href="/logout", style={"textDecoration": "none"},
                       children=dmc.Button(
                           "Sign out", fullWidth=True, variant="light", color="red",
                           leftSection=DashIconify(icon="tabler:logout", width=16),
                       )),
            ]),
        ),
    ])


def _telegram_section():
    """Link Telegram (shows a code for the bot) or Unlink: render_user shows the one that applies."""
    icon = DashIconify(icon="tabler:brand-telegram", width=16)
    return dmc.Stack(gap="xs", children=[
        dmc.Button("Link Telegram", id="telegram-link", display="none", fullWidth=True, variant="light",
                   color="blue", leftSection=icon),
        dmc.Button("Unlink Telegram", id="telegram-unlink", display="none", fullWidth=True, variant="subtle",
                   color="gray", leftSection=icon),
        dmc.Box(id="telegram-code"),
    ])


def telegram_code(code, expires_at, bot):
    """How to use a link code: open the bot with it (if its username is known) or send it."""
    until = datetime.fromisoformat(expires_at).astimezone(localtime.TIMEZONE)
    open_bot = html.A(href=f"https://t.me/{bot}?start={code}", target="_blank", style={"textDecoration": "none"},
                      children=dmc.Button("Open the bot", fullWidth=True, size="xs", radius=RADIUS))
    return dmc.Stack(gap=6, children=[
        open_bot if bot else None,
        dmc.Text(["or send ", dmc.Code(f"/start {code}"), f" to {'@' + bot if bot else 'the bot'}"], size="xs"),
        dmc.Text(f"Valid until {until:%H:%M}. Then this chat receives the field's notifications.",
                 size="xs", c="dimmed"),
    ])


def user_panel(claims):
    rows = [
        dmc.Group(gap="md", wrap="nowrap", align="center", children=[
            dmc.Avatar(name=(claims.get("display_name") or claims.get("email", "?"))[:1].upper(),
                       variant="light", size="lg"),
            dmc.Stack(gap={"xs": 2}, children=[
                dmc.Text(claims.get("display_name") or claims.get("email", "Unknown user"),
                         size="sm", fw=700),
                dmc.Text(claims.get("email", ""), size="xs", c="dimmed")
                        if claims.get("display_name") else None,
            ]),
        ]),
        dmc.Divider(my="xs"),
        _info_row("Role", claims.get("role", "-")),
        _info_row("Expires", claims.get("expires_in", "-")),
        _info_row("Telegram", "linked" if claims.get("telegram_linked") else "not linked"),
        dmc.Divider(my="xs"),
    ]
    return dmc.Stack(gap="xs", children=rows)


def _info_row(label, value):
    return dmc.Group(justify="space-between", wrap="nowrap", gap="sm", children=[
        dmc.Text(label, size="xs", c="dimmed"),
        dmc.Text(value, size="xs", fw=500),
    ])


def _status_menu():
    return dmc.Box(pos="relative", children=[
        dmc.ActionIcon(
            DashIconify(icon="tabler:circle-chevron-down", width=20),
            id="conn", variant="light", color="gray", radius="xl", size="lg",
        ),
        dmc.Paper(
            id="status-details", withBorder=True, shadow="md", radius=RADIUS, p="sm",
            display="none", pos="absolute", right=0, top="calc(100% + 10px)", w="360px",
            style={"zIndex": 1000},
            children=dmc.Text("waiting for data…", size="sm"),
        ),
    ])


def status_rows(checks, last_update):
    rows = [dmc.Text(f"Last update {last_update}", size="xs", c="dimmed",
                     ta="right", fs="italic", mb="xs")]
    rows += [_check_row(*check) for check in checks]
    return dmc.Stack(gap="xs", children=rows)


def _check_row(label, ok, detail):
    return dmc.Group(justify="space-between", wrap="nowrap", gap="xs", children=[
        dmc.Group(gap=6, wrap="nowrap", children=[
            dmc.Text("●", size="xs", c="gray.5" if ok is None else "green.6" if ok else "red.6"),
            dmc.Text(label, size="sm"),
        ]),
        dmc.Text(detail, size="xs", ta="right", c="red.7" if ok is False else "dimmed"),
    ])
