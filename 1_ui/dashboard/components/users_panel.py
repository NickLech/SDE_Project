"""Users modal, for admins (opened from the user menu): who may sign in and with which role. It reads and changes them
through mcp_tools (list_users, add_user, update_user, delete_user), which identity checks;
callbacks are in gui_callbacks.py."""
from datetime import datetime

import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from common import localtime
from components.schedule_panel import ABOVE_MODAL
from core import RADIUS

ROLES = [{"value": role, "label": role.capitalize()} for role in ("viewer", "operator", "admin")]


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def users_modal():
    """The form to add a user, then the table of users."""
    return dmc.Modal(
        id="users-modal", opened=False, size=1000, radius=RADIUS, padding="lg",
        title=dmc.Group(gap="sm", children=[_icon("users", 22), dmc.Text("Users", fw=700, size="lg")]),
        children=dmc.Stack(gap="md", children=[
            dcc.Store(id="users-refresh", data=0),        # bumped after every change
            dcc.Store(id="users-shown", data={}),         # role and active of each row drawn, by id
            dmc.Group(align="flex-end", children=[
                dmc.TextInput(id="users-email", label="Google account", placeholder="name@gmail.com", w=260,
                              radius=RADIUS),
                dmc.TextInput(id="users-name", label="Name", placeholder="Optional", w=200, radius=RADIUS),
                dmc.Select(id="users-role", label="Role", data=ROLES, value="viewer", allowDeselect=False, w=140,
                           radius=RADIUS, comboboxProps=ABOVE_MODAL),
                dmc.Button("Add", id="users-add", radius=RADIUS, leftSection=_icon("user-plus")),
            ]),
            dmc.Alert(id="users-alert", variant="light", radius=RADIUS, hide=True),
            dmc.Box(id="users-list"),
            dmc.Text("Viewer: can only read. Operator: can also change the schedule and the rain mode. "
                     "Admin: can also manage users. A deactivated user cannot sign in.", size="xs", c="dimmed"),
        ]),
    )


def users_table(users, my_id):
    """One row per user; your own row cannot be changed (no locking yourself out)."""
    head = dmc.TableThead(dmc.TableTr([dmc.TableTh(title) for title in
                                       ("User", "Role", "Active", "Telegram", "Last sign-in", "")]))
    return dmc.Table(highlightOnHover=True, verticalSpacing="sm",
                     children=[head, dmc.TableTbody([_row(user, user["id"] == my_id) for user in users])])


def _row(user, me):
    uid = user["id"]
    name = user["display_name"] or user["email"]
    delete = None if me else dcc.ConfirmDialogProvider(
        id={"type": "user-delete", "id": uid},
        message=f"Remove {user['email']}? They will no longer be able to sign in.",
        children=dmc.ActionIcon(_icon("trash"), variant="subtle", color="red", radius=RADIUS),
    )
    return dmc.TableTr([
        dmc.TableTd(dmc.Stack(gap=0, children=[
            dmc.Text(f"{name} (you)" if me else name, size="sm", fw=500),
            dmc.Text(user["email"], size="xs", c="dimmed") if user["display_name"] else None,
        ])),
        dmc.TableTd(dmc.Select(id={"type": "user-role", "id": uid}, data=ROLES, value=user["role"],
                               allowDeselect=False, disabled=me, w=130, size="xs", radius=RADIUS,
                               comboboxProps=ABOVE_MODAL)),
        dmc.TableTd(dmc.Switch(id={"type": "user-active", "id": uid}, checked=user["active"], disabled=me)),
        dmc.TableTd(dmc.Badge("linked", color="blue", variant="light") if user["telegram_linked"]
                    else dmc.Text("–", c="dimmed")),
        dmc.TableTd(dmc.Text(_when(user["last_login_at"]), size="sm")),
        dmc.TableTd(delete),
    ])


def _when(utc):
    if not utc:
        return "never"
    return f"{datetime.fromisoformat(utc).astimezone(localtime.TIMEZONE):%-d %b %Y, %H:%M}"
