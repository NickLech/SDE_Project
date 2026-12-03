import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from core import RADIUS


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def toolbar():
    return dmc.Paper(
        withBorder=True, radius=RADIUS, p="xs", w="fit-content", ml="auto",
        children=dmc.Group(gap="sm", children=[_weather_badge(), _city_search(), _rain_selector()]),
    )


def _city_search():
    return dmc.Group(gap=4, wrap="nowrap", children=[
        dmc.TextInput(id="weather-city", placeholder="City", size="xs", radius=RADIUS, w=130,
                      inputProps={"maxLength": 100}, leftSection=_icon("map-pin", 14)),
        dmc.Tooltip(
            label="Change weather city",
            children=dmc.ActionIcon(_icon("search", 16), id="weather-city-btn",
                                    variant="default", radius=RADIUS, size="md"),
        ),
    ])


def _weather_badge():
    # Filled by the refresh callback.
    return dmc.Group(id="weather-badge", gap="xs", wrap="nowrap", children=weather_badge(None))


def weather_badge(weather):
    """Weather shown in the toolbar: temperature, place, conditions and, if any, an error."""
    if not weather:
        return [dmc.Badge("weather n/a", color="gray", variant="light", size="lg")]
    parts = [weather.get("location"), weather.get("description"),
             None if weather.get("humidity") is None else f"{weather['humidity']:.0f}% RH",
             None if weather.get("wind_speed") is None else f"{weather['wind_speed']:.1f} m/s"]
    temp = weather.get("temperature")
    raining = weather.get("raining")
    badges = [dmc.Badge(
        dmc.Group(gap=6, wrap="nowrap", align="center", children=[
            _icon("cloud-rain" if raining else "cloud", 16),
            dmc.Text("--" if temp is None else f"{temp:.1f} °C", size="md", fw=700),
            dmc.Text(" · ".join(p for p in parts if p), size="xs", c="dimmed"),
        ]),
        color="cyan" if raining else "blue", variant="light", size="xl",
    )]
    if weather.get("error"):
        badges.append(dmc.Badge(weather["error"], color="red", variant="light", size="lg"))
    return badges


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