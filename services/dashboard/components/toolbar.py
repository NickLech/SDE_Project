import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from core import RADIUS


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def toolbar():
    return dmc.Paper(
        withBorder=True, radius=RADIUS, p="xs", w="fit-content", ml="auto",
        children=dmc.Group(gap="sm", children=[_rain_selector()]),
    )


def _rain_selector():
    return dmc.SegmentedControl(
        id="rain-mode", value="auto", radius=RADIUS,
        data=[
            {"value": "auto", "label": dmc.Group(
                gap=4, align="center", wrap="nowrap",
                children=[_icon("leaf"), dmc.Text("AUTO", size="xs", fw=600)])},
            {"value": "dry", "label": dmc.Center(_icon("sun"))},
            {"value": "rain", "label": dmc.Center(_icon("cloud-rain"))},
        ],
    )