"""
GAIA 2.0 — Flood Impact Dashboard (redesign)
=============================================
Dark, WSF-inspired interface.

View hierarchy:
  - Aggregated (canton choropleths)
      - Bivariate  : 3x3 tercile choropleth — impact (X) x socioeconomic (Y)
      - Univariate : single-metric choropleth
  - Disaggregated (population point cloud with RWI filtering)

Uses the MapLibre-based `Choroplethmap` / `Scattermap` traces (plotly >= 5.24)
with the CARTO dark-matter basemap.
"""

import json
import math
import os
import warnings
from pathlib import Path

import dash
import dash_bootstrap_components as dbc
import geopandas as gpd
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import Input, Output, State, dcc, html

# ---------------------------------------------------------------------------
# Data loading (module-level — runs once at startup)
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.environ.get("GAIA_DATA_DIR", Path(__file__).parent.parent / "outputs"))
GPKG_PATH = DATA_DIR / "adm2_flood_results.gpkg"
POINTS_PATH = DATA_DIR / "population_points_flood.csv"

gdf = gpd.read_file(GPKG_PATH)
with np.errstate(divide="ignore", invalid="ignore"):
    gdf["pct_affected"] = np.where(
        gdf["pop_tot"] > 0, gdf["epop_ave"] / gdf["pop_tot"] * 100, np.nan
    )

HAS_POVERTY = "epop_poverty" in gdf.columns
HAS_RWI_AVE = "rwi_ave" in gdf.columns

_GPKG_COLS_NEEDED = [
    "GID_2", "NAME_1", "NAME_2", "pop_tot", "epop_ave", "pct_affected",
    "POVERTY_RA", "epop_poverty", "rwi_ave",
    "geometry",
]
gdf = gdf[[c for c in _GPKG_COLS_NEEDED if c in gdf.columns]]

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    gdf["centroid_lat"] = gdf.geometry.centroid.y
    gdf["centroid_lon"] = gdf.geometry.centroid.x

gdf["geometry"] = gdf["geometry"].simplify(tolerance=0.001, preserve_topology=True)
GEOJSON = json.loads(gdf.to_json())
gdf = gdf.drop(columns=["geometry"])

df_pts = pd.read_csv(
    POINTS_PATH,
    dtype={
        "longitude":  "float32",
        "latitude":   "float32",
        "population": "float32",
        "rwi":        "float32",
        "epop_ave":   "float32",
    },
)

RWI_MIN = math.floor(df_pts["rwi"].min())
RWI_MAX = math.ceil(df_pts["rwi"].max())
RWI_PERCENTILES = {p: float(np.percentile(df_pts["rwi"], p)) for p in [5, 10, 25, 50, 75, 95]}

# ---------------------------------------------------------------------------
# Theme constants (WSF-inspired)
# ---------------------------------------------------------------------------

BG = "#171A1F"           # panel / page background
FG = "#FFFFFF"           # primary text
FG_MUTED = "#9AA0A9"     # secondary text
NODATA_COLOR = "#3A3F46" # cantons without data
ACCENT = "#64ACBE"

MAP_STYLE = "carto-darkmatter"
MAP_CENTER = {"lat": -1.83, "lon": -78.18}
MAP_ZOOM = 6

FONT_STACK = "'Space Grotesk', 'Segoe UI', system-ui, sans-serif"

# WSF's default tracker palette: black → dark red → red → orange → yellow
WSF_HOT = [
    [0.00, "#0a0000"],
    [0.20, "#660000"],
    [0.45, "#cc1a00"],
    [0.70, "#f07d00"],
    [1.00, "#ffd400"],
]

COLORSCALES = ["WSF Hot", "Inferno", "Magma", "Viridis", "Cividis", "Turbo"]
CUSTOM_SCALES = {"WSF Hot": WSF_HOT}


def _resolve_scale(name):
    """Map a colorscale dropdown value to a plotly-compatible colorscale."""
    return CUSTOM_SCALES.get(name, name)


# ---------------------------------------------------------------------------
# Bivariate configuration
# ---------------------------------------------------------------------------

