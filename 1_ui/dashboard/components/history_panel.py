"""Field history modal: for one zone from a start (empty: 6 hours before the end) to an end
time (empty: now, kept up to date), the soil moisture (with the threshold and the irrigations shaded)
and the air (with the rain shaded). Data comes from mcp_tools.field_history(): every sample, while
the assistant's get_field_history gives a summary and a few samples; callbacks are in gui_callbacks.py."""
import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from components.schedule_panel import ABOVE_MODAL
from core import RADIUS, ZONES

DATE_TIME = {"radius": RADIUS, "firstDayOfWeek": 1, "valueFormat": "ddd D MMM YYYY, HH:mm", "w": 230,
             "clearable": True, "popoverProps": ABOVE_MODAL}


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def history_button():
    """In the toolbar, next to Schedule."""
    return dmc.Button("History", id="history-open", variant="filled", color="indigo", radius=RADIUS,
                      size="compact-md", leftSection=_icon("chart-line"))


def history_modal():
    """The period picker, then the two charts, full width."""
    return dmc.Modal(
        id="history-modal", opened=False, size=1280, radius=RADIUS, padding="lg",
        title=dmc.Group(gap="sm", children=[_icon("chart-line", 22), dmc.Text("Field history", fw=700, size="lg")]),
        children=dmc.Stack(gap="md", children=[
            dcc.Interval(id="history-tick", interval=10_000),      # the field is recorded every 10 s
            dmc.Group(align="flex-end", children=[
                dmc.Select(id="history-zone", label="Zone", value=ZONES[0], allowDeselect=False, w=240,
                           radius=RADIUS, comboboxProps=ABOVE_MODAL,
                           data=[{"value": zone, "label": zone} for zone in ZONES]),     # named on open
                dmc.DateTimePicker(id="history-start", label="From", placeholder="6 hours before", **DATE_TIME),
                dmc.DateTimePicker(id="history-end", label="Until", placeholder="Now", **DATE_TIME),
            ]),
            dmc.Alert(id="history-alert", color="red", variant="light", radius=RADIUS, hide=True),
            dmc.Stack(gap="xs", children=[
                _chart_title("Soil moisture", "Irrigation", "blue"),
                dmc.CompositeChart(
                    id="history-soil", h=280, data=[], dataKey="t", unit="%", referenceAreas=[],
                    series=[{"name": "soil", "label": "Soil (median)", "color": "blue.6", "type": "area"},
                            {"name": "threshold", "label": "Threshold", "color": "orange.6", "type": "line"}],
                    withDots=False, withLegend=True, gridAxis="y", yAxisProps={"domain": [0, 100]},
                    connectNulls=False,       # a gap where nothing was recorded (system off)
                    composedChartProps={"syncId": "history"},     # one hover line on both charts
                    xAxisProps={"minTickGap": 40},
                    areaProps={"strokeWidth": 2, "isAnimationActive": False},
                    lineProps={"strokeWidth": 2, "strokeDasharray": "6 4", "isAnimationActive": False},
                ),
                dmc.Space(h="xs"),
                _chart_title("Air", "Rain", "cyan"),
                dmc.LineChart(
                    id="history-air", h=220, data=[], dataKey="t", referenceAreas=[],
                    series=[{"name": "temperature", "label": "Temperature (°C)", "color": "red.6"},
                            {"name": "humidity", "label": "Humidity (% RH)", "color": "cyan.6", "yAxisId": "right"}],
                    withRightYAxis=True, withDots=False, withLegend=True, gridAxis="y", connectNulls=False,
                    lineChartProps={"syncId": "history"},
                    xAxisProps={"minTickGap": 40}, lineProps={"isAnimationActive": False},
                ),
            ]),
        ]),
    )


def _chart_title(title, shaded, color):
    """Title of a chart, with a badge in the colour of its shaded areas."""
    return dmc.Group(justify="space-between", children=[
        dmc.Text(title, fw=700, size="sm"), dmc.Badge(shaded, color=color, variant="light", size="sm")])
