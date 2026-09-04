# GAIA 2.0

An open methodology and platform developed by the **Inter-American Development Bank** for estimating the annual average impact of natural hazards on people, weighted by socioeconomic characteristics.

![version](https://img.shields.io/badge/version-2.1.0-blue)

---

# ✨ Description

The GAIA 2.0 computation engine is implemented in a set of Python modules developed by the Disaster Risk Management Team of the Inter-American Development Bank. The architecture separates the calculation logic from the orchestration layer, facilitating integration with external web platforms and extension to new hazard types and countries.

The engine is **country-agnostic**. The study area, the administrative level, every input path and every optional layer are declared in `config/settings.yaml`; no source file contains study-area-specific logic. Running a new country means pointing the configuration at that country's data.

## Modules

| Module | Description |
| --- | --- |
| `run_floods.py` | Main orchestration script: loads the configuration, validates the inputs, runs the 7-step pipeline and writes the outputs |
| `methodology/common/config.py` | Configuration loading, defaults and validation of the optional sections |
| `methodology/common/preflight.py` | Input validation: every input is opened and checked **before** any computation starts |
| `methodology/common/boundaries.py` | Administrative boundary loading; selects the layer for the requested administrative level |
| `methodology/common/exposure.py` | Population raster → points, Relative Wealth Index assignment, point-to-unit location |
| `methodology/common/socioeconomic.py` | Optional ADM-level poverty and social registry layers |
| `methodology/floods/impact.py` | Flood-specific: return-period discovery, exposure sampling, AAP calculation, aggregation |
| `config/settings.yaml` | Study area, administrative level, parameters and data paths |

---

# 📁 Repository structure

```
gaia2-platform/
├── run_floods.py                   # Main script: flood impact analysis
│
├── methodology/
│   ├── common/
│   │   ├── config.py               # Configuration loading and defaults
│   │   ├── preflight.py            # Input validation (step 0)
│   │   ├── boundaries.py           # Administrative boundary loading
│   │   ├── exposure.py             # Population points, RWI, unit location
│   │   └── socioeconomic.py        # Optional poverty / social registry layers
│   └── floods/
│       └── impact.py               # Flood exposure sampling and AAP
│
├── config/
│   └── settings.yaml               # Study area, parameters and paths
│
├── data/
│   └── README.md                   # Data sources, licenses, download instructions
│
├── outputs/
│   └── README.md                   # Output schema (column definitions, CRS, format)
│
└── dashboard/
    ├── app.py                      # Plotly Dash web application (IDB Group identity)
    ├── assets/                     # Stylesheet and IDB Group logo artwork
    ├── requirements.txt            # Dashboard Python dependencies
    ├── render.yaml                 # Render.com deployment config
    ├── Procfile                    # Gunicorn start command
    └── README.md                   # Run locally + deploy instructions
```

---

# ⚙️ Prerequisites

Python 3.10 or higher with the following packages:

```
geopandas>=1.0
pandas>=2.0
numpy>=1.26
rasterio>=1.3
shapely>=2.0
pyogrio>=0.9
pyproj>=3.6
pyyaml>=6.0
```

Installation:

```bash
git clone https://github.com/your-org/gaia2-platform.git
cd gaia2-platform
pip install -r requirements.txt
```

---

# 🚀 Usage

## Configure

Edit `config/settings.yaml` to point at your data and choose the administrative level:

```yaml
project:
  name:   "Peru"
  hazard: "Flood"

parameters:
  admin_level:     2        # GADM administrative level (default: 2)
  flood_threshold: 0.1      # minimum flood depth (m) to count as exposed

paths:
  boundaries:        "data/raw/gadm41_PER.gpkg"
  population_raster: "data/raw/per_pop_2025_CN_100m_R2025A_v1.tif"
  flood_maps_dir:    "data/raw/Flood"
  rwi:               "data/raw/per_relative_wealth_index.csv"   # optional
  output_dir:        "outputs"

socioeconomic:                                                  # both optional
  poverty:
    path:       "data/raw/Poverty_data/per_pov_2.shp"
    rate_field: "POVERTY__1"
  social_registry:
    path:             "data/raw/Registros_sociales/per_rs_2.shp"
    persons_field:    "RS_PERSONA"
    population_field: "POP_TOT"
```

### Optional inputs

The Relative Wealth Index, the poverty layer and the social registry layer are all optional.

- **Not configured** (path absent, `null` or blank) → the step is skipped, the metrics it feeds are omitted, and every other metric is still produced. The dashboard hides the corresponding controls.
- **Configured but unreadable** (wrong path, wrong field name) → an **error**, reported by the preflight check before any computation starts. A typo never silently removes a metric from the results.

## Validate the inputs

```bash
python run_floods.py --check-only
```

This runs step 0 on its own: it opens every configured input, checks its structure, compares the geographic extents and prints the list of metrics the run will produce — then stops. Use it before committing to a full national run.

## Run the analysis

```bash
python run_floods.py
# or with a custom config:
python run_floods.py --config config/settings.yaml
```

The pipeline runs in seven steps:

| Step | What it does |
| --- | --- |
| 0 | **Validates every input** (see [Preflight](#-preflight-validation) below) and stops if anything is wrong |
| 1 | Converts the population raster to a point layer (one point per populated pixel) |
| 2 | Assigns the Relative Wealth Index to each point by nearest neighbour *(optional)* |
| 3 | Locates each point inside its administrative unit |
| 4 | Samples flood depth at each point for every auto-detected return period |
| 5 | Computes the **Annual Average affected Population (AAP)** by trapezoidal integration, at point and unit level |
| 6 | Joins the optional poverty and social registry layers and derives their metrics |
| 7 | Writes the results, the point layer and the run metadata |

Outputs are written to `paths.output_dir` (`outputs/` by default): see [`outputs/README.md`](outputs/README.md) for the full schema.

---

# 🔍 Preflight validation

Step 0 opens every input the configuration declares and reports what it finds before any computation begins. Each check reports one of four statuses:

| Status | Meaning |
| --- | --- |
| `[ OK ]` | The input is present and usable |
| `[SKIP]` | An optional input is not configured; the metrics it feeds will not be produced |
| `[WARN]` | Usable, but worth checking — unusual value ranges, partial coverage, reprojection |
| `[FAIL]` | The run cannot proceed |

What it checks: the output directory is writable; the boundary file exposes the requested administrative level with unique identifiers and valid geometry; the population raster and every return-period raster open, carry a CRS and overlap the boundaries; at least two return periods are present; flood depth grows with the return period; the RWI file has the expected columns; each socioeconomic layer joins to the boundaries and its selected field holds plausible values.

The value range of every selected socioeconomic field is printed, which is the quickest way to catch a field-name mistake — shapefiles truncate attribute names to 10 characters, so `POVERTY_RATE_TOT` is stored as `POVERTY__1` and `POVERTY_RATE` as `POVERTY_RA`. Naming the wrong one is silent in a spreadsheet but obvious in the printed range.

The run aborts on any `[FAIL]`, listing every problem at once rather than one per attempt.

---

# 📐 Metrics

| Column | Description | Requires |
| --- | --- | --- |
| `pop_tot` | Total population within the administrative unit | — |
| `epop_{rp}` | Exposed population at each return period | — |
| `epop_ave` | **Annual Average affected Population (AAP)** — the primary indicator | — |
| `rwi_ave` | Population-weighted mean Relative Wealth Index | RWI layer |
| `poverty_rate` | Poverty rate of the unit (%) | poverty layer |
| `pop_poverty` | Total population living in poverty — `poverty_rate / 100 × pop_tot` | poverty layer |
| `epop_poverty` | AAP living in poverty — `poverty_rate / 100 × epop_ave` | poverty layer |
| `rs_coverage` | Social registry coverage (%) — `RS_PERSONAS / POP_TOT`, clipped at 100 | social registry |
| `pop_registered` | Total population covered by the registry — `rs_coverage / 100 × pop_tot` | social registry |
| `epop_registered` | AAP covered by the registry — `rs_coverage / 100 × epop_ave` | social registry |

**On the social registry.** Only the *coverage ratio* is used. The absolute counts published with these registries are frequently modelled rather than observed, so they are not carried into the results; the ratio `RS_PERSONAS / POP_TOT` (equivalent to `RS_HOGARES / HOG_TOT`) is the reliable signal. It is clipped at 1.0, since a unit cannot be more than fully registered.

---

# 📊 Dashboard

An interactive Plotly Dash web app for exploring the results is included in `dashboard/`. The interface follows the IDB Group Brand Guidelines — Inter typography, white and Black-4 surfaces, IDB Group Blue as the lead colour, sequential scales built from the secondary blue and gray ramps — rendered on the CARTO Positron basemap.

```bash
cd dashboard
pip install -r requirements.txt
python app.py          # opens at http://127.0.0.1:8050
```

Three exploration modes:

1. **Bivariate choropleth** — an impact metric (X) crossed with a socioeconomic variable (Y: poverty rate, registration rate or mean RWI) in a 3×3 tercile classification.
2. **Univariate choropleth** — a single metric per administrative unit, with a selectable sequential scale.
3. **Disaggregated** — the population point cloud, filterable by Relative Wealth Index.

Plus a metric-aware viewport counter and a click-through detail panel. The dashboard reads `outputs/run_metadata.json` for the study area, the administrative level and which optional layers were available, and hides the controls for metrics the run did not produce.

See [`dashboard/README.md`](dashboard/README.md) for details and deployment instructions.

---

# 📖 Module descriptions

## methodology/common/boundaries.py

**`load_boundaries(path, admin_level=2, layer=None) → (GeoDataFrame, dict)`**
Reads the administrative boundaries for the requested level. GADM distributes one GeoPackage per country holding every level as a separate layer (`ADM_ADM_0` … `ADM_ADM_5`); the layer matching `admin_level` is selected automatically, and `paths.boundaries_layer` overrides the choice. Single-layer formats (shapefile, GeoJSON) are still accepted. Boundaries are reprojected to EPSG:4326. The returned metadata names the identifier and label columns for that level.

## methodology/common/exposure.py

**`raster_to_points(raster_path, chunk_rows=2048) → (DataFrame, CRS)`**
Converts a population raster to a table of populated pixel centroids (`population`, `longitude`, `latitude`). The raster is read in horizontal stripes, so peak memory is proportional to the stripe height rather than the full grid — national 100 m grids routinely exceed 1 GB as a single array.

**`assign_rwi(points, rwi_path, points_crs=None, chunk_size=1_000_000) → DataFrame`**
Assigns the nearest Relative Wealth Index value to each point, evaluated in a metric CRS and queried in chunks.

**`assign_boundary_index(points, boundaries, points_crs=None, chunk_size=1_000_000) → ndarray`**
Returns the positional index of the administrative unit containing each point (`-1` outside). Chunked point-in-polygon queries against an STR-tree, so millions of points never materialise as a joined table.

## methodology/common/socioeconomic.py

**`add_poverty(results, layer_cfg) → (GeoDataFrame, dict)`** and **`add_social_registry(results, layer_cfg) → (GeoDataFrame, dict)`**
Join an optional ADM-level layer to the results and derive its metrics. The default join is **spatial** — each unit's representative point is located inside the source polygons, with a nearest-polygon fallback — because national statistical layers rarely share an identifier with GADM (GADM's `CC_2` is empty for many countries). Set `join.method: attribute` with `join.source_field` and `join.boundary_field` where a shared key does exist.

## methodology/floods/impact.py

**`discover_flood_rasters(flood_maps_dir) → dict`**
Maps every return period found under the flood maps directory to its raster. Folder names are read as either `RPxx` or `RP_xx` (also `rp-xx` and `RP xx`), where `xx` is a return period between 1 and 1000 years. Folders that do not encode a return period are ignored; each return-period folder must contain exactly one GeoTIFF. At least two return periods are required to integrate the exposure curve.

**`sample_flood_exposure(points, flood_rasters, threshold=0.1, points_crs=None) → DataFrame`**
Samples flood depth at each point for every return period. Points are sorted once by raster row and each raster is read in stripes, so a 1 GB depth grid is never held whole in memory. Pixel indices are computed once and reused across return periods that share a grid. Adds an `exposed_{rp}` column per return period holding the population count where depth exceeds `threshold`, 0 elsewhere.

**`calculate_annual_average(df, return_periods, ...) → DataFrame`**
Computes the AAP by vectorised trapezoidal integration over annual exceedance probabilities (AEP = 1/return_period):

```
AAP = AEP_max × E_max − trapezoid(E, AEP)
```

**`aggregate_to_boundaries(points, boundary_index, boundaries, return_periods) → GeoDataFrame`**
Aggregates point-level exposure to administrative units as a weighted bin count over the pre-computed boundary index. Adds `pop_tot`, `epop_{rp}`, `epop_ave` and — when the points carry an `rwi` column — the population-weighted `rwi_ave`.

---

# 🧑‍💻 Authors

The GAIA 2.0 methodology and computation engine is developed by the **Disaster Risk Management Team** of the **Inter-American Development Bank**.

Development team:
Andrés Abarca, Kenneth Otárola, Ginés Suárez

---

# 📄 License

Copyright© 2025. Banco Interamericano de Desarrollo ("BID"). Uso autorizado [AM-331-A3](LICENSE.md)

## Limitation of Responsibilities

The IDB shall not be responsible, under any circumstance, for damage or indemnification, moral or patrimonial; direct or indirect; accessory or special; or by way of consequence, foreseen or unforeseen, that could arise:

i. Under any theory of liability, whether by contract, intellectual property infringement, negligence, or under any other theory; and/or

ii. As a result of the use of the Digital Tool, including, but not limited to, potential defects in the Digital Tool, or the loss or inaccuracy of data of any kind. This includes costs or damages associated with communication failures and/or computer malfunctions linked to the use of the Digital Tool.
