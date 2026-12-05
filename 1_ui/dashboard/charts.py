"""Field history as a picture, for the MCP tool get_history_chart (the Telegram assistant
sends it to the chat). The same data and colours as the History window, whose charts are
drawn in the browser; this one is a Plotly figure rendered to PNG by Kaleido, which needs a
Chrome (installed in the dashboard image).

Styled like the dashboard's Mantine charts: white, a light dashed grid, muted labels, and
irrigation and rain as strips along the bottom of their panel.
"""
from plotly.subplots import make_subplots

from viewmodel import sample_times

# Mantine colours
BLUE, ORANGE, RED, CYAN = "#228be6", "#fd7e14", "#fa5252", "#15aabf"        # .6
STRIP_IRRIGATION, STRIP_RAIN = "#4dabf7", "#3bc9db"                         # blue.4, cyan.4
TEXT, MUTED, GRID = "#212529", "#868e96", "#e9ecef"
FONT = "Inter, DejaVu Sans, Arial, sans-serif"
WIDTH, HEIGHT, SCALE = 1000, 720, 2         # pixels (x SCALE): sharp on a phone
STRIP = 0.035                               # height of the irrigation and rain strips (share of the panel)
MIN_SPAN_C, MIN_SPAN_RH = 4, 10             # narrowest air axes (°C, % RH): a narrower one would magnify noise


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


def _strips(fig, times, flags, color, row, band=False):
    """A strip along the bottom of the panel for each period, over a faint band if `band`
    (for long periods like rain; short ones like irrigation would only add clutter)."""
    for start, end in _runs(times, flags):
        if band:
            fig.add_vrect(x0=start, x1=end, y0=0, y1=1, fillcolor=color, opacity=0.08, line_width=0, layer="below",
                          row=row, col=1)
        fig.add_vrect(x0=start, x1=end, y0=0, y1=STRIP, fillcolor=color, opacity=1, line_width=0, layer="above",
                      row=row, col=1)


def _span(values, minimum):
    """An axis range at least `minimum` wide around the values; None (Plotly's own) if they
    already spread that much."""
    values = [v for v in values if v is not None]
    if not values or max(values) - min(values) >= minimum:
        return None
    middle = (max(values) + min(values)) / 2
    return [middle - minimum / 2, middle + minimum / 2]


def history_figure(history, name, period):
    """Soil moisture (median, threshold, irrigation), then the air (temperature, humidity,
    rain), like the History window. `name` and `period` make the title."""
    times, rows = _rows(history)
    column = lambda key: [row.get(key) for row in rows]
    soil, threshold, temperature, humidity = (column(k) for k in ("soil", "threshold", "temperature", "humidity"))
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.13, row_heights=[0.56, 0.44],
                        specs=[[{}], [{"secondary_y": True}]])

    # soil: the line, the threshold dashed, the irrigation strips
    fig.add_scatter(x=times, y=soil, name="Soil (median)", line={"color": BLUE, "width": 2.5},
                    legend="legend", row=1, col=1)
    fig.add_scatter(x=times, y=threshold, name="Threshold", line={"color": ORANGE, "width": 1.5, "dash": "6px,4px"},
                    legend="legend", row=1, col=1)
    _strips(fig, times, column("sprinkler"), STRIP_IRRIGATION, 1)
    fig.add_scatter(x=[None], y=[None], mode="markers", name="Irrigation", legend="legend", row=1, col=1,
                    marker={"symbol": "square", "size": 10, "color": STRIP_IRRIGATION})

    # air: temperature (left axis) and humidity (right axis), the rain strips
    fig.add_scatter(x=times, y=temperature, name="Temperature", line={"color": RED, "width": 2, "shape": "spline"},
                    legend="legend2", row=2, col=1)
    fig.add_scatter(x=times, y=humidity, name="Humidity", line={"color": CYAN, "width": 2, "shape": "spline"},
                    legend="legend2", row=2, col=1, secondary_y=True)
    _strips(fig, times, column("rain"), STRIP_RAIN, 2, band=True)
    fig.add_scatter(x=[None], y=[None], mode="markers", name="Rain", legend="legend2", row=2, col=1,
                    marker={"symbol": "square", "size": 10, "color": STRIP_RAIN})

    # panel titles, left; the legends, right, on the same line
    top1, top2 = fig.layout.yaxis.domain[1], fig.layout.yaxis2.domain[1]
    for text, y in (("Soil moisture", top1), ("Air", top2)):
        fig.add_annotation(text=f"<b>{text}</b>", x=0, y=y, xref="paper", yref="paper", xanchor="left",
                           yanchor="bottom", yshift=10, showarrow=False, font={"size": 15, "color": TEXT})
    legend = {"orientation": "h", "xanchor": "right", "x": 1, "yanchor": "bottom", "bgcolor": "rgba(0,0,0,0)",
              "font": {"size": 12, "color": MUTED}, "itemsizing": "constant"}
    fig.update_layout(legend={**legend, "y": top1 + 0.008}, legend2={**legend, "y": top2 + 0.008})

    # axes: muted labels, a light dashed grid on the left axes only
    multi_day = bool(times) and times[0].date() != times[-1].date()
    fig.update_xaxes(showgrid=False, showline=False, zeroline=False, ticks="", tickfont={"color": MUTED, "size": 12},
                     tickformat="%a %H:%M" if multi_day else "%H:%M", range=[times[0], times[-1]] if times else None)
    fig.update_yaxes(gridcolor=GRID, griddash="dash", showline=False, zeroline=False, ticks="",
                     tickfont={"color": MUTED, "size": 12})
    fig.update_yaxes(range=[0, 100], dtick=25, ticksuffix="%", row=1, col=1)
    fig.update_yaxes(ticksuffix=" °C", tickformat=".1~f", nticks=5, range=_span(temperature, MIN_SPAN_C),
                     row=2, col=1, secondary_y=False)
    fig.update_yaxes(ticksuffix="%", tickformat=".1~f", tickmode="auto", nticks=8, range=_span(humidity, MIN_SPAN_RH),
                     showgrid=False, row=2, col=1, secondary_y=True)
    if not any(rows):
        fig.add_annotation(text="No data recorded in this period", x=0.5, y=0.5, xref="paper", yref="paper",
                           showarrow=False, font={"size": 16, "color": MUTED})

    fig.update_layout(
        width=WIDTH, height=HEIGHT, paper_bgcolor="white", plot_bgcolor="white", showlegend=True,
        font={"family": FONT, "size": 13, "color": TEXT}, margin={"l": 64, "r": 56, "t": 132, "b": 48},
        title={"text": f"<b>{name}</b>", "x": 0.012, "xanchor": "left", "y": 0.965, "font": {"size": 22, "color": TEXT},
               "subtitle": {"text": period, "font": {"size": 14, "color": MUTED}}})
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
