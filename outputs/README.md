# Output Schema

This file defines the output format produced by the GAIA 2.0 analysis scripts.
These outputs are consumed by the Plotly Dash dashboard in [`dashboard/app.py`](../dashboard/app.py).

**Any change to column names, format, or CRS must be updated here and communicated to the team.**

---

## ADM2 flood results

**File:** `adm2_flood_results.gpkg`
**Format:** GeoPackage (replaces `.shp` — no 10-character column name limit, single file)
**CRS:** EPSG:4326 (WGS84)
**Geometry:** Polygon (ADM2 administrative boundaries — 227 cantons for Ecuador)

### Columns

| Column       | Type    | Description |
|--------------|---------|-------------|
| `GID_2`      | string  | GADM unique identifier for the ADM2 unit |
| `NAME_2`     | string  | Cantón name |
| `NAME_1`     | string  | Province name |
| `pop_tot`    | float   | Total population within the boundary (WorldPop 2025) |
| `epop_10`    | float   | Exposed population at 10-year return period |
| `epop_20`    | float   | Exposed population at 20-year return period |
| `epop_50`    | float   | Exposed population at 50-year return period |
| `epop_75`    | float   | Exposed population at 75-year return period |
| `epop_100`   | float   | Exposed population at 100-year return period |
| `epop_200`   | float   | Exposed population at 200-year return period |
| `epop_500`   | float   | Exposed population at 500-year return period |
| `epop_ave`   | float   | **Annual Average affected Population (AAP)** — primary KPI |
| `rwi_ave`    | float   | Population-weighted mean Relative Wealth Index of the ADM2 unit. Used as a socioeconomic axis in the bivariate dashboard view |
| `geometry`   | polygon | ADM2 boundary polygon |
| `POVERTY_RA`  | float   | Poverty rate for the ADM2 unit (%). Optional — present only if `data/raw/poverty_data.csv` exists |
| `epop_poverty`| float   | Average affected population living in poverty (`POVERTY_RA / 100 * epop_ave`). Optional — same condition as above |

> Note: the exact set of `epop_{rp}` columns depends on the `RP_*` subfolders found in
> the flood maps directory — return periods are auto-detected, not hardcoded.

### Derived columns computed by the dashboard at startup

| Derived column   | Formula                       | Description |
|------------------|-------------------------------|-------------|
| `pct_affected`   | `epop_ave / pop_tot * 100`    | Share of population affected per year (%). `NaN` when `pop_tot = 0` |

---

## Population points (flood)

**File:** `population_points_flood.csv`
**Format:** CSV (no geometry — coordinates included as columns)
**Note:** Only rows with `epop_ave > 0` are included (372,065 points in the current
Ecuador run). Per-return-period `exposed_{rp}` columns are computed internally but
**omitted from the CSV** to keep the file within deployment memory limits.

### Columns

| Column         | Type   | Description |
|----------------|--------|-------------|
| `population`   | float  | Population count at pixel |
| `longitude`    | float  | Point longitude (WGS84) |
| `latitude`     | float  | Point latitude (WGS84) |
| `rwi`          | float  | Relative Wealth Index (Meta, ~2.4km resolution) |
| `epop_ave`     | float  | Annual Average affected Population at this point |

---

## Notes on RWI

The Relative Wealth Index is assigned to each population point and aggregated to a
population-weighted canton mean (`rwi_ave`), which the dashboard uses as a
socioeconomic axis in the bivariate choropleth view. RWI is **not yet used in the
AAP calculation itself** — it remains a basis for future socioeconomic weighting
of the impact metric.
