# Data Sources

All data files go under `data/raw/` and are excluded from version control (see `.gitignore`).
This file documents every input the pipeline accepts, its source, its license and how to
obtain it. File names below follow the ISO-3 convention used by the data providers
(`per_*` for Peru, `ecu_*` for Ecuador, and so on) — the pipeline does not care about the
names, only about the paths declared in `config/settings.yaml`.

Three inputs are **required** and three are **optional**. An optional input that is not
configured is skipped and the run continues without the metrics it feeds.

| Input | Required | Feeds |
|-------|----------|-------|
| Administrative boundaries | yes | every result |
| Population raster | yes | `pop_tot`, `epop_*` |
| Flood hazard maps | yes | `epop_{rp}`, `epop_ave` |
| Relative Wealth Index | no | `rwi_ave`, the dashboard wealth filter |
| Poverty layer | no | `poverty_rate`, `pop_poverty`, `epop_poverty` |
| Social registry layer | no | `rs_coverage`, `pop_registered`, `epop_registered` |

---

## Administrative boundaries — required

| Field       | Value |
|-------------|-------|
| File        | `gadm41_{ISO3}.gpkg` (e.g. `gadm41_PER.gpkg`) |
| Format      | **GeoPackage** — the country file, containing every administrative level |
| Source      | [GADM v4.1](https://gadm.org/download_country.html) |
| Level       | Selected by `parameters.admin_level` (default: 2) |
| License     | Free for non-commercial use |
| Download    | `https://geodata.ucdavis.edu/gadm/gadm4.1/gpkg/gadm41_{ISO3}.gpkg` |

Download the **country GeoPackage**, not a level-specific shapefile. It holds every level as
a separate layer (`ADM_ADM_0` … `ADM_ADM_5`); the pipeline selects the layer matching
`parameters.admin_level` automatically. To use a different level, change that one setting —
no new download is needed.

```yaml
parameters:
  admin_level: 2          # 0 country, 1 first-level, 2 second-level, ...
paths:
  boundaries:       "data/raw/gadm41_PER.gpkg"
  boundaries_layer: null  # set only to override the automatic layer choice
```

Single-layer formats (shapefile, GeoJSON) are still accepted for legacy datasets; the level
is then taken from the configuration rather than from the layer name.

---

## Population raster — required

| Field       | Value |
|-------------|-------|
| File        | `{iso3}_pop_{year}_CN_100m_R2025A_v1.tif` |
| Source      | [WorldPop](https://hub.worldpop.org/) |
| Resolution  | 100 m |
| License     | CC BY 4.0 |
| Download    | https://hub.worldpop.org/geodata/listing?id=79 |

Any single-band GeoTIFF of population counts per pixel works. It must carry a CRS. Pixels
with a value of zero or the raster's nodata value are ignored.

---

## Flood hazard maps — required

| Field       | Value |
|-------------|-------|
| Folder      | `Flood/RP{rp}/` or `Flood/RP_{rp}/` — one subfolder per return period |
| Return periods | Any values between 1 and 1000 years; at least two are required |
| Source      | [Fathom Global Flood Maps](https://www.fathom.global/) or an equivalent source |
| Format      | GeoTIFF, values in **metres** of flood depth |

**Folder naming.** Both `RP10` and `RP_10` are read (as are `rp-10` and `RP 10`), so hazard
sets can be used as delivered without renaming. Folders that do not encode a return period
are ignored, which leaves room for notes or documentation alongside the data. Each
return-period folder must contain **exactly one** `.tif`; GIS sidecar files (`.tfw`,
`.aux.xml`, `.ovr`, `.xml`) are ignored.

The rasters normally share one grid. When they do not, the pipeline recomputes pixel
indices per raster — correct, but slower.

---

## Relative Wealth Index (RWI) — optional

| Field       | Value |
|-------------|-------|
| File        | `{iso3}_relative_wealth_index.csv` |
| Source      | [Meta Data for Good](https://data.humdata.org/dataset/relative-wealth-index) |
| Resolution  | ~2.4 km tiles |
| Columns     | `latitude`, `longitude`, `rwi` (extra columns are ignored) |
| License     | CC BY 4.0 |

Set `paths.rwi: null` to run without it. The `rwi_ave` column and the dashboard's
point-level wealth filter are then omitted; every other metric is unaffected.

---

## Poverty layer — optional

| Field       | Value |
|-------------|-------|
| File        | Any vector layer (`.shp`, `.gpkg`, `.geojson`) with one feature per administrative unit |
| Source      | National statistics office, or a humanitarian data portal such as [HDX](https://data.humdata.org/) |
| Required field | A poverty (or unsatisfied-basic-needs) rate per unit |

```yaml
socioeconomic:
  poverty:
    path:       "data/raw/Poverty_data/per_pov_2.shp"
    rate_field: "POVERTY__1"     # = POVERTY_RATE_TOT
    rate_units: percent          # `percent` (0-100) or `fraction` (0-1)
    label:      "Poverty rate"
    join:
      method: spatial
```

Produces `poverty_rate` (%), `pop_poverty` (`poverty_rate / 100 × pop_tot`) and
`epop_poverty` (`poverty_rate / 100 × epop_ave`).

> **Shapefile field names are truncated to 10 characters.** `POVERTY_RATE_TOT` is stored as
> `POVERTY__1` and `POVERTY_RATE` as `POVERTY_RA`, so the two are easy to confuse — and for
> some countries only one of them is populated. Name the field exactly as stored, and read
> the value range the preflight check prints to confirm the right column was selected.

---

## Social registry layer — optional

| Field       | Value |
|-------------|-------|
| File        | Any vector layer with one feature per administrative unit |
| Source      | National social protection registry |
| Required fields | Registered persons, and the total population used as the denominator |

```yaml
socioeconomic:
  social_registry:
    path:             "data/raw/Registros_sociales/per_rs_2.shp"
    persons_field:    "RS_PERSONA"   # = RS_PERSONAS
    population_field: "POP_TOT"
    label:            "Social registry coverage"
    join:
      method: spatial
```

Produces `rs_coverage` (%), `pop_registered` and `epop_registered`.

> **Only the coverage ratio is used.** The absolute counts published with these registries
> are frequently modelled rather than observed, so they are not carried into the results.
> The ratio `RS_PERSONAS / POP_TOT` — equivalent to `RS_HOGARES / HOG_TOT` — is the reliable
> signal, and it is clipped at 1.0 because a unit cannot be more than fully registered.

---

## How socioeconomic layers are joined

National statistical layers rarely share an identifier with GADM — GADM's `CC_2` is empty
for many countries, and humanitarian portals use their own P-codes. The default is therefore
a **spatial** join: each administrative unit's representative point is located inside the
source polygons, with a nearest-polygon fallback for the few units the containment test
misses. The preflight check reports how many units matched each way.

Where a shared key does exist, use an attribute join instead:

```yaml
    join:
      method:         attribute
      source_field:   "ADM2_PCODE"   # key in the socioeconomic layer
      boundary_field: "CC_2"         # key in the boundary layer
```

A CSV without geometry can only be joined by attribute.

---

## Expected directory layout after download

```
data/
└── raw/
    ├── gadm41_PER.gpkg                          # all administrative levels
    ├── per_pop_2025_CN_100m_R2025A_v1.tif
    ├── per_relative_wealth_index.csv            # optional
    ├── Poverty_data/                            # optional
    │   └── per_pov_2.shp  (+ .shx, .dbf, .prj, .cpg)
    ├── Registros_sociales/                      # optional
    │   └── per_rs_2.shp   (+ .shx, .dbf, .prj, .cpg)
    └── Flood/
        ├── RP10/          # or RP_10 — both are read
        │   └── flood_depth.tif
        ├── RP20/  ...
        ├── RP50/  ...
        ├── RP75/  ...
        ├── RP100/ ...
        ├── RP200/ ...
        └── RP500/
            └── flood_depth.tif
```

Run `python run_floods.py --check-only` after assembling the folder: it opens every input,
verifies the structure and prints the metrics the run will produce, without computing
anything.
