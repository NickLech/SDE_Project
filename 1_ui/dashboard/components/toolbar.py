import dash_mantine_components as dmc
from dash import dcc
from dash_iconify import DashIconify

from core import RADIUS


def _icon(name, size=18):
    return DashIconify(icon=f"tabler:{name}", width=size)


def toolbar():
    return dmc.Paper(
        withBorder=True, radius=RADIUS, p="xs", w="fit-content", ml="auto",
        children=dmc.Group(gap="sm", children=[_weather_badge(), _rain_selector()]),
    )


def _weather_badge():
    # Filled by the refresh_weather callback.
    return dmc.Group(id="weather-badge", gap=6, align="center", wrap="nowrap", px="xs",
                     children=weather_badge(None))


def weather_badge(weather):
    """Content of the weather badge: icon, temperature, description, humidity and wind."""
    if not weather:
        return [_icon("cloud-off"), dmc.Text("Weather n/a", size="sm", c="dimmed")]
    icon = "cloud-rain" if weather.get("raining") else "cloud"
    temp = weather.get("temperature")
    parts = [weather.get("description"),
             None if weather.get("humidity") is None else f"{weather['humidity']:.0f}% RH",
             None if weather.get("wind_speed") is None else f"{weather['wind_speed']:.1f} m/s"]
    return [
        _icon(icon),
        dmc.Text("--" if temp is None else f"{temp:.1f} °C", size="sm", fw=600),
        dmc.Text(" · ".join(p for p in parts if p), size="xs", c="dimmed"),
    ]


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