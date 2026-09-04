# Output Schema

This file defines the output format produced by the GAIA 2.0 analysis scripts.
These outputs are consumed by the Plotly Dash dashboard in [`dashboard/app.py`](../dashboard/app.py).

**Any change to column names, format, or CRS must be updated here and communicated to the team.**

A run writes three files into `paths.output_dir`:

| File | Contents |
|------|----------|
| `adm_flood_results.gpkg` | Administrative units with every impact and socioeconomic column |
| `population_points_flood.csv` | Point-level results (exposed points only) |
| `run_metadata.json` | What was run, with which inputs, and what it produced |

---

## Administrative unit results

**File:** `adm_flood_results.gpkg`
**Format:** GeoPackage (no 10-character column name limit, single file)
**CRS:** EPSG:4326 (WGS84)
**Geometry:** Polygon — one feature per administrative unit at the level set by
`parameters.admin_level`

### Identification columns

Carried over from the boundary source. The exact names depend on the administrative level:
at ADM2 they are `GID_2`, `NAME_2` and `NAME_1`; `run_metadata.json` records which columns
hold the identifier, the unit name and the parent name.

| Column | Type | Description |
|--------|------|-------------|
| `GID_{level}` | string | Unique identifier for the unit (the dashboard joins on this) |
| `NAME_{level}` | string | Unit name |
| `NAME_{level-1}` | string | Parent unit name |
| `GID_0`, `COUNTRY` | string | Country identifier and name |
| `TYPE_{level}`, `ENGTYPE_{level}` | string | The unit's own designation ("Provincia" / "Province") |

### Impact columns — always produced

| Column | Type | Description |
|--------|------|-------------|
| `pop_tot` | float | Total population within the unit |
| `epop_{rp}` | float | Exposed population at return period `{rp}` |
| `epop_ave` | float | **Annual Average affected Population (AAP)** — primary indicator |
| `geometry` | polygon | Unit boundary |

> The set of `epop_{rp}` columns follows the return-period folders found in the flood maps
> directory — they are discovered per run, not hardcoded.

### Socioeconomic columns — produced when the corresponding optional input was available

| Column | Type | Formula | Requires |
|--------|------|---------|----------|
| `rwi_ave` | float | Population-weighted mean Relative Wealth Index | RWI layer |
| `poverty_rate` | float | Poverty rate of the unit (%) | poverty layer |
| `pop_poverty` | float | `poverty_rate / 100 × pop_tot` | poverty layer |
| `epop_poverty` | float | `poverty_rate / 100 × epop_ave` | poverty layer |
| `rs_coverage` | float | `registered persons / total population × 100`, clipped at 100 | social registry |
| `pop_registered` | float | `rs_coverage / 100 × pop_tot` | social registry |
| `epop_registered` | float | `rs_coverage / 100 × epop_ave` | social registry |

Units the socioeconomic layer does not cover hold `NaN`, which the dashboard renders as
"no data" rather than as zero.

### Derived columns computed by the dashboard at startup

| Derived column | Formula | Description |
|----------------|---------|-------------|
| `pct_affected` | `epop_ave / pop_tot × 100` | Share of population affected per year (%). `NaN` when `pop_tot = 0` |

---

## Population points

**File:** `population_points_flood.csv`
**Format:** CSV (no geometry — coordinates included as columns)
**Note:** Only rows with `epop_ave > 0` are included. Per-return-period `exposed_{rp}`
columns are computed internally but **omitted from the CSV** to keep the file within
deployment memory limits.

| Column | Type | Description |
|--------|------|-------------|
| `population` | float | Population count at the pixel |
| `longitude` | float | Point longitude (WGS84) |
| `latitude` | float | Point latitude (WGS84) |
| `rwi` | float | Relative Wealth Index. Present only when the RWI layer was configured |
| `epop_ave` | float | Annual Average affected Population at this point |

---

## Run metadata

**File:** `run_metadata.json`

Records what the run was and what it produced. The dashboard reads it to title the
interface, label the administrative units and decide which controls to show; keep it
alongside the other two files.

```json
{
  "generated_at": "2026-09-04T18:00:00+00:00",
  "project": { "name": "Peru", "hazard": "Flood" },
  "admin_level": 2,
  "boundary_layer": "ADM_ADM_2",
  "id_column": "GID_2",
  "name_column": "NAME_2",
  "parent_name_column": "NAME_1",
  "unit_count": 195,
  "return_periods": [10, 20, 50, 75, 100, 200, 500],
  "flood_threshold_m": 0.1,
  "optional_layers": { "rwi": true, "poverty": true, "social_registry": true },
  "socioeconomic": {
    "poverty": {
      "source": "data/raw/Poverty_data/per_pov_2.shp",
      "source_field": "POVERTY__1",
      "label": "Poverty rate",
      "units_with_data": 194,
      "columns": ["poverty_rate", "pop_poverty", "epop_poverty"]
    }
  },
  "totals": {
    "population": 0.0,
    "epop_ave": 0.0,
    "share_affected_pct": 0.0,
    "exposed_points": 0
  },
  "columns": ["GID_2", "NAME_2", "..."],
  "outputs": {
    "results": "adm_flood_results.gpkg",
    "points": "population_points_flood.csv"
  }
}
```

`optional_layers` is the authoritative record of which inputs were part of a run — the
quickest way to explain why a metric is missing from a given set of results.

---

## Notes on the Relative Wealth Index

The Relative Wealth Index is assigned to each population point and aggregated to a
population-weighted unit mean (`rwi_ave`), which the dashboard uses as one of the
socioeconomic axes of the bivariate choropleth. RWI is **not used in the AAP calculation
itself** — it remains a basis for future socioeconomic weighting of the impact metric.

## Notes on the Annual Average affected Population

The AAP integrates the exposed-population curve over annual exceedance probabilities, which
assumes that a rarer event floods at least as much as a more frequent one. Hazard sets built
from separate model runs sometimes break that assumption in a small share of cells; the
preflight check measures how often and reports it as a warning. Where it occurs, the AAP is
a slight underestimate.