# 3x3 palettes, listed as index = 3*y_class + x_class
# (x = impact, left→right = low→high; y = socioeconomic, bottom→top = low→high)
BIV_PALETTES = {
    "Blue / Pink": [
        "#e8e8e8", "#dfb0d6", "#be64ac",
        "#ace4e4", "#a5add3", "#8c62aa",
        "#5ac8c8", "#5698b9", "#3b4994",
    ],
    "Teal / Red": [
        "#e8e8e8", "#e4acac", "#c85a5a",
        "#b0d5df", "#ad9ea5", "#985356",
        "#64acbe", "#627f8c", "#574249",
    ],
    "Purple / Gold": [
        "#e8e8e8", "#e4d9ac", "#c8b35a",
        "#cbb8d7", "#c8ada0", "#af8e53",
        "#9972af", "#976b82", "#804d36",
    ],
}

BIV_X_OPTIONS = [
    {"label": "% affected / year", "value": "pct_affected"},
    {"label": "Avg. affected population (AAP)", "value": "epop_ave"},
]
if HAS_POVERTY:
    BIV_X_OPTIONS.append({"label": "AAP in poverty", "value": "epop_poverty"})

BIV_Y_OPTIONS = []
if HAS_POVERTY:
    BIV_Y_OPTIONS.append({"label": "Poverty rate (%)", "value": "POVERTY_RA"})
if HAS_RWI_AVE:
    BIV_Y_OPTIONS.append({"label": "Mean Relative Wealth Index", "value": "rwi_ave"})

HAS_BIVARIATE = len(BIV_Y_OPTIONS) > 0

VAR_LABELS = {
    "pct_affected": "% affected / yr",
    "epop_ave": "AAP",
    "epop_poverty": "AAP in poverty",
    "POVERTY_RA": "Poverty rate",
    "rwi_ave": "Mean RWI",
    "pop_tot": "Total population",
}

VIEWPORT_CONFIG = {
    "pop_tot":      {"col": "pop_tot",      "label": "people\nin viewport"},
    "epop_ave":     {"col": "epop_ave",     "label": "people affected/year\nin viewport"},
    "pct_affected": {"col": None,           "label": None},
    "epop_poverty": {"col": "epop_poverty", "label": "people in poverty\naffected/year\nin viewport"},
}

DETAIL_LABELS = {
    "NAME_2": "Cantón",
    "NAME_1": "Province",
    "pop_tot": "Total population",
    "epop_ave": "Avg. affected population (AAP)",
    "pct_affected": "% affected / year",
    "POVERTY_RA": "Poverty rate (%)",
    "epop_poverty": "AAP in poverty",
    "rwi_ave": "Mean RWI",
}


def _tercile_class(series: pd.Series) -> pd.Series:
    """Classify a series into terciles (0, 1, 2) using percentile ranks.

    Rank-based classification is robust to ties/degenerate distributions.
    NaN values return NaN (rendered as "no data").
    """
    ranks = series.rank(pct=True)
    classes = np.minimum((ranks * 3).apply(np.ceil) - 1, 2)
    return classes.clip(lower=0)


def _discrete_colorscale(colors: list) -> list:
    """Build a piecewise-constant plotly colorscale from a list of colors."""
    n = len(colors)
    scale = []
    for i, c in enumerate(colors):
        scale.append([i / n, c])
        scale.append([(i + 1) / n, c])
    return scale


# ---------------------------------------------------------------------------
# Pre-built RWI histogram figure (static — no callback needed)
# ---------------------------------------------------------------------------

def _build_rwi_histogram():
    counts, bin_edges = np.histogram(df_pts["rwi"], bins=40)
    bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2
    bar_width = bin_edges[1] - bin_edges[0]

    shapes = []
    annotations = []
    label_map = {5: "P5", 10: "P10", 25: "P25", 50: "P50", 75: "P75"}
    for p, label in label_map.items():
        x_val = RWI_PERCENTILES[p]
        shapes.append(
            dict(type="line", x0=x_val, x1=x_val, y0=0, y1=1,
                 yref="paper", line=dict(color=FG_MUTED, width=1, dash="dot"))
        )
        annotations.append(
            dict(x=x_val, y=1, yref="paper", text=label, showarrow=False,
                 font=dict(size=9, color=FG_MUTED), xanchor="center", yanchor="bottom")
        )

    fig = go.Figure(
        go.Bar(x=bin_centers, y=counts, width=bar_width,
               marker_color=ACCENT, marker_line_width=0)
    )
    fig.update_layout(
        height=120,
        margin=dict(l=0, r=0, t=0, b=0),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(showticklabels=False, showgrid=False, zeroline=False),
        yaxis=dict(showticklabels=False, showgrid=False, zeroline=False),
        shapes=shapes,
        annotations=annotations,
    )
    return fig


