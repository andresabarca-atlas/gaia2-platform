"""
GAIA 2.0 — Common exposure utilities
=====================================
Hazard-independent building blocks:

  - :func:`raster_to_points`      population raster → tabular point layer
  - :func:`assign_rwi`            nearest Relative Wealth Index per point
  - :func:`assign_boundary_index` administrative unit per point

The point layer is a plain :class:`pandas.DataFrame` of coordinates rather than
a GeoDataFrame of shapely points.  National population grids routinely exceed
several million populated pixels, and materialising one geometry object per
pixel dominates both runtime and memory.  Coordinates are all the pipeline
needs; geometries are created transiently, in chunks, only for the two spatial
queries below.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import rasterio
import shapely
from pyproj import Transformer
from rasterio.windows import Window
from shapely import STRtree

# Metric CRS used for distance-based (nearest-neighbour) queries.
METRIC_CRS = "EPSG:3857"


def raster_to_points(raster_path: str, chunk_rows: int = 2048):
    """
    Convert a population raster to a table of populated pixel centroids.

    The raster is read in horizontal stripes so that peak memory stays
    proportional to ``chunk_rows`` rather than to the full grid — national
    100 m grids are commonly 1 GB or more as a single float32 array.

    Parameters
    ----------
    raster_path : str
        Path to a GeoTIFF population raster (e.g. WorldPop 100 m).
    chunk_rows : int
        Number of raster rows read per stripe.

    Returns
    -------
    (DataFrame, CRS)
        DataFrame with columns ``population`` (float32), ``longitude`` and
        ``latitude`` (float64, pixel centres), plus the raster's CRS.
    """
    populations, xs, ys = [], [], []

    with rasterio.open(raster_path) as src:
        nodata = src.nodata
        transform = src.transform
        crs = src.crs

        for row_start in range(0, src.height, chunk_rows):
            height = min(chunk_rows, src.height - row_start)
            block = src.read(1, window=Window(0, row_start, src.width, height))

            mask = block > 0
            if nodata is not None:
                mask &= block != nodata
            if not mask.any():
                continue

            rows, cols = np.nonzero(mask)
            x, y = rasterio.transform.xy(transform, rows + row_start, cols)
            populations.append(block[rows, cols].astype(np.float32))
            xs.append(np.asarray(x, dtype=np.float64))
            ys.append(np.asarray(y, dtype=np.float64))

    if not populations:
        raise ValueError(f"No populated pixels found in {raster_path}")

    points = pd.DataFrame(
        {
            "population": np.concatenate(populations),
            "longitude": np.concatenate(xs),
            "latitude": np.concatenate(ys),
        }
    )
    return points, crs


def _chunks(total: int, size: int):
    """Yield (start, stop) index pairs covering ``total`` items."""
    size = max(int(size), 1)
    for start in range(0, total, size):
        yield start, min(start + size, total)


def _reproject(lon, lat, src_crs, dst_crs):
    """Reproject coordinate arrays, returning them unchanged when CRS match."""
    if src_crs is None or dst_crs is None or str(src_crs) == str(dst_crs):
        return lon, lat
    transformer = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
    return transformer.transform(lon, lat)


def assign_rwi(
    points: pd.DataFrame,
    rwi_path: str,
    points_crs=None,
    chunk_size: int = 1_000_000,
) -> pd.DataFrame:
    """
    Assign the Relative Wealth Index (RWI) to each population point by
    nearest-neighbour lookup.

    The RWI grid (Meta Data for Good, ~2.4 km tiles) is coarser than a
    population raster, so each point inherits the RWI of the nearest tile
    centroid.  Distances are evaluated in a metric CRS.

    Parameters
    ----------
    points : DataFrame
        Output of :func:`raster_to_points`.
    rwi_path : str
        CSV with ``latitude``, ``longitude`` and ``rwi`` columns.
    points_crs : optional
        CRS of the point coordinates (defaults to EPSG:4326).
    chunk_size : int
        Points per nearest-neighbour query.

    Returns
    -------
    DataFrame — ``points`` with an added ``rwi`` column (float32).
    """
    rwi_df = pd.read_csv(rwi_path)
    missing = {"latitude", "longitude", "rwi"} - set(rwi_df.columns)
    if missing:
        raise ValueError(
            f"{rwi_path} is missing required column(s): {', '.join(sorted(missing))}"
        )

    src_crs = points_crs or "EPSG:4326"
    rwi_x, rwi_y = _reproject(
        rwi_df["longitude"].to_numpy(), rwi_df["latitude"].to_numpy(),
        "EPSG:4326", METRIC_CRS,
    )
    tree = STRtree(shapely.points(rwi_x, rwi_y))
    rwi_values = rwi_df["rwi"].to_numpy(dtype=np.float32)

    lon = points["longitude"].to_numpy()
    lat = points["latitude"].to_numpy()
    out = np.full(len(points), np.nan, dtype=np.float32)

    for start, stop in _chunks(len(points), chunk_size):
        x, y = _reproject(lon[start:stop], lat[start:stop], src_crs, METRIC_CRS)
        query_idx, tree_idx = tree.query_nearest(
            shapely.points(x, y), all_matches=False
        )
        out[start + query_idx] = rwi_values[tree_idx]

    result = points.copy()
    result["rwi"] = out
    return result


def assign_boundary_index(
    points: pd.DataFrame,
    boundaries,
    points_crs=None,
    chunk_size: int = 1_000_000,
) -> np.ndarray:
    """
    Locate each population point inside the administrative boundaries.

    Parameters
    ----------
    points : DataFrame
        Output of :func:`raster_to_points`.
    boundaries : GeoDataFrame
        Administrative units, indexed 0..n-1.
    points_crs : optional
        CRS of the point coordinates (defaults to EPSG:4326).
    chunk_size : int
        Points per spatial query.

    Returns
    -------
    ndarray of int32 — positional index of the containing boundary per point,
    or ``-1`` for points that fall outside every unit.
    """
    lon, lat = _reproject(
        points["longitude"].to_numpy(), points["latitude"].to_numpy(),
        points_crs or "EPSG:4326", boundaries.crs,
    )

    tree = STRtree(boundaries.geometry.values)
    out = np.full(len(points), -1, dtype=np.int32)

    for start, stop in _chunks(len(points), chunk_size):
        query_idx, tree_idx = tree.query(
            shapely.points(lon[start:stop], lat[start:stop]), predicate="within"
        )
        # np.unique keeps the first hit per point, so overlapping units resolve
        # deterministically to the lowest boundary index.
        if query_idx.size:
            _, first = np.unique(query_idx, return_index=True)
            out[start + query_idx[first]] = tree_idx[first]

    return out
