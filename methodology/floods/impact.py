"""
GAIA 2.0 — Flood impact module
================================
Flood-specific exposure sampling and Annual Average Population (AAP) calculation.

The AAP is computed by integrating the exposed population curve over annual
exceedance probabilities (AEP = 1/return_period) using the trapezoidal rule:

    AAP = AEP_max * E_max - trapz(E, AEP)

where E is the exposed population at each return period and AEP_max corresponds
to the longest return period (lowest frequency event).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window

from methodology.common.exposure import _reproject

# Folder names carrying a return period: RP10, RP_10, rp-10 …
RETURN_PERIOD_PATTERN = re.compile(r"^RP[\s_\-]?(\d{1,4})$", re.IGNORECASE)

# Return periods outside this range are rejected as folder-naming mistakes.
MIN_RETURN_PERIOD = 1
MAX_RETURN_PERIOD = 1000

# numpy renamed trapz to trapezoid in 2.0.
_trapezoid = getattr(np, "trapezoid", None) or np.trapz


class FloodDataError(ValueError):
    """Raised when the flood hazard folder cannot be interpreted."""


# ---------------------------------------------------------------------------
# Discovery of the return-period rasters
# ---------------------------------------------------------------------------

def parse_return_period(folder_name: str):
    """
    Extract the return period encoded in a folder name.

    Both ``RPxx`` and ``RP_xx`` are accepted (as are ``rp-xx`` and ``RP xx``),
    where ``xx`` is a return period between 1 and 1000 years. Returns None when
    the name does not encode a return period.
    """
    match = RETURN_PERIOD_PATTERN.match(folder_name.strip())
    if not match:
        return None
    value = int(match.group(1))
    if not MIN_RETURN_PERIOD <= value <= MAX_RETURN_PERIOD:
        return None
    return value


def discover_flood_rasters(flood_maps_dir) -> dict:
    """
    Map every return period found under ``flood_maps_dir`` to its raster file.

    Each return-period subfolder must contain exactly one GeoTIFF. Sidecar
    files written by GIS software (``.tfw``, ``.aux.xml``, ``.ovr``, ``.xml``)
    are ignored.

    Returns
    -------
    dict — ``{return_period: Path}``, ordered by ascending return period.
    """
    root = Path(flood_maps_dir)
    if not root.is_dir():
        raise FloodDataError(f"Flood maps directory not found: {root}")

    rasters, ignored = {}, []
    for entry in sorted(os.listdir(root)):
        folder = root / entry
        if not folder.is_dir():
            continue
        return_period = parse_return_period(entry)
        if return_period is None:
            ignored.append(entry)
            continue
        if return_period in rasters:
            raise FloodDataError(
                f"Return period {return_period} is defined by more than one folder "
                f"in {root} (for example '{entry}'). Keep a single folder per "
                f"return period."
            )
        rasters[return_period] = _find_raster(folder, return_period)

    if len(rasters) < 2:
        raise FloodDataError(
            f"Found {len(rasters)} return-period folder(s) in {root}; at least 2 are "
            f"required to integrate the exposure curve."
            + (f" Ignored folders: {', '.join(ignored)}." if ignored else "")
            + " Expected folders named RP10 / RP_10, RP100 / RP_100, and so on."
        )

    return {rp: rasters[rp] for rp in sorted(rasters)}


def detect_return_periods(flood_maps_dir) -> list:
    """Return the sorted list of return periods available under ``flood_maps_dir``."""
    return list(discover_flood_rasters(flood_maps_dir))


def _find_raster(folder: Path, return_period: int) -> Path:
    """Locate the single GeoTIFF inside a return-period folder."""
    tifs = [
        f for f in sorted(folder.iterdir())
        if f.suffix.lower() in (".tif", ".tiff") and f.is_file()
    ]
    if not tifs:
        raise FloodDataError(
            f"No GeoTIFF found for RP={return_period} in {folder}. "
            f"The folder must contain exactly one .tif file."
        )
    if len(tifs) > 1:
        raise FloodDataError(
            f"{len(tifs)} GeoTIFFs found for RP={return_period} in {folder} "
            f"({', '.join(f.name for f in tifs)}). Keep exactly one."
        )
    return tifs[0]


# ---------------------------------------------------------------------------
# Exposure sampling
# ---------------------------------------------------------------------------

def _pixel_indices(points, src, points_crs):
    """Clamp point coordinates onto the raster grid, returning row/col arrays."""
    x, y = _reproject(
        points["longitude"].to_numpy(),
        points["latitude"].to_numpy(),
        points_crs or "EPSG:4326",
        src.crs,
    )
    rows, cols = rasterio.transform.rowcol(src.transform, x, y)
    rows = np.clip(np.asarray(rows, dtype=np.intp), 0, src.height - 1)
    cols = np.clip(np.asarray(cols, dtype=np.intp), 0, src.width - 1)
    return rows, cols


def _sample_depths(raster_path, rows_sorted, cols_sorted, order, chunk_rows):
    """
    Read one raster in horizontal stripes and return the depth at every point.

    Points are pre-sorted by raster row so each stripe is a contiguous slice —
    the raster is never held in memory as a whole, which matters because
    national flood grids are frequently above 1 GB per return period.
    """
    depths_sorted = np.zeros(rows_sorted.size, dtype=np.float32)

    with rasterio.open(raster_path) as src:
        nodata = src.nodata
        for row_start in range(0, src.height, chunk_rows):
            row_stop = min(row_start + chunk_rows, src.height)
            lo, hi = np.searchsorted(rows_sorted, (row_start, row_stop))
            if lo == hi:
                continue
            block = src.read(
                1, window=Window(0, row_start, src.width, row_stop - row_start)
            )
            values = block[rows_sorted[lo:hi] - row_start, cols_sorted[lo:hi]]
            if nodata is not None:
                values = np.where(values == nodata, 0.0, values)
            depths_sorted[lo:hi] = values

    depths = np.empty_like(depths_sorted)
    depths[order] = depths_sorted
    return depths


def sample_flood_exposure(
    points: pd.DataFrame,
    flood_rasters: dict,
    threshold: float = 0.1,
    points_crs=None,
    chunk_rows: int = 2048,
) -> pd.DataFrame:
    """
    For each return period, sample flood depth at every population point.
    Points with depth greater than ``threshold`` are considered exposed.

    Parameters
    ----------
    points : DataFrame
        Must have ``population``, ``longitude`` and ``latitude`` columns.
    flood_rasters : dict
        ``{return_period: raster_path}``, as returned by
        :func:`discover_flood_rasters`.
    threshold : float
        Minimum flood depth (m) for a point to count as exposed.
    points_crs : optional
        CRS of the point coordinates (defaults to EPSG:4326).
    chunk_rows : int
        Raster rows read per stripe.

    Returns
    -------
    DataFrame — ``points`` with an ``exposed_{rp}`` column per return period,
    holding the population count where exposed and 0 elsewhere.
    """
    result = points.copy()
    population = result["population"].to_numpy(dtype=np.float32)

    grid_key = None
    order = rows_sorted = cols_sorted = None

    for return_period, raster_path in flood_rasters.items():
        with rasterio.open(raster_path) as src:
            key = (src.transform.to_gdal(), src.height, src.width, str(src.crs))
            if key != grid_key:
                # Return-period rasters normally share one grid; indices are
                # recomputed only when a raster departs from it.
                rows, cols = _pixel_indices(result, src, points_crs)
                order = np.argsort(rows, kind="stable")
                rows_sorted, cols_sorted = rows[order], cols[order]
                grid_key = key

        depths = _sample_depths(
            raster_path, rows_sorted, cols_sorted, order, chunk_rows
        )
        result[f"exposed_{return_period}"] = np.where(
            depths > threshold, population, np.float32(0.0)
        )

    return result


# ---------------------------------------------------------------------------
# Annual average affected population
# ---------------------------------------------------------------------------

def _annual_average(values: np.ndarray, return_periods) -> np.ndarray:
    """Trapezoidal integration of an exposure curve over exceedance probability."""
    poes = 1.0 / np.asarray(return_periods, dtype=float)
    return poes[-1] * values[:, -1] - _trapezoid(values, poes, axis=1)


def calculate_annual_average(
    df: pd.DataFrame,
    return_periods,
    exposed_col_prefix: str = "exposed_",
    output_col: str = "epop_ave",
) -> pd.DataFrame:
    """
    Compute the Annual Average affected Population (AAP) by vectorised
    trapezoidal integration over annual exceedance probabilities.

    Parameters
    ----------
    df : DataFrame
        Must contain ``{exposed_col_prefix}{rp}`` for every return period.
    return_periods : list of int
        Sorted ascending (shortest to longest return period).
    exposed_col_prefix : str
        Prefix of the exposure columns.
    output_col : str
        Name of the output AAP column.

    Returns
    -------
    DataFrame with the added ``{output_col}`` column.
    """
    return_periods = list(return_periods)
    cols = [f"{exposed_col_prefix}{rp}" for rp in return_periods]
    values = df[cols].fillna(0.0).to_numpy(dtype=np.float64)

    result = df.copy()
    result[output_col] = _annual_average(values, return_periods).astype(np.float32)
    return result


# ---------------------------------------------------------------------------
# Aggregation to administrative units
# ---------------------------------------------------------------------------

def aggregate_to_boundaries(
    points: pd.DataFrame,
    boundary_index: np.ndarray,
    boundaries,
    return_periods,
):
    """
    Aggregate point-level flood exposure to administrative units.

    Aggregation is a weighted bin count over the pre-computed boundary index
    (see :func:`methodology.common.exposure.assign_boundary_index`), so no
    spatial join is materialised for what can be millions of points.

    Produces one row per boundary with:
      - ``pop_tot``    total population within the unit
      - ``epop_{rp}``  exposed population at each return period
      - ``epop_ave``   Annual Average affected Population (AAP)
      - ``rwi_ave``    population-weighted mean Relative Wealth Index
                       (only when the points carry an ``rwi`` column)

    Parameters
    ----------
    points : DataFrame
        Must have ``population`` and ``exposed_{rp}`` columns.
    boundary_index : ndarray
        Positional boundary index per point, ``-1`` for points outside.
    boundaries : GeoDataFrame
        Administrative units, indexed 0..n-1.
    return_periods : list of int

    Returns
    -------
    GeoDataFrame — ``boundaries`` with the exposure columns added.
    """
    return_periods = list(return_periods)
    n_units = len(boundaries)
    inside = boundary_index >= 0
    bins = boundary_index[inside]

    def total(values):
        return np.bincount(
            bins, weights=np.asarray(values)[inside], minlength=n_units
        )[:n_units]

    result = boundaries.copy()
    result["pop_tot"] = total(points["population"].to_numpy(dtype=np.float64))

    for return_period in return_periods:
        result[f"epop_{return_period}"] = total(
            points[f"exposed_{return_period}"].to_numpy(dtype=np.float64)
        )

    # Population-weighted mean RWI — the socioeconomic axis of the bivariate map.
    if "rwi" in points.columns:
        rwi = points["rwi"].to_numpy(dtype=np.float64)
        weights = np.where(np.isnan(rwi), 0.0, points["population"].to_numpy(np.float64))
        weighted = total(np.nan_to_num(rwi) * weights)
        denominator = total(weights)
        with np.errstate(divide="ignore", invalid="ignore"):
            result["rwi_ave"] = np.where(
                denominator > 0, weighted / denominator, np.nan
            )

    exposure = result[[f"epop_{rp}" for rp in return_periods]].to_numpy(dtype=np.float64)
    result["epop_ave"] = _annual_average(exposure, return_periods)

    return result
