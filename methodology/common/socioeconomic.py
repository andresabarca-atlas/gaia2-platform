"""
GAIA 2.0 — Optional socioeconomic layers
=========================================
Attaches ADM-level socioeconomic indicators to the aggregated impact results.

Two layer kinds are supported, both optional and both configured under the
``socioeconomic`` section of the settings file:

``poverty``
    A poverty (or unsatisfied-basic-needs) rate per administrative unit.
    Produces ``poverty_rate``, ``pop_poverty`` and ``epop_poverty``.

``social_registry``
    A social-protection registry. Only the **coverage ratio** is used —
    registered persons over total population — because the absolute counts
    published with these registries are frequently modelled rather than
    observed. The ratio is clipped at 1.0 (a unit cannot be more than fully
    registered). Produces ``rs_coverage``, ``pop_registered`` and
    ``epop_registered``.

Joining
-------
Source layers rarely share an identifier with GADM (GADM ``CC_2`` is empty for
many countries), so the default join is **spatial**: each administrative unit
representative point is located inside the source polygons, with a
nearest-polygon fallback for the few units the containment test misses. An
``attribute`` join on a shared key is available where one exists.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import STRtree

VECTOR_SUFFIXES = {".gpkg", ".shp", ".geojson", ".json", ".gml", ".gdb", ".sqlite"}


class SocioeconomicError(ValueError):
    """Raised when an optional socioeconomic layer is configured but unusable."""


# ---------------------------------------------------------------------------
# Loading and field resolution
# ---------------------------------------------------------------------------

def read_layer(path, layer=None):
    """Read a socioeconomic source layer (vector file or CSV)."""
    path = Path(path)
    if not path.exists():
        raise SocioeconomicError(f"Layer file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(path)
    if suffix in VECTOR_SUFFIXES:
        return gpd.read_file(path, layer=layer) if layer else gpd.read_file(path)
    raise SocioeconomicError(
        f"Unsupported socioeconomic layer format: {path.suffix or path.name}"
    )


def require_fields(df, fields, path):
    """
    Verify that every named field exists, with a clear error otherwise.

    Shapefiles truncate attribute names to 10 characters (``POVERTY_RATE_TOT``
    becomes ``POVERTY__1``), so the configuration must name the field exactly as
    stored — the available names are listed when a lookup fails.
    """
    missing = [f for f in fields if f and f not in df.columns]
    if missing:
        raise SocioeconomicError(
            f"{path}: field(s) {', '.join(missing)} not found. "
            f"Available fields: {', '.join(map(str, df.columns))}"
        )


# ---------------------------------------------------------------------------
# Joins
# ---------------------------------------------------------------------------

def _spatial_join(boundaries, source):
    """
    Match each boundary to a source polygon by representative point.

    Returns
    -------
    (ndarray, dict) — positional index into ``source`` per boundary (``-1`` when
    unmatched) and a dict of match statistics.
    """
    if not isinstance(source, gpd.GeoDataFrame) or source.geometry.isna().all():
        raise SocioeconomicError(
            "A spatial join needs a source layer with geometry. "
            "Use join.method: attribute for tabular (CSV) sources."
        )
    if source.crs is None:
        raise SocioeconomicError("Source layer has no CRS; cannot join spatially.")

    source = source.to_crs(boundaries.crs)
    anchors = boundaries.geometry.representative_point().values

    tree = STRtree(source.geometry.values)
    matched = np.full(len(boundaries), -1, dtype=np.int64)

    query_idx, tree_idx = tree.query(anchors, predicate="within")
    if query_idx.size:
        _, first = np.unique(query_idx, return_index=True)
        matched[query_idx[first]] = tree_idx[first]

    contained = int((matched >= 0).sum())

    unmatched = np.flatnonzero(matched < 0)
    if unmatched.size:
        _, nearest_idx = tree.query_nearest(anchors[unmatched], all_matches=False)
        matched[unmatched] = nearest_idx

    return matched, {
        "contained": contained,
        "nearest_fallback": int(unmatched.size),
        "total": len(boundaries),
    }


def _attribute_join(boundaries, source, boundary_field, source_field):
    """Match boundaries to source rows on a shared key."""
    for frame, field, name in (
        (boundaries, boundary_field, "boundaries"),
        (source, source_field, "source layer"),
    ):
        if field not in frame.columns:
            raise SocioeconomicError(
                f"Join field '{field}' not found in the {name}. "
                f"Available: {', '.join(map(str, frame.columns))}"
            )

    def normalise(series):
        numeric = pd.to_numeric(series, errors="coerce")
        if numeric.notna().all():
            return numeric.astype("Int64").astype(str)
        return series.astype(str).str.strip().str.upper()

    lookup = pd.Series(
        np.arange(len(source), dtype=np.int64),
        index=normalise(source[source_field]),
    )
    lookup = lookup[~lookup.index.duplicated(keep="first")]

    matched = (
        normalise(boundaries[boundary_field])
        .map(lookup)
        .fillna(-1)
        .to_numpy(dtype=np.int64)
    )
    return matched, {
        "contained": int((matched >= 0).sum()),
        "nearest_fallback": 0,
        "total": len(boundaries),
    }


def join_layer(boundaries, layer_cfg: dict, fields) -> tuple:
    """
    Align a socioeconomic layer to the administrative boundaries.

    Returns
    -------
    (DataFrame, dict)
        The requested ``fields`` reindexed onto ``boundaries.index`` (NaN where
        unmatched), plus join statistics for reporting.
    """
    source = read_layer(layer_cfg["path"], layer_cfg.get("layer"))
    require_fields(source, fields, layer_cfg["path"])

    join_cfg = layer_cfg.get("join") or {}
    if join_cfg.get("method", "spatial") == "attribute":
        matched, stats = _attribute_join(
            boundaries, source, join_cfg["boundary_field"], join_cfg["source_field"]
        )
    else:
        matched, stats = _spatial_join(boundaries, source)

    values = pd.DataFrame(index=boundaries.index)
    for field in fields:
        column = pd.to_numeric(source[field], errors="coerce").to_numpy(dtype=float)
        values[field] = np.where(
            matched >= 0, column[np.clip(matched, 0, None)], np.nan
        )

    stats["with_data"] = int(values[list(fields)].notna().all(axis=1).sum())
    return values, stats


# ---------------------------------------------------------------------------
# Indicator construction
# ---------------------------------------------------------------------------

def add_poverty(results, layer_cfg: dict) -> tuple:
    """
    Add poverty indicators to the aggregated results.

    Adds ``poverty_rate`` (%), ``pop_poverty`` (total population living in
    poverty) and ``epop_poverty`` (annual average affected population living in
    poverty).
    """
    rate_field = layer_cfg["rate_field"]
    values, stats = join_layer(results, layer_cfg, [rate_field])

    rate = values[rate_field]
    if str(layer_cfg.get("rate_units", "percent")).lower() == "fraction":
        rate = rate * 100.0
    rate = rate.clip(lower=0.0, upper=100.0)

    results["poverty_rate"] = rate
    results["pop_poverty"] = rate / 100.0 * results["pop_tot"]
    results["epop_poverty"] = rate / 100.0 * results["epop_ave"]

    stats["columns"] = ["poverty_rate", "pop_poverty", "epop_poverty"]
    stats["source_field"] = rate_field
    return results, stats


def add_social_registry(results, layer_cfg: dict) -> tuple:
    """
    Add social registry indicators to the aggregated results.

    Only the coverage ratio is used: ``persons_field / population_field``,
    clipped at 1.0. Adds ``rs_coverage`` (%), ``pop_registered`` (total
    population covered by the registry) and ``epop_registered`` (annual average
    affected population covered by the registry).
    """
    persons_field = layer_cfg["persons_field"]
    population_field = layer_cfg["population_field"]
    values, stats = join_layer(results, layer_cfg, [persons_field, population_field])

    denominator = values[population_field].replace(0, np.nan)
    coverage = (values[persons_field] / denominator).clip(upper=1.0)

    results["rs_coverage"] = coverage * 100.0
    results["pop_registered"] = coverage * results["pop_tot"]
    results["epop_registered"] = coverage * results["epop_ave"]

    stats["columns"] = ["rs_coverage", "pop_registered", "epop_registered"]
    stats["source_field"] = f"{persons_field} / {population_field}"
    return results, stats


BUILDERS = {
    "poverty": add_poverty,
    "social_registry": add_social_registry,
}
