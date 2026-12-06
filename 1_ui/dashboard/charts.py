"""Field history as a picture, for the MCP tool get_history_chart (the Telegram assistant
sends it to the chat): a Plotly Express figure with the seaborn template, rendered to PNG by
Kaleido, which needs a Chrome (installed in the dashboard image).
"""
import pandas as pd
import plotly.express as px

from viewmodel import sample_times

WIDTH, HEIGHT, SCALE = 1000, 800, 2         # pixels (x SCALE): sharp on a phone
MIN_SPAN = {"Temperature (°C)": 4, "Humidity (% RH)": 10}     # narrowest air axes: a narrower one magnifies noise
PANELS = {"soil": "Soil moisture (%)", "threshold": "Soil moisture (%)",
          "temperature": "Temperature (°C)", "humidity": "Humidity (% RH)"}
NAMES = {"soil": "Soil (median)", "threshold": "Threshold", "temperature": "Temperature", "humidity": "Humidity"}


def _rows(history):
    """One row per sample time of the period: {} where nothing was recorded (a gap)."""
    recorded = {sample["at"]: sample for sample in history["samples"]}
    times = sample_times(history)
    return times, [recorded.get(f"{at:%Y-%m-%dT%H:%M:%S}", {}) for at in times]


def _runs(times, flags):
    """(start, end) of each run of true flags."""
    runs, start = [], None
    for at, flag in zip(times, flags):
        if flag and start is None:
            start = at
        elif not flag and start is not None:
            runs.append((start, at))
            start = None
    if start is not None:
        runs.append((start, times[-1]))
    return runs


def _span(values, minimum):
    """An axis range at least `minimum` wide around the values; None (Plotly's own) if they
    already spread that much."""
    values = [v for v in values if v is not None]
    if not values or max(values) - min(values) >= minimum:
        return None
    middle = (max(values) + min(values)) / 2
    return [middle - minimum / 2, middle + minimum / 2]


def history_figure(history, title):
    """Three panels over the same time axis: soil moisture with its threshold, air temperature,
    air humidity; irrigation and rain as shaded periods."""
    times, rows = _rows(history)
    data = pd.DataFrame([{"time": at, "panel": PANELS[key], "series": NAMES[key], "value": row.get(key)}
                         for at, row in zip(times, rows) for key in PANELS])
    fig = px.line(data, x="time", y="value", color="series", facet_row="panel", template="seaborn",
                  category_orders={"panel": list(dict.fromkeys(PANELS.values())), "series": list(NAMES.values())},
                  labels={"time": "", "value": "", "series": ""}, title=title,
                  width=WIDTH, height=HEIGHT)
    fig.update_traces(line_dash="dash", selector={"name": "Threshold"})
    fig.update_yaxes(matches=None)
    fig.for_each_annotation(lambda a: a.update(text=a.text.split("=")[-1]))     # "panel=Soil..." -> "Soil..."

    # facet rows are numbered from the bottom: 3 soil, 2 temperature, 1 humidity
    fig.update_yaxes(range=[0, 100], row=3, col=1)
    for row, panel in ((2, "Temperature (°C)"), (1, "Humidity (% RH)")):
        fig.update_yaxes(range=_span(data[data.panel == panel].value.dropna().tolist(), MIN_SPAN[panel]), row=row, col=1)
    for key, label, color, rows_ in (("sprinkler", "Irrigation", "royalblue", (3,)), ("rain", "Rain", "gray", (1, 2))):
        for i, (start, end) in enumerate(_runs(times, [row.get(key, False) for row in rows])):
            for row in rows_:
                fig.add_vrect(x0=start, x1=end, fillcolor=color, opacity=0.2, line_width=0, layer="below", row=row, col=1,
                              name=label, legendgroup=label, showlegend=i == 0 and row == rows_[0])
    if not any(rows):
        fig.add_annotation(text="No data recorded in this period", x=0.5, y=0.5, xref="paper", yref="paper",
                           showarrow=False)
    fig.add_annotation(text='<i>"Conversational Control of a Service Oriented IoT Field", PICO</i>', x=1, y=-0.09,
                       xref="paper", yref="paper", xanchor="right", yanchor="top", showarrow=False, font={"size": 11})
    fig.update_layout(title={"x": 0, "xref": "paper", "y": 0.97}, margin={"t": 130, "b": 110},
                      legend={"orientation": "h", "yanchor": "bottom", "y": 1.03, "xanchor": "right", "x": 1})
    return fig


def png(fig):
    return fig.to_image(format="png", width=WIDTH, height=HEIGHT, scale=SCALE)


LATEST_PERIODS = 10     # irrigation and rain periods listed in a summary (the most recent)


def duration(seconds):
    """Written as a person would: 20 s, 3 min, 1 h 5 min."""
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{minutes} min" if not hours else f"{hours} h {minutes} min" if minutes else f"{hours} h"


def summary(history):
    """A period in a few figures (for a chart's comment, or a question over a long period):
    soil, threshold, temperature, humidity {min, max, last}; watered and rained {times, total,
    latest: the last LATEST_PERIODS periods as [start, end, duration]}."""
    times, rows = _rows(history)

    def stats(key, digits=0):
        values = [row[key] for row in rows if row.get(key) is not None]
        rounded = lambda v: round(v, digits) if digits else round(v)
        return {"min": rounded(min(values)), "max": rounded(max(values)), "last": rounded(values[-1])} if values else None

    def runs(key):
        flags = [row.get(key, False) for row in rows]
        periods = _runs(times, flags)
        return {"times": len(periods), "total": duration(sum(flags) * history["sample_s"]),
                "latest": [[f"{start:%Y-%m-%dT%H:%M}", f"{end:%Y-%m-%dT%H:%M}", duration((end - start).total_seconds())]
                           for start, end in periods[-LATEST_PERIODS:]]}

    return {"recorded": sum(1 for row in rows if row), "soil": stats("soil"), "threshold": stats("threshold"),
            "temperature": stats("temperature", 1), "humidity": stats("humidity"),
            "watered": runs("sprinkler"), "rained": runs("rain")}