RWI_HISTOGRAM_FIG = _build_rwi_histogram()

RWI_SLIDER_MARKS = {
    round(RWI_PERCENTILES[p], 2): f"P{p}"
    for p in [5, 25, 50, 75, 95]
}

# ---------------------------------------------------------------------------
# App initialisation
# ---------------------------------------------------------------------------

app = dash.Dash(
    __name__,
    title="GAIA — Flood Impact Platform",
    external_stylesheets=[
        dbc.themes.DARKLY,
        "https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&display=swap",
    ],
    suppress_callback_exceptions=True,
)
server = app.server

DEFAULT_VIEW = "aggregated"
DEFAULT_MODE = "bivariate" if HAS_BIVARIATE else "univariate"

# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------

def _wsf_toggle(component_id, options, value):
    """RadioItems styled as WSF-like underlined text toggles."""
    return dbc.RadioItems(
        id=component_id,
        options=options,
        value=value,
        inline=True,
        className="wsf-toggle",
        inputClassName="wsf-toggle-input",
        labelClassName="wsf-toggle-label",
        labelCheckedClassName="wsf-toggle-label-checked",
    )


def _left_panel():
    return html.Div(
        id="left-panel",
        className="left-panel",
        children=[
            html.H1("GAIA 2.0", className="panel-title"),
            html.P(
                "Annual average impact of floods on people, weighted by "
                "socioeconomic characteristics. Pilot: Ecuador.",
                className="panel-description",
            ),
            html.Hr(className="panel-divider"),

            html.Div("View", className="panel-section-title"),
            _wsf_toggle(
                "view-toggle",
                [
                    {"label": "Aggregated", "value": "aggregated"},
                    {"label": "Disaggregated", "value": "disaggregated"},
                ],
                DEFAULT_VIEW,
            ),

            # Aggregated mode selector (bivariate / univariate)
            html.Div(
                id="mode-section",
                children=[
                    html.Div("Mode", className="panel-section-title"),
                    _wsf_toggle(
                        "agg-mode-toggle",
                        [
                            {"label": "Bivariate", "value": "bivariate",
                             "disabled": not HAS_BIVARIATE},
                            {"label": "Univariate", "value": "univariate"},
                        ],
                        DEFAULT_MODE,
                    ),
                ],
            ),

            # Bivariate controls
            html.Div(
                id="bivariate-container",
                style={} if DEFAULT_MODE == "bivariate" else {"display": "none"},
                children=[
                    html.Hr(className="panel-divider"),
                    html.Div("Impact (x-axis)", className="panel-section-title"),
                    dcc.Dropdown(
                        id="biv-x-dropdown",
                        options=BIV_X_OPTIONS,
                        value=BIV_X_OPTIONS[0]["value"],
                        clearable=False,
                        className="wsf-dropdown",
                    ),
                    html.Div("Socioeconomic (y-axis)", className="panel-section-title"),
                    dcc.Dropdown(
                        id="biv-y-dropdown",
                        options=BIV_Y_OPTIONS,
                        value=BIV_Y_OPTIONS[0]["value"] if HAS_BIVARIATE else None,
                        clearable=False,
                        className="wsf-dropdown",
                    ),
                    html.Div("Palette", className="panel-section-title"),
                    _wsf_toggle(
                        "biv-palette-toggle",
                        [{"label": k, "value": k} for k in BIV_PALETTES],
                        list(BIV_PALETTES)[0],
                    ),
                    dbc.FormText(
                        "Cantons are classified into terciles on each axis "
                        "(3 × 3 = 9 classes).",
                        className="panel-footnote",
                    ),
                ],
            ),

            # Univariate (metric) controls
            html.Div(
                id="metric-selector-container",
                style={"display": "none"} if DEFAULT_MODE == "bivariate" else {},
                children=[
                    html.Hr(className="panel-divider"),
                    html.Div("Metric", className="panel-section-title"),
                    dbc.RadioItems(
                        id="metric-selector",
                        options=[
                            {"label": "Total population",    "value": "pop_tot"},
                            {"label": "Affected population", "value": "epop_ave"},
                            {"label": "% Affected",          "value": "pct_affected"},
                            {"label": "Affected in poverty", "value": "epop_poverty",
                             "disabled": not HAS_POVERTY},
                        ],
                        value="epop_ave",
                        inline=False,
                        className="wsf-radio",
                    ),
                    dbc.FormText(
                        "Poverty data not available for this dataset",
                        className="panel-footnote",
                        style={"display": "none" if HAS_POVERTY else "block"},
                    ),
                ],
            ),

            # Color scale — univariate and disaggregated views
            html.Div(
                id="colorscale-section",
                style={"display": "none"} if DEFAULT_MODE == "bivariate" else {},
                children=[
                    html.Div("Color Scale", className="panel-section-title"),
                    dcc.Dropdown(
                        id="color-dropdown",
                        options=[{"label": cs, "value": cs} for cs in COLORSCALES],
                        value="WSF Hot",
                        clearable=False,
                        className="wsf-dropdown",
                    ),
                ],
            ),

            # RWI section — disaggregated view only
            html.Div(
                id="rwi-section",
                style={"display": "none"},
                children=[
                    html.Hr(className="panel-divider"),
                    html.Div("RWI Filter", className="panel-section-title"),
                    dcc.Graph(
                        id="rwi-histogram",
                        figure=RWI_HISTOGRAM_FIG,
                        config={"displayModeBar": False},
                        style={"height": "120px"},
                    ),
                    dcc.RangeSlider(
                        id="rwi-slider",
                        min=RWI_MIN,
                        max=RWI_MAX,
                        step=0.05,
                        value=[RWI_MIN, RWI_MAX],
                        marks=RWI_SLIDER_MARKS,
                        tooltip={"placement": "bottom", "always_visible": False},
                    ),
                ],
            ),
        ],
    )


