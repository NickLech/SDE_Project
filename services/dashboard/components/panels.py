import dash_mantine_components as dmc
from dash import html

from components.zone_card import decision_row, weather_layers, zone_chart, zone_facts
from core import RADIUS, ZONES


def zone_modal():
    return dmc.Modal(
        id="zone-modal", opened=False, fullScreen=True, padding=0,
        children=html.Div(id="zone-modal-card", className="zone zone-modal", children=[
            *weather_layers(),
            dmc.Stack(gap="md", children=[
                dmc.Group(id="zone-modal-title", align="center", gap="sm"),
                dmc.Group(id="zone-modal-hero", justify="space-between", align="flex-end"),
                dmc.Grid(gap="lg", align="stretch", mt="xl", children=[
                    dmc.GridCol(span={"base": 12, "lg": 8},
                                children=zone_chart("zone-modal-chart", ZONES[0], 520)),
                    dmc.GridCol(span={"base": 6, "lg": 4}, children=_side_column()),
                ]),
            ]),
        ]),
    )


def _side_column():
    return dmc.Stack(gap="sm", children=[
        dmc.Group(id="zone-modal-decision", align="center", gap="xs", wrap="nowrap",
                  children=decision_row({}, big=True)),
        dmc.SimpleGrid(id="zone-modal-facts", cols=1, spacing="sm",
                       children=zone_facts(ZONES[0], {}, big=True)),
    ])