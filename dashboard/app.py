"""
GAIA 2.0 — Flood Impact Dashboard
==================================
Interactive exploration of the results written by ``run_floods.py``.

The interface follows the IDB Group Brand Guidelines: Inter typography, white
and Black-4 surfaces, IDB Group Blue as the lead colour, and sequential scales
built from the secondary blue and gray ramps. The IDB Group gradient is
reserved for the logo symbol and never appears behind the map.

Everything shown is driven by ``outputs/run_metadata.json`` — the study area,
the administrative level, the return periods and which optional layers were
available. Nothing here is specific to a country, and every metric that
depends on an optional input disappears cleanly when that input was not part
of the run.

View hierarchy:
  - Aggregated (choropleths over administrative units)
      - Bivariate  : 3x3 tercile choropleth - impact (X) x socioeconomic (Y)
      - Univariate : single-metric choropleth
  - Disaggregated (population point cloud, filterable by wealth)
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
# Data loading (module level - runs once at startup)
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.environ.get("GAIA_DATA_DIR", Path(__file__).parent.parent / "outputs"))
RESULTS_PATH = DATA_DIR / "adm_flood_results.gpkg"
POINTS_PATH = DATA_DIR / "population_points_flood.csv"
METADATA_PATH = DATA_DIR / "run_metadata.json"


def _load_metadata():
    """Read the run metadata, falling back to neutral defaults when absent."""
    defaults = {
        "project": {"name": "", "hazard": "Flood"},
        "admin_level": 2,
        "id_column": "GID_2",
        "name_column": "NAME_2",
        "parent_name_column": "NAME_1",
        "return_periods": [],
        "socioeconomic": {},
        "totals": {},
    }
    if not METADATA_PATH.exists():
        return defaults
    with open(METADATA_PATH, encoding="utf-8") as handle:
        defaults.update(json.load(handle))
    return defaults


META = _load_metadata()
ID_COL = META["id_column"]
NAME_COL = META["name_column"]
PARENT_COL = META.get("parent_name_column")
ADMIN_LEVEL = META["admin_level"]
STUDY_AREA = (META.get("project") or {}).get("name", "")

gdf = gpd.read_file(RESULTS_PATH)

with np.errstate(divide="ignore", invalid="ignore"):
    gdf["pct_affected"] = np.where(
        gdf["pop_tot"] > 0, gdf["epop_ave"] / gdf["pop_tot"] * 100, np.nan
    )

# The noun GADM uses for this level ("Province", "District", ...) labels the
# units in the UI; it falls back to the level number for non-GADM sources.
_type_col = f"ENGTYPE_{ADMIN_LEVEL}"
if _type_col in gdf.columns and gdf[_type_col].notna().any():
    UNIT_LABEL = str(gdf[_type_col].mode().iat[0])
else:
    UNIT_LABEL = f"ADM{ADMIN_LEVEL} unit"
UNIT_LABEL_PLURAL = UNIT_LABEL + "s"

ANALYSIS_COLUMNS = [
    "pop_tot", "epop_ave", "pct_affected",
    "poverty_rate", "pop_poverty", "epop_poverty",
    "rs_coverage", "pop_registered", "epop_registered",
    "rwi_ave",
]
_KEEP = [ID_COL, NAME_COL, PARENT_COL, *ANALYSIS_COLUMNS, "geometry"]
gdf = gdf[[c for c in dict.fromkeys(_KEEP) if c and c in gdf.columns]]

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    gdf["centroid_lat"] = gdf.geometry.centroid.y
    gdf["centroid_lon"] = gdf.geometry.centroid.x

MAP_BOUNDS = tuple(gdf.total_bounds)
gdf["geometry"] = gdf["geometry"].simplify(tolerance=0.001, preserve_topology=True)
GEOJSON = json.loads(gdf.to_json())
gdf = gdf.drop(columns=["geometry"])

HAS_POINTS = POINTS_PATH.exists()
if HAS_POINTS:
    df_pts = pd.read_csv(
        POINTS_PATH,
        dtype={
            "longitude": "float32",
            "latitude": "float32",
            "population": "float32",
            "rwi": "float32",
            "epop_ave": "float32",
        },
    )
else:
    df_pts = pd.DataFrame(
        columns=["longitude", "latitude", "population", "rwi", "epop_ave"]
    )

HAS_POINT_RWI = HAS_POINTS and "rwi" in df_pts.columns and df_pts["rwi"].notna().any()

if HAS_POINT_RWI:
    RWI_MIN = math.floor(df_pts["rwi"].min())
    RWI_MAX = math.ceil(df_pts["rwi"].max())
    RWI_PERCENTILES = {
        p: float(np.percentile(df_pts["rwi"].dropna(), p)) for p in [5, 10, 25, 50, 75, 95]
    }
else:
    RWI_MIN, RWI_MAX = -1.0, 1.0
    RWI_PERCENTILES = {}

# ---------------------------------------------------------------------------
# IDB Group brand tokens
# ---------------------------------------------------------------------------

IDB_BLUE = "#005CFF"
IDB_BLACK = "#141414"
IDB_WHITE = "#FFFFFF"
IDB_BLUE_1 = "#2E79FF"
IDB_BLUE_2 = "#5C97FF"
IDB_BLUE_3 = "#89B4FF"
IDB_BLUE_4 = "#CFE1FF"
IDB_BLACK_1 = "#6A6B6F"
IDB_BLACK_2 = "#95979C"
IDB_BLACK_3 = "#C0C2CA"
IDB_BLACK_4 = "#EBEDF7"

NODATA_COLOR = IDB_BLACK_3
FONT_STACK = "Inter, Aptos, 'Segoe UI', sans-serif"

MAP_STYLE = "carto-positron"   # light basemap; charts sit on white or Black-4 only


def _map_view(bounds, width_px=1100, height_px=820):
    """Centre and zoom that frame the study area in a typical browser window."""
    left, bottom, right, top = bounds
    center = {"lat": (bottom + top) / 2, "lon": (left + right) / 2}

    def mercator_y(lat):
        lat = max(min(lat, 85.0), -85.0)
        return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))

    lon_span = max(right - left, 1e-6)
    lat_span = max(mercator_y(top) - mercator_y(bottom), 1e-6)
    zoom = min(
        math.log2(width_px / 256 * 360 / lon_span),
        math.log2(height_px / 256 * 360 / lat_span),
    )
    return center, max(1.0, zoom - 0.35)


MAP_CENTER, MAP_ZOOM = _map_view(MAP_BOUNDS)

# Sequential scales, built from the secondary blue and gray ramps as the brand
# guidelines require for data visualisation.
COLORSCALES = {
    "IDB Blue": [
        [0.00, IDB_BLACK_4],
        [0.25, IDB_BLUE_4],
        [0.50, IDB_BLUE_3],
        [0.75, IDB_BLUE_1],
        [1.00, IDB_BLUE],
    ],
    "Blue to black": [
        [0.00, IDB_BLUE_4],
        [0.35, IDB_BLUE_2],
        [0.70, IDB_BLUE],
        [1.00, IDB_BLACK],
    ],
    "Neutral gray": [
        [0.00, IDB_BLACK_4],
        [0.40, IDB_BLACK_3],
        [0.70, IDB_BLACK_1],
        [1.00, IDB_BLACK],
    ],
}
DEFAULT_COLORSCALE = "IDB Blue"

# ---------------------------------------------------------------------------
# Bivariate palettes
# ---------------------------------------------------------------------------


def _hex_to_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_to_hex(rgb):
    return "#{:02X}{:02X}{:02X}".format(*(int(round(c)) for c in rgb))


def _bivariate_palette(low, x_high, y_high, both_high):
    """
    Build a 3x3 palette by bilinear interpolation between four corner colours.

    Index = 3 * y_class + x_class, with x = impact (left to right) and
    y = socioeconomic (bottom to top).
    """
    corners = [_hex_to_rgb(c) for c in (low, x_high, y_high, both_high)]
    low, x_high, y_high, both_high = corners
    palette = []
    for y in (0, 0.5, 1.0):
        for x in (0, 0.5, 1.0):
            channel = [
                low[i] * (1 - x) * (1 - y)
                + x_high[i] * x * (1 - y)
                + y_high[i] * (1 - x) * y
                + both_high[i] * x * y
                for i in range(3)
            ]
            palette.append(_rgb_to_hex(channel))
    return palette


# Two readings of the same 3x3 space: whichever axis is carried by IDB Blue is
# the one the map emphasises, so both orientations are offered.
BIV_PALETTES = {
    "Blue on impact": _bivariate_palette(IDB_BLACK_4, IDB_BLUE, IDB_BLACK_2, IDB_BLACK),
    "Blue on socioeconomic": _bivariate_palette(IDB_BLACK_4, IDB_BLACK_2, IDB_BLUE, IDB_BLACK),
}

# ---------------------------------------------------------------------------
# Metric registry
# ---------------------------------------------------------------------------

_socio_labels = META.get("socioeconomic") or {}
POVERTY_LABEL = (_socio_labels.get("poverty") or {}).get("label", "Poverty rate")
REGISTRY_LABEL = (_socio_labels.get("social_registry") or {}).get(
    "label", "Social registry coverage"
)

METRICS = {
    "pop_tot": {
        "label": "Total population",
        "short": "Total population",
        "unit": ["people", "in view"],
        "format": ",.0f",
        "summable": True,
    },
    "epop_ave": {
        "label": "Affected population (AAP)",
        "short": "AAP",
        "unit": ["people affected/year", "in view"],
        "format": ",.0f",
        "summable": True,
    },
    "pct_affected": {
        "label": "Affected population (%/year)",
        "short": "% affected/yr",
        "unit": None,
        "format": ",.2f",
        "summable": False,
    },
    "epop_poverty": {
        "label": "Affected population in poverty",
        "short": "AAP in poverty",
        "unit": ["people in poverty", "affected/year", "in view"],
        "format": ",.0f",
        "summable": True,
    },
    "pop_poverty": {
        "label": "Total population in poverty",
        "short": "Population in poverty",
        "unit": ["people in poverty", "in view"],
        "format": ",.0f",
        "summable": True,
    },
    "epop_registered": {
        "label": "Affected population registered",
        "short": "AAP registered",
        "unit": ["registered people", "affected/year", "in view"],
        "format": ",.0f",
        "summable": True,
    },
    "pop_registered": {
        "label": "Total population registered",
        "short": "Population registered",
        "unit": ["registered people", "in view"],
        "format": ",.0f",
        "summable": True,
    },
    "poverty_rate": {
        "label": f"{POVERTY_LABEL} (%)",
        "short": POVERTY_LABEL,
        "unit": None,
        "format": ",.2f",
        "summable": False,
    },
    "rs_coverage": {
        "label": "Registration rate (%)",
        "short": "Registration rate",
        "unit": None,
        "format": ",.2f",
        "summable": False,
    },
    "rwi_ave": {
        "label": "Mean Relative Wealth Index",
        "short": "Mean RWI",
        "unit": None,
        "format": ",.3f",
        "summable": False,
    },
}


def _available(columns):
    """Keep only the metrics actually present (and populated) in the results."""
    return [c for c in columns if c in gdf.columns and gdf[c].notna().any()]


UNIVARIATE_METRICS = _available([
    "pop_tot",
    "epop_ave",
    "pct_affected",
    "epop_poverty",
    "pop_poverty",
    "epop_registered",
    "pop_registered",
])

BIV_X_METRICS = _available(["pct_affected", "epop_ave", "epop_poverty", "epop_registered"])
BIV_Y_METRICS = _available(["poverty_rate", "rs_coverage", "rwi_ave"])

HAS_BIVARIATE = bool(BIV_X_METRICS and BIV_Y_METRICS)


def _options(keys):
    return [{"label": METRICS[k]["label"], "value": k} for k in keys]


# Fields listed in the click-through detail panel, in order.
DETAIL_FIELDS = [
    (NAME_COL, UNIT_LABEL),
    (PARENT_COL, f"ADM{ADMIN_LEVEL - 1}" if ADMIN_LEVEL > 0 else "Country"),
    *[(key, METRICS[key]["label"]) for key in (
        "pop_tot", "epop_ave", "pct_affected",
        "poverty_rate", "pop_poverty", "epop_poverty",
        "rs_coverage", "pop_registered", "epop_registered",
        "rwi_ave",
    )],
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tercile_class(series: pd.Series) -> pd.Series:
    """
    Classify a series into terciles (0, 1, 2) using percentile ranks.

    Rank-based classification is robust to ties and degenerate distributions.
    NaN values stay NaN and render as "no data".
    """
    ranks = series.rank(pct=True)
    classes = np.minimum((ranks * 3).apply(np.ceil) - 1, 2)
    return classes.clip(lower=0)


def _discrete_colorscale(colors: list) -> list:
    """Build a piecewise-constant plotly colorscale from a list of colours."""
    n = len(colors)
    scale = []
    for i, color in enumerate(colors):
        scale.append([i / n, color])
        scale.append([(i + 1) / n, color])
    return scale


def _colorbar():
    return dict(
        thickness=12,
        len=0.4,
        x=0.99,
        xanchor="right",
        bgcolor="rgba(255,255,255,0.85)",
        bordercolor=IDB_BLACK_3,
        borderwidth=1,
        tickfont=dict(color=IDB_BLACK_1, size=10, family=FONT_STACK),
        outlinewidth=0,
    )


def _build_rwi_histogram():
    counts, bin_edges = np.histogram(df_pts["rwi"].dropna(), bins=40)
    bin_centers = (bin_edges[:-1] + bin_edges[1:]) / 2

    shapes, annotations = [], []
    for percentile, label in {5: "P5", 10: "P10", 25: "P25", 50: "P50", 75: "P75"}.items():
        x_val = RWI_PERCENTILES[percentile]
        shapes.append(dict(
            type="line", x0=x_val, x1=x_val, y0=0, y1=1, yref="paper",
            line=dict(color=IDB_BLACK_2, width=1, dash="dot"),
        ))
        annotations.append(dict(
            x=x_val, y=1, yref="paper", text=label, showarrow=False,
            font=dict(size=9, color=IDB_BLACK_1, family=FONT_STACK),
            xanchor="center", yanchor="bottom",
        ))

    fig = go.Figure(go.Bar(
        x=bin_centers, y=counts, width=bin_edges[1] - bin_edges[0],
        marker_color=IDB_BLUE_2, marker_line_width=0,
    ))
    fig.update_layout(
        height=120,
        margin=dict(l=0, r=0, t=12, b=0),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(showticklabels=False, showgrid=False, zeroline=False),
        yaxis=dict(showticklabels=False, showgrid=False, zeroline=False),
        shapes=shapes,
        annotations=annotations,
    )
    return fig


RWI_HISTOGRAM_FIG = _build_rwi_histogram() if HAS_POINT_RWI else go.Figure()
RWI_SLIDER_MARKS = (
    {round(RWI_PERCENTILES[p], 2): f"P{p}" for p in [5, 25, 50, 75, 95]}
    if HAS_POINT_RWI else {}
)

# ---------------------------------------------------------------------------
# App initialisation
# ---------------------------------------------------------------------------

TITLE = "GAIA 2.0 - Flood impact"
if STUDY_AREA:
    TITLE = f"{TITLE}: {STUDY_AREA}"

app = dash.Dash(
    __name__,
    title=TITLE,
    external_stylesheets=[
        dbc.themes.BOOTSTRAP,
        "https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;900&display=swap",
    ],
    suppress_callback_exceptions=True,
)
server = app.server

DEFAULT_VIEW = "aggregated"
DEFAULT_MODE = "bivariate" if HAS_BIVARIATE else "univariate"
DEFAULT_METRIC = "epop_ave" if "epop_ave" in UNIVARIATE_METRICS else UNIVARIATE_METRICS[0]

# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def _toggle(component_id, options, value):
    """RadioItems rendered as a pill-shaped segmented control."""
    return dbc.RadioItems(
        id=component_id,
        options=options,
        value=value,
        inline=True,
        className="idb-toggle",
        inputClassName="idb-toggle-input",
        labelClassName="idb-toggle-label",
        labelCheckedClassName="idb-toggle-label-checked",
    )


def _header():
    subtitle = f"Flood impact{f' - {STUDY_AREA}' if STUDY_AREA else ''}"
    periods = META.get("return_periods") or []
    meta_bits = [f"ADM{ADMIN_LEVEL}", f"{len(gdf):,} {UNIT_LABEL_PLURAL.lower()}"]
    if periods:
        meta_bits.append(f"RP {', '.join(str(p) for p in periods)}")

    return html.Div(
        className="header-bar",
        children=[
            html.Img(
                src=app.get_asset_url("idb-group-logo.svg"),
                className="header-logo",
                alt="IDB Group",
            ),
            html.Div(className="header-rule"),
            html.Span("GAIA 2.0", className="header-wordmark"),
            html.Span(subtitle, className="header-subtitle"),
            html.Span(" · ".join(meta_bits), className="header-meta"),
        ],
    )


def _left_panel():
    return html.Div(
        id="left-panel",
        className="left-panel",
        children=[
            html.H1("Flood impact on people", className="panel-title"),
            html.P(
                "Annual average impact of floods on people, weighted by "
                "socioeconomic characteristics.",
                className="panel-description",
            ),
            html.Hr(className="panel-divider"),

            html.Div("View", className="panel-section-title"),
            _toggle(
                "view-toggle",
                [
                    {"label": "Aggregated", "value": "aggregated"},
                    {"label": "Disaggregated", "value": "disaggregated",
                     "disabled": not HAS_POINTS},
                ],
                DEFAULT_VIEW,
            ),

            html.Div(
                id="mode-section",
                children=[
                    html.Div("Mode", className="panel-section-title"),
                    _toggle(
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
                        options=_options(BIV_X_METRICS),
                        value=BIV_X_METRICS[0] if BIV_X_METRICS else None,
                        clearable=False,
                        className="idb-dropdown",
                    ),
                    html.Div("Socioeconomic (y-axis)", className="panel-section-title"),
                    dcc.Dropdown(
                        id="biv-y-dropdown",
                        options=_options(BIV_Y_METRICS),
                        value=BIV_Y_METRICS[0] if BIV_Y_METRICS else None,
                        clearable=False,
                        className="idb-dropdown",
                    ),
                    html.Div("Palette", className="panel-section-title"),
                    _toggle(
                        "biv-palette-toggle",
                        [{"label": name, "value": name} for name in BIV_PALETTES],
                        list(BIV_PALETTES)[0],
                    ),
                    dbc.FormText(
                        f"{UNIT_LABEL_PLURAL} are classified into terciles on each "
                        f"axis (3 x 3 = 9 classes).",
                        className="panel-footnote",
                    ),
                ],
            ),

            # Univariate controls
            html.Div(
                id="metric-selector-container",
                style={"display": "none"} if DEFAULT_MODE == "bivariate" else {},
                children=[
                    html.Hr(className="panel-divider"),
                    html.Div("Metric", className="panel-section-title"),
                    dbc.RadioItems(
                        id="metric-selector",
                        options=_options(UNIVARIATE_METRICS),
                        value=DEFAULT_METRIC,
                        inline=False,
                        className="idb-radio",
                    ),
                    dbc.FormText(
                        _missing_layer_note(),
                        className="panel-footnote",
                        style={} if _missing_layer_note() else {"display": "none"},
                    ),
                ],
            ),

            # Colour scale - univariate and disaggregated views
            html.Div(
                id="colorscale-section",
                style={"display": "none"} if DEFAULT_MODE == "bivariate" else {},
                children=[
                    html.Div("Colour scale", className="panel-section-title"),
                    dcc.Dropdown(
                        id="color-dropdown",
                        options=[{"label": name, "value": name} for name in COLORSCALES],
                        value=DEFAULT_COLORSCALE,
                        clearable=False,
                        className="idb-dropdown",
                    ),
                ],
            ),

            # Wealth filter - disaggregated view only
            html.Div(
                id="rwi-section",
                style={"display": "none"},
                children=[
                    html.Hr(className="panel-divider"),
                    html.Div("Wealth filter (RWI)", className="panel-section-title"),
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


def _missing_layer_note():
    """Explain which optional inputs were absent from the run, if any."""
    missing = []
    if "epop_poverty" not in gdf.columns:
        missing.append("poverty")
    if "epop_registered" not in gdf.columns:
        missing.append("social registry")
    if not missing:
        return ""
    return (
        f"No {' or '.join(missing)} layer was available for this run, so the "
        f"related metrics are not listed."
    )


def _map_section():
    return html.Div(
        className="map-container",
        children=[
            dcc.Graph(
                id="main-map",
                config={"scrollZoom": True, "displayModeBar": False, "responsive": True},
                style={"height": "calc(100vh - 64px)"},
            ),
            html.Button(
                "◀", id="panel-toggle-btn", className="panel-collapse-btn",
                title="Hide or show the control panel",
            ),
            html.Div(
                id="viewport-counter",
                className="viewport-counter",
                children=[html.Div("—", className="viewport-counter-value")],
            ),
            html.Div(id="biv-legend-container", className="biv-legend-container"),
        ],
    )


def _bivariate_legend(x_var, y_var, palette_name):
    """3x3 bivariate legend rendered as a CSS grid (top row = high Y)."""
    colors = BIV_PALETTES[palette_name]
    cells = [
        html.Div(className="biv-legend-cell",
                 style={"backgroundColor": colors[3 * y + x]})
        for y in (2, 1, 0)
        for x in (0, 1, 2)
    ]
    return html.Div(
        className="biv-legend",
        children=[
            html.Div(
                className="biv-legend-y-label",
                children=f"{METRICS[y_var]['short']} →",
            ),
            html.Div(
                className="biv-legend-body",
                children=[
                    html.Div(className="biv-legend-grid", children=cells),
                    html.Div(
                        className="biv-legend-x-label",
                        children=f"{METRICS[x_var]['short']} →",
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
                    dbc.Col(
                        html.H6(f"{UNIT_LABEL} detail", className="mb-0 detail-title"),
                        width="auto",
                    ),
                    dbc.Col(
                        dbc.Button("Close", id="close-detail-btn", size="sm",
                                   className="btn-idb float-end"),
                        className="text-end",
                    ),
                ], align="center", className="mb-3"),
                html.Div(id="detail-table"),
            ]),
        ),
    )


app.layout = dbc.Container(
    fluid=True,
    style={"padding": 0},
    children=[
        _header(),
        html.Div(
            style={"display": "flex", "height": "calc(100vh - 64px)", "overflow": "hidden"},
            children=[_left_panel(), _map_section()],
        ),
        _detail_panel(),
    ],
)

# ---------------------------------------------------------------------------
# Callback 1 - panel section visibility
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
    hidden, shown = {"display": "none"}, {}
    if view == "aggregated":
        if mode == "bivariate" and HAS_BIVARIATE:
            return shown, shown, hidden, hidden, hidden
        return shown, hidden, shown, shown, hidden
    return hidden, hidden, hidden, shown, (shown if HAS_POINT_RWI else hidden)


# ---------------------------------------------------------------------------
# Callback 2 - collapse the left panel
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
# Callback 3 - map figure and bivariate legend
# ---------------------------------------------------------------------------


def _base_layout():
    return go.Layout(
        uirevision="constant",
        margin=dict(l=0, r=0, t=0, b=0),
        map=dict(style=MAP_STYLE, center=MAP_CENTER, zoom=MAP_ZOOM),
        paper_bgcolor=IDB_WHITE,
        font=dict(family=FONT_STACK, color=IDB_BLACK),
        hoverlabel=dict(
            bgcolor=IDB_WHITE,
            bordercolor=IDB_BLACK_3,
            font=dict(family=FONT_STACK, color=IDB_BLACK, size=12),
        ),
    )


def _unit_customdata(frame, extra=()):
    """Name columns every hover box starts with, plus any extra metrics."""
    columns = [NAME_COL] + ([PARENT_COL] if PARENT_COL else []) + list(extra)
    return columns, frame[columns].values


def _unit_hover_prefix():
    prefix = "<b>%{customdata[0]}</b><br>"
    if PARENT_COL:
        prefix += "%{customdata[1]}<br>"
    return prefix


def _nodata_trace(mask=None):
    """Neutral base layer for units excluded from the active classification."""
    sub = gdf if mask is None else gdf[mask]
    columns, customdata = _unit_customdata(sub)
    return go.Choroplethmap(
        geojson=GEOJSON,
        featureidkey=f"properties.{ID_COL}",
        locations=sub[ID_COL],
        z=np.zeros(len(sub)),
        colorscale=[[0, NODATA_COLOR], [1, NODATA_COLOR]],
        showscale=False,
        marker_opacity=0.75,
        marker_line_width=0.5,
        marker_line_color=IDB_WHITE,
        hovertemplate=_unit_hover_prefix() + "no data<extra></extra>",
        customdata=customdata,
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
    scale = COLORSCALES.get(colorscale, COLORSCALES[DEFAULT_COLORSCALE])

    if view == "aggregated" and mode == "bivariate" and HAS_BIVARIATE:
        return _bivariate_figure(layout, biv_x, biv_y, biv_palette)
    if view == "aggregated" or not HAS_POINTS:
        return _univariate_figure(layout, metric, scale), []
    return _points_figure(layout, scale, rwi_range), []


def _bivariate_figure(layout, biv_x, biv_y, biv_palette):
    x_cls = _tercile_class(gdf[biv_x])
    y_cls = _tercile_class(gdf[biv_y])
    biv_class = 3 * y_cls + x_cls
    valid = biv_class.notna()

    sub = gdf[valid]
    columns, customdata = _unit_customdata(sub, [biv_x, biv_y])
    value_start = len(columns) - 2
    hover = (
        _unit_hover_prefix()
        + f"{METRICS[biv_x]['short']}: %{{customdata[{value_start}]:{METRICS[biv_x]['format']}}}<br>"
        + f"{METRICS[biv_y]['short']}: %{{customdata[{value_start + 1}]:{METRICS[biv_y]['format']}}}"
        + "<extra></extra>"
    )

    traces = []
    if (~valid).any():
        traces.append(_nodata_trace(~valid))
    traces.append(go.Choroplethmap(
        geojson=GEOJSON,
        featureidkey=f"properties.{ID_COL}",
        locations=sub[ID_COL],
        z=biv_class[valid],
        zmin=-0.5,
        zmax=8.5,
        colorscale=_discrete_colorscale(BIV_PALETTES[biv_palette]),
        showscale=False,
        marker_opacity=0.8,
        marker_line_width=0.5,
        marker_line_color=IDB_WHITE,
        hovertemplate=hover,
        customdata=customdata,
    ))
    return go.Figure(data=traces, layout=layout), _bivariate_legend(biv_x, biv_y, biv_palette)


def _univariate_figure(layout, metric, scale):
    if metric not in gdf.columns:
        metric = DEFAULT_METRIC

    extras = [m for m in ("pop_tot", "epop_ave", "pct_affected") if m in gdf.columns]
    if metric not in extras:
        extras.append(metric)
    columns, customdata = _unit_customdata(gdf, extras)

    hover = _unit_hover_prefix()
    offset = len(columns) - len(extras)
    for i, key in enumerate(extras):
        suffix = " %" if key in ("pct_affected", "poverty_rate", "rs_coverage") else ""
        hover += (
            f"{METRICS[key]['short']}: "
            f"%{{customdata[{offset + i}]:{METRICS[key]['format']}}}{suffix}<br>"
        )
    hover += "<extra></extra>"

    trace = go.Choroplethmap(
        geojson=GEOJSON,
        featureidkey=f"properties.{ID_COL}",
        locations=gdf[ID_COL],
        z=gdf[metric],
        colorscale=scale,
        marker_opacity=0.8,
        marker_line_width=0.5,
        marker_line_color=IDB_WHITE,
        hovertemplate=hover,
        customdata=customdata,
        colorbar=_colorbar(),
    )
    return go.Figure(data=[trace], layout=layout)


def _points_figure(layout, scale, rwi_range):
    pts = df_pts
    if HAS_POINT_RWI and rwi_range:
        rwi_min, rwi_max = rwi_range
        pts = pts[(pts["rwi"] >= rwi_min) & (pts["rwi"] <= rwi_max)]

    columns = ["epop_ave", "population"] + (["rwi"] if HAS_POINT_RWI else [])
    hover = (
        "Affected/year: %{customdata[0]:,.2f}<br>"
        "Population: %{customdata[1]:,.2f}"
        + ("<br>RWI: %{customdata[2]:.3f}" if HAS_POINT_RWI else "")
        + "<extra></extra>"
    )

    trace = go.Scattermap(
        lat=pts["latitude"],
        lon=pts["longitude"],
        mode="markers",
        marker=dict(
            size=4,
            opacity=0.65,
            color=pts["epop_ave"],
            colorscale=scale,
            showscale=True,
            colorbar=_colorbar(),
        ),
        hovertemplate=hover,
        customdata=pts[columns].values,
    )
    return go.Figure(data=[trace], layout=layout)


# ---------------------------------------------------------------------------
# Callback 4 - viewport counter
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
    if view == "aggregated" and mode == "univariate":
        metric = selected_metric if selected_metric in gdf.columns else DEFAULT_METRIC
    else:
        metric = "epop_ave"

    spec = METRICS[metric]
    if not spec["summable"]:
        return [
            html.Div("—", className="viewport-counter-value muted"),
            html.Div(f"{spec['short']} is a rate", className="viewport-counter-label"),
            html.Div("and cannot be summed", className="viewport-counter-label"),
        ]

    derived = None
    if relayout_data:
        # MapLibre traces report "map._derived"; legacy mapbox used "mapbox._derived".
        derived = relayout_data.get("map._derived") or relayout_data.get("mapbox._derived")

    total = None
    if derived:
        coords = derived["coordinates"]
        lon_min = min(c[0] for c in coords)
        lon_max = max(c[0] for c in coords)
        lat_min = min(c[1] for c in coords)
        lat_max = max(c[1] for c in coords)

        if view == "aggregated":
            mask = (
                (gdf["centroid_lon"] >= lon_min) & (gdf["centroid_lon"] <= lon_max)
                & (gdf["centroid_lat"] >= lat_min) & (gdf["centroid_lat"] <= lat_max)
            )
            total = gdf.loc[mask, metric].sum()
        elif HAS_POINTS:
            mask = (
                (df_pts["longitude"] >= lon_min) & (df_pts["longitude"] <= lon_max)
                & (df_pts["latitude"] >= lat_min) & (df_pts["latitude"] <= lat_max)
            )
            if HAS_POINT_RWI and rwi_range:
                mask &= (df_pts["rwi"] >= rwi_range[0]) & (df_pts["rwi"] <= rwi_range[1])
            total = df_pts.loc[mask, "epop_ave"].sum()

    labels = spec["unit"] or ["in view"]
    return [
        html.Div(f"{total:,.0f}" if total is not None else "—",
                 className="viewport-counter-value"),
        *[html.Div(line, className="viewport-counter-label") for line in labels],
    ]


# ---------------------------------------------------------------------------
# Callback 5 - detail panel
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

    unit_id = click_data["points"][0].get("location")
    if unit_id is None:
        return False, []

    row = gdf[gdf[ID_COL] == unit_id]
    if row.empty:
        return False, []
    row = row.iloc[0]

    rows = []
    for column, label in DETAIL_FIELDS:
        if not column or column not in gdf.columns:
            continue
        value = row[column]
        if isinstance(value, float):
            formatted = "—" if pd.isna(value) else f"{value:,.2f}"
        elif isinstance(value, (int, np.integer)):
            formatted = f"{value:,}"
        else:
            formatted = str(value)
        rows.append(html.Tr([
            html.Td(label, className="detail-metric"),
            html.Td(formatted),
        ]))

    table = dbc.Table(
        [html.Thead(html.Tr([html.Th("Indicator"), html.Th("Value")])),
         html.Tbody(rows)],
        bordered=True, hover=True, size="sm", responsive=True,
    )
    return True, table


@app.callback(
    Output("detail-collapse", "is_open", allow_duplicate=True),
    Input("close-detail-btn", "n_clicks"),
    prevent_initial_call=True,
)
def close_detail(_n_clicks):
    return False


if __name__ == "__main__":
    app.run(debug=True)