def _map_section():
    return html.Div(
        className="map-container",
        children=[
            dcc.Graph(
                id="main-map",
                config={"scrollZoom": True, "displayModeBar": False, "responsive": True},
                style={"height": "calc(100vh - 60px)"},
            ),
            html.Button(
                "◀",
                id="panel-toggle-btn",
                className="panel-collapse-btn",
                title="Hide / show control panel",
            ),
            html.Div(
                id="viewport-counter",
                className="viewport-counter",
                children=[
                    html.Div("—", className="viewport-counter-value"),
                    html.Div("people", className="viewport-counter-label"),
                    html.Div("affected/year", className="viewport-counter-label"),
                    html.Div("in viewport", className="viewport-counter-label"),
                ],
            ),
            html.Div(id="biv-legend-container", className="biv-legend-container"),
        ],
    )


def _bivariate_legend(x_var, y_var, palette_name):
    """3x3 bivariate legend rendered as a CSS grid (top row = high Y)."""
    colors = BIV_PALETTES[palette_name]
    cells = []
    for y in (2, 1, 0):          # top row first
        for x in (0, 1, 2):
            cells.append(
                html.Div(
                    className="biv-legend-cell",
                    style={"backgroundColor": colors[3 * y + x]},
                )
            )
    return html.Div(
        className="biv-legend",
        children=[
            html.Div(
                className="biv-legend-y-label",
                children=f"{VAR_LABELS.get(y_var, y_var)} →",
            ),
            html.Div(
                className="biv-legend-body",
                children=[
                    html.Div(className="biv-legend-grid", children=cells),
                    html.Div(
                        className="biv-legend-x-label",
                        children=f"{VAR_LABELS.get(x_var, x_var)} →",
                    ),
                    html.Div(
                        className="biv-legend-nodata",
                        children=[
                            html.Span(className="biv-legend-nodata-chip"),
                            html.Span("no data"),
                        ],
                    ),
                ],
            ),
        ],
    )


