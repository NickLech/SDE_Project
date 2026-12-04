import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from components.schedule_panel import schedule_button
from core import RADIUS

RAIN_MODE_COLORS = {"auto": "green", "dry": "orange", "rain": "cyan"}


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def toolbar(rain_mode, can_edit):
    """Schedule button on the left, rain mode on the right (operators and admins only)."""
    return dmc.Group(justify="space-between", children=[
        schedule_button(),
        dmc.Paper(withBorder=True, radius=RADIUS, p="xs", children=dmc.Group(gap="sm", children=[
            _rain_selector(rain_mode, can_edit)])),
    ])


def _rain_selector(mode, can_edit):
    return dmc.SegmentedControl(
        id="rain-mode", value=mode, color=RAIN_MODE_COLORS[mode], disabled=not can_edit, radius=RADIUS,
        data=[
            {"value": "auto", "label": dmc.Group(
                gap=4, align="center", wrap="nowrap",
                children=[_icon("leaf"), dmc.Text("AUTO", size="xs", fw=600)])},
            {"value": "dry", "label": dmc.Center(_icon("sun"))},
            {"value": "rain", "label": dmc.Center(_icon("cloud-rain"))},
        ],
    )