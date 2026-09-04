"""
GAIA 2.0 — Administrative boundary loading
===========================================
Loads administrative boundaries from a GeoPackage (the expected format) and
selects the requested administrative level.

GADM distributes one GeoPackage per country containing every level as a
separate layer (``ADM_ADM_0`` … ``ADM_ADM_5``).  Rather than asking the user to
extract a level-specific shapefile, the pipeline reads the country GeoPackage
directly and picks the layer for ``parameters.admin_level``.

Legacy single-layer formats (shapefile, GeoJSON) are still accepted: they are
read as-is and the administrative level is taken from the configuration.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd

MULTILAYER_SUFFIXES = {".gpkg", ".gdb", ".sqlite"}
TARGET_CRS = "EPSG:4326"


class BoundaryError(ValueError):
    """Raised when the boundary file cannot supply the requested level."""


def list_layers(path) -> list:
    """Return the layer names inside a multi-layer dataset (empty list otherwise)."""
    path = Path(path)
    if path.suffix.lower() not in MULTILAYER_SUFFIXES:
        return []
    import pyogrio

    return [str(name) for name, _geom in pyogrio.list_layers(path)]


def resolve_layer(path, admin_level: int, explicit=None) -> str | None:
    """
    Work out which layer of a multi-layer boundary file holds ``admin_level``.

    Resolution order: explicit configuration -> GADM's ``ADM_ADM_{level}`` ->
    any layer whose name ends with the level number → the single layer that
    exposes a ``GID_{level}`` field.  Returns None for single-layer formats.
    """
    layers = list_layers(path)
    if not layers:
        return None

    if explicit:
        if explicit not in layers:
            raise BoundaryError(
                f"Layer '{explicit}' not found in {path}. Available: {', '.join(layers)}"
            )
        return explicit

    gadm_name = f"ADM_ADM_{admin_level}"
    if gadm_name in layers:
        return gadm_name

    suffix_matches = [name for name in layers if name.rstrip().endswith(str(admin_level))]
    if len(suffix_matches) == 1:
        return suffix_matches[0]

    import pyogrio

    field_matches = []
    for name in layers:
        fields = set(pyogrio.read_info(path, layer=name).get("fields", []))
        if f"GID_{admin_level}" in fields:
            field_matches.append(name)
    if len(field_matches) == 1:
        return field_matches[0]

    raise BoundaryError(
        f"Could not determine which layer of {path} holds administrative level "
        f"{admin_level}. Available layers: {', '.join(layers)}. "
        f"Set paths.boundaries_layer in the configuration to choose explicitly."
    )


def describe_level(columns, admin_level: int) -> dict:
    """
    Map an administrative level onto the GADM column names present in ``columns``.

    Returns a dict with ``id_col`` (unique identifier), ``name_col`` (unit name)
    and ``parent_name_col`` (the level above, or None at level 0).
    """
    columns = list(columns)
    id_col = f"GID_{admin_level}"
    if id_col not in columns:
        raise BoundaryError(
            f"Expected a '{id_col}' column for administrative level {admin_level}. "
            f"Found: {', '.join(columns)}"
        )

    name_col = f"NAME_{admin_level}"
    if name_col not in columns:
        name_col = "COUNTRY" if "COUNTRY" in columns else id_col

    parent_name_col = None
    if admin_level > 0:
        candidate = f"NAME_{admin_level - 1}"
        if candidate in columns:
            parent_name_col = candidate
        elif "COUNTRY" in columns:
            parent_name_col = "COUNTRY"

    return {"id_col": id_col, "name_col": name_col, "parent_name_col": parent_name_col}


def load_boundaries(path, admin_level: int = 2, layer=None):
    """
    Read the administrative boundaries for ``admin_level``.

    Parameters
    ----------
    path : str | Path
        Boundary dataset — a GADM GeoPackage, or any single-layer vector file.
    admin_level : int
        Administrative level to aggregate results to (GADM numbering).
    layer : str, optional
        Explicit layer name; auto-detected when omitted.

    Returns
    -------
    (GeoDataFrame, dict)
        Boundaries reprojected to EPSG:4326 with a clean RangeIndex, and a
        metadata dict with ``layer``, ``admin_level``, ``id_col``, ``name_col``,
        ``parent_name_col`` and ``count``.
    """
    path = Path(path)
    if not path.exists():
        raise BoundaryError(f"Boundary file not found: {path}")

    resolved_layer = resolve_layer(path, admin_level, layer)
    gdf = (
        gpd.read_file(path, layer=resolved_layer)
        if resolved_layer
        else gpd.read_file(path)
    )

    meta = describe_level(gdf.columns, admin_level)
    meta.update(
        layer=resolved_layer,
        admin_level=admin_level,
        count=len(gdf),
    )

    if gdf.crs is None:
        raise BoundaryError(
            f"{path} has no coordinate reference system. "
            f"Assign a CRS to the source data before running the pipeline."
        )
    if gdf.crs.to_string() != TARGET_CRS:
        gdf = gdf.to_crs(TARGET_CRS)

    return gdf.reset_index(drop=True), meta