def _detail_panel():
    return dbc.Collapse(
        id="detail-collapse",
        is_open=False,
        children=dbc.Card(
            className="detail-panel",
            children=dbc.CardBody([
                dbc.Row([
                    dbc.Col(html.H6("Canton Detail", className="mb-0 detail-title"), width="auto"),
                    dbc.Col(
                        dbc.Button("Close", id="close-detail-btn", color="secondary",
                                   size="sm", className="float-end"),
                        className="text-end",
                    ),
                ], align="center", className="mb-3"),
                html.Div(id="detail-table"),
            ]),
        ),
    )


# ---------------------------------------------------------------------------
# App layout
# ---------------------------------------------------------------------------

app.layout = dbc.Container(
    fluid=True,
    style={"padding": 0},
    children=[
        # Header
        html.Div(
            className="header-bar",
            children=[
                html.Span("GAIA", className="header-wordmark"),
                html.Span("2.0", className="header-version"),
                html.Span("Flood Impact — Ecuador", className="header-subtitle"),
            ],
        ),

        # Body: left panel + map side by side
        html.Div(
            style={"display": "flex", "height": "calc(100vh - 60px)", "overflow": "hidden"},
            children=[_left_panel(), _map_section()],
        ),

        # Detail panel below
        _detail_panel(),
    ],
)

# ---------------------------------------------------------------------------
# Callback 1 — toggle left-panel section visibility
# ---------------------------------------------------------------------------

@app.callback(
    Output("mode-section", "style"),
    Output("bivariate-container", "style"),
    Output("metric-selector-container", "style"),
    Output("colorscale-section", "style"),
    Output("rwi-section", "style"),
    Input("view-toggle", "value"),
    Input("agg-mode-toggle", "value"),
    prevent_initial_call=True,
)
def toggle_panel_sections(view, mode):
    hidden = {"display": "none"}
    shown = {}
    if view == "aggregated":
        if mode == "bivariate" and HAS_BIVARIATE:
            return shown, shown, hidden, hidden, hidden
        return shown, hidden, shown, shown, hidden
    # disaggregated
    return hidden, hidden, hidden, shown, shown


# ---------------------------------------------------------------------------
# Callback 2 — collapse / expand the left panel
# ---------------------------------------------------------------------------

@app.callback(
    Output("left-panel", "className"),
    Output("panel-toggle-btn", "children"),
    Input("panel-toggle-btn", "n_clicks"),
    prevent_initial_call=True,
)
def toggle_left_panel(n_clicks):
    collapsed = bool(n_clicks) and n_clicks % 2 == 1
    if collapsed:
        return "left-panel collapsed", "▶"
    return "left-panel", "◀"


# ---------------------------------------------------------------------------
# Callback 3 — update map figure + bivariate legend
# ---------------------------------------------------------------------------

def _base_layout():
    return go.Layout(
        uirevision="constant",
        margin=dict(l=0, r=0, t=0, b=0),
        map=dict(style=MAP_STYLE, center=MAP_CENTER, zoom=MAP_ZOOM),
        paper_bgcolor=BG,
        font=dict(family=FONT_STACK, color=FG),
        hoverlabel=dict(
            bgcolor="#22262D",
            bordercolor="#3A3F46",
            font=dict(family=FONT_STACK, color=FG, size=12),
        ),
    )


def _nodata_trace(mask=None):
    """Dark-gray base layer for cantons excluded from the active classification."""
    sub = gdf if mask is None else gdf[mask]
    return go.Choroplethmap(
        geojson=GEOJSON,
        featureidkey="properties.GID_2",
        locations=sub["GID_2"],
        z=np.zeros(len(sub)),
        colorscale=[[0, NODATA_COLOR], [1, NODATA_COLOR]],
        showscale=False,
        marker_opacity=0.85,
        marker_line_width=0.5,
        marker_line_color=BG,
        hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]}<br>no data<extra></extra>",
        customdata=sub[["NAME_2", "NAME_1"]].values,
    )


@app.callback(
    Output("main-map", "figure"),
    Output("biv-legend-container", "children"),
    Input("view-toggle", "value"),
    Input("agg-mode-toggle", "value"),
    Input("biv-x-dropdown", "value"),
    Input("biv-y-dropdown", "value"),
    Input("biv-palette-toggle", "value"),
    Input("metric-selector", "value"),
    Input("color-dropdown", "value"),
    Input("rwi-slider", "value"),
    prevent_initial_call=False,
)
def update_map(view, mode, biv_x, biv_y, biv_palette, metric, colorscale, rwi_range):
    layout = _base_layout()
    legend = []
    scale = _resolve_scale(colorscale)

    if view == "aggregated" and mode == "bivariate" and HAS_BIVARIATE:
        x_cls = _tercile_class(gdf[biv_x])
        y_cls = _tercile_class(gdf[biv_y])
        biv_class = 3 * y_cls + x_cls
        valid = biv_class.notna()

        colors = BIV_PALETTES[biv_palette]
        sub = gdf[valid]
        hover = (
            "<b>%{customdata[0]}</b><br>"
            "%{customdata[1]}<br>"
            f"{VAR_LABELS.get(biv_x, biv_x)}: %{{customdata[2]:,.2f}}<br>"
            f"{VAR_LABELS.get(biv_y, biv_y)}: %{{customdata[3]:,.2f}}"
            "<extra></extra>"
        )
        traces = []
        if (~valid).any():
            traces.append(_nodata_trace(~valid))
        traces.append(
            go.Choroplethmap(
                geojson=GEOJSON,
                featureidkey="properties.GID_2",
                locations=sub["GID_2"],
                z=biv_class[valid],
                zmin=-0.5,
                zmax=8.5,
                colorscale=_discrete_colorscale(colors),
                showscale=False,
                marker_opacity=0.85,
                marker_line_width=0.5,
                marker_line_color=BG,
                hovertemplate=hover,
                customdata=sub[["NAME_2", "NAME_1", biv_x, biv_y]].values,
            )
        )
        legend = _bivariate_legend(biv_x, biv_y, biv_palette)
        return go.Figure(data=traces, layout=layout), legend

    if view == "aggregated":
        if metric == "epop_poverty" and not HAS_POVERTY:
            metric = "epop_ave"
        hover = (
            "<b>%{customdata[0]}</b><br>"
            "%{customdata[1]}<br>"
            "Total pop: %{customdata[2]:,.0f}<br>"
            "Affected: %{customdata[3]:,.0f}<br>"
            "% Affected: %{customdata[4]:.2f}%<br>"
        )
        customdata_cols = ["NAME_2", "NAME_1", "pop_tot", "epop_ave", "pct_affected"]
        if HAS_POVERTY:
            hover += "In poverty: %{customdata[5]:,.0f}<br>"
            customdata_cols.append("epop_poverty")
        hover += "<extra></extra>"
        trace = go.Choroplethmap(
            geojson=GEOJSON,
            featureidkey="properties.GID_2",
            locations=gdf["GID_2"],
            z=gdf[metric],
            colorscale=scale,
            marker_opacity=0.8,
            marker_line_width=0.5,
            marker_line_color=BG,
            hovertemplate=hover,
            customdata=gdf[customdata_cols].values,
            colorbar=dict(
                thickness=12, len=0.4, x=0.99, xanchor="right",
                bgcolor="rgba(23,26,31,0.8)",
                tickfont=dict(color=FG_MUTED, size=10),
                outlinewidth=0,
            ),
        )
        return go.Figure(data=[trace], layout=layout), legend

    # Disaggregated (points)
    rwi_min, rwi_max = rwi_range
    mask = (df_pts["rwi"] >= rwi_min) & (df_pts["rwi"] <= rwi_max)
    pts = df_pts[mask]
    hover = (
        "Avg. affected: %{customdata[0]:.2f}<br>"
        "RWI: %{customdata[1]:.3f}<br>"
        "Population: %{customdata[2]:.2f}"
        "<extra></extra>"
    )
    trace = go.Scattermap(
        lat=pts["latitude"],
        lon=pts["longitude"],
        mode="markers",
        marker=dict(
            size=4,
            opacity=0.6,
            color=pts["epop_ave"],
            colorscale=scale,
            showscale=True,
            colorbar=dict(
                thickness=12, len=0.4, x=0.99, xanchor="right",
                bgcolor="rgba(23,26,31,0.8)",
                tickfont=dict(color=FG_MUTED, size=10),
                outlinewidth=0,
            ),
        ),
        hovertemplate=hover,
        customdata=pts[["epop_ave", "rwi", "population"]].values,
    )
    return go.Figure(data=[trace], layout=layout), legend


# ---------------------------------------------------------------------------
# Callback 4 — viewport counter
# ---------------------------------------------------------------------------

@app.callback(
    Output("viewport-counter", "children"),
    Input("main-map", "relayoutData"),
    Input("view-toggle", "value"),
    Input("agg-mode-toggle", "value"),
    Input("metric-selector", "value"),
    Input("rwi-slider", "value"),
    prevent_initial_call=True,
)
def update_viewport_counter(relayout_data, view, mode, selected_metric, rwi_range):
    if view == "aggregated" and mode == "bivariate":
        cfg = VIEWPORT_CONFIG["epop_ave"]
    elif view == "aggregated":
        cfg = VIEWPORT_CONFIG.get(selected_metric, VIEWPORT_CONFIG["epop_ave"])
        if cfg["col"] is None or cfg["col"] not in gdf.columns:
            return [html.Div("—", className="viewport-counter-value muted")]
    else:
        cfg = VIEWPORT_CONFIG["epop_ave"]

    total = None
    derived = None
    if relayout_data:
        # MapLibre traces report "map._derived"; legacy mapbox used "mapbox._derived"
        derived = relayout_data.get("map._derived") or relayout_data.get("mapbox._derived")

    if derived:
        coords = derived["coordinates"]
        lon_min = min(c[0] for c in coords)
        lon_max = max(c[0] for c in coords)
        lat_min = min(c[1] for c in coords)
        lat_max = max(c[1] for c in coords)

        if view == "aggregated":
            mask = (
                (gdf["centroid_lon"] >= lon_min) & (gdf["centroid_lon"] <= lon_max) &
                (gdf["centroid_lat"] >= lat_min) & (gdf["centroid_lat"] <= lat_max)
            )
            total = gdf.loc[mask, cfg["col"]].sum()
        else:
            rwi_min, rwi_max = rwi_range
            mask = (
                (df_pts["longitude"] >= lon_min) & (df_pts["longitude"] <= lon_max) &
                (df_pts["latitude"] >= lat_min) & (df_pts["latitude"] <= lat_max) &
                (df_pts["rwi"] >= rwi_min) & (df_pts["rwi"] <= rwi_max)
            )
            total = df_pts.loc[mask, "epop_ave"].sum()

    value_text = f"{total:,.0f}" if total is not None else "—"
    if view == "aggregated":
        label_lines = cfg["label"].split("\n")
    else:
        label_lines = ["people affected/year", "in viewport"]

    return [
        html.Div(value_text, className="viewport-counter-value"),
        *[html.Div(line, className="viewport-counter-label") for line in label_lines],
    ]


# ---------------------------------------------------------------------------
# Callback 5 — show detail panel on canton click
# ---------------------------------------------------------------------------

@app.callback(
    Output("detail-collapse", "is_open"),
    Output("detail-table", "children"),
    Input("main-map", "clickData"),
    State("view-toggle", "value"),
    prevent_initial_call=True,
)
def show_detail(click_data, view):
    if click_data is None or view != "aggregated":
        return False, []

    point = click_data["points"][0]
    gid2 = point.get("location")
    if gid2 is None:
        return False, []

    row = gdf[gdf["GID_2"] == gid2]
    if row.empty:
        return False, []

    row = row.iloc[0]
    rows = []
    for col, label in DETAIL_LABELS.items():
        if col not in gdf.columns:
            continue
        val = row[col]
        if isinstance(val, float):
            formatted = "—" if pd.isna(val) else f"{val:,.2f}"
        elif isinstance(val, (int, np.integer)):
            formatted = f"{val:,}"
        else:
            formatted = str(val)
        rows.append(html.Tr([html.Td(label, style={"fontWeight": "500"}), html.Td(formatted)]))

    table = dbc.Table(
        [html.Thead(html.Tr([html.Th("Field"), html.Th("Value")])),
         html.Tbody(rows)],
        bordered=True, hover=True, size="sm", responsive=True,
    )
    return True, table


# ---------------------------------------------------------------------------
# Callback 6 — close detail panel
# ---------------------------------------------------------------------------

@app.callback(
    Output("detail-collapse", "is_open", allow_duplicate=True),
    Input("close-detail-btn", "n_clicks"),
    prevent_initial_call=True,
)
def close_detail(_n):
    return False


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app.run(debug=True)
