"""
GAIA 2.0 — Preflight data validation
=====================================
Runs before any computation and answers one question: *will this configuration
produce the results the user expects?*

Every input declared in the settings file is opened, its structure inspected
and its geographic extent compared against the others. Anything that would
abort the run — or silently drop a metric — is reported up front, so a missing
file or a mistyped field name is never discovered forty minutes into a
national-scale run.

Statuses
--------
``OK``    the input is present and usable
``SKIP``  an optional input is not configured; its metrics will not be produced
``WARN``  usable, but something is worth checking (unusual values, reprojection)
``FAIL``  the run cannot proceed
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import transform_bounds

from methodology.common import socioeconomic as socio
from methodology.common.boundaries import BoundaryError, load_boundaries
from methodology.common.config import is_configured
from methodology.floods.impact import FloodDataError, discover_flood_rasters

OK, SKIP, WARN, FAIL = "OK", "SKIP", "WARN", "FAIL"

_SYMBOLS = {OK: "[ OK ]", SKIP: "[SKIP]", WARN: "[WARN]", FAIL: "[FAIL]"}


@dataclass
class Check:
    """A single validation result."""

    group: str
    message: str
    status: str = OK
    details: list = field(default_factory=list)


@dataclass
class PreflightReport:
    """Collected validation results plus the artefacts already loaded."""

    checks: list = field(default_factory=list)
    context: dict = field(default_factory=dict)

    def add(self, group, message, status=OK, details=None):
        self.checks.append(Check(group, message, status, list(details or [])))
        return self.checks[-1]

    @property
    def failures(self):
        return [c for c in self.checks if c.status == FAIL]

    @property
    def warnings(self):
        return [c for c in self.checks if c.status == WARN]

    def render(self) -> str:
        lines, current_group = [], None
        for check in self.checks:
            if check.group != current_group:
                current_group = check.group
                lines.append(f"\n  {current_group}")
            lines.append(f"    {_SYMBOLS[check.status]} {check.message}")
            lines.extend(f"           {detail}" for detail in check.details)
        return "\n".join(lines)


class PreflightError(RuntimeError):
    """Raised when preflight validation finds blocking problems."""


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_parameters(cfg, report):
    params = cfg["parameters"]
    threshold = params.get("flood_threshold")
    if not isinstance(threshold, (int, float)) or threshold < 0:
        report.add(
            "Parameters",
            f"flood_threshold must be a non-negative number (got {threshold!r})",
            FAIL,
        )
    else:
        report.add("Parameters", f"Flood depth threshold: {threshold} m")
    report.add(
        "Parameters", f"Administrative level: ADM{params['admin_level']}"
    )


def _check_output_dir(cfg, report):
    out_dir = Path(cfg["paths"]["output_dir"])
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        probe = out_dir / ".gaia_write_test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        report.add("Output", f"Output directory is not writable: {out_dir} ({exc})", FAIL)
        return
    free_gb = shutil.disk_usage(out_dir).free / 1e9
    status = WARN if free_gb < 2 else OK
    report.add(
        "Output",
        f"Output directory writable: {out_dir}",
        status,
        [f"{free_gb:,.1f} GB free on this volume"] if status == WARN else [],
    )


def _check_boundaries(cfg, report):
    path = cfg["paths"]["boundaries"]
    if not is_configured(path):
        report.add("Boundaries", "paths.boundaries is not set - this input is required", FAIL)
        return None, None

    try:
        boundaries, meta = load_boundaries(
            path, cfg["parameters"]["admin_level"], cfg["paths"].get("boundaries_layer")
        )
    except (BoundaryError, OSError) as exc:
        report.add("Boundaries", str(exc), FAIL)
        return None, None

    details = [
        f"layer '{meta['layer']}'" if meta["layer"] else "single-layer file",
        f"identifier column: {meta['id_col']}, name column: {meta['name_col']}",
    ]
    report.add(
        "Boundaries",
        f"{meta['count']:,} ADM{meta['admin_level']} units read from {Path(path).name}",
        OK,
        details,
    )

    duplicates = int(boundaries[meta["id_col"]].duplicated().sum())
    if duplicates:
        report.add(
            "Boundaries",
            f"{duplicates} duplicated values in {meta['id_col']} - units may be merged",
            WARN,
        )

    invalid = int((~boundaries.geometry.is_valid).sum())
    if invalid:
        report.add(
            "Boundaries",
            f"{invalid} invalid geometries; point-in-polygon results may be affected",
            WARN,
        )

    empty = int(boundaries.geometry.is_empty.sum())
    if empty:
        report.add("Boundaries", f"{empty} empty geometries will collect no population", WARN)

    return boundaries, meta


def _raster_summary(src):
    pixels = src.height * src.width
    return [
        f"{src.width:,} x {src.height:,} px, {pixels / 1e6:,.0f} M cells",
        f"CRS {src.crs}, nodata {src.nodata}, dtype {src.dtypes[0]}",
    ]


def _check_population(cfg, report, boundaries):
    path = cfg["paths"]["population_raster"]
    if not is_configured(path):
        report.add(
            "Population", "paths.population_raster is not set - this input is required", FAIL
        )
        return None

    if not Path(path).exists():
        report.add("Population", f"Population raster not found: {path}", FAIL)
        return None

    try:
        with rasterio.open(path) as src:
            details = _raster_summary(src)
            crs, bounds = src.crs, src.bounds
    except rasterio.RasterioIOError as exc:
        report.add("Population", f"Cannot open population raster: {exc}", FAIL)
        return None

    if crs is None:
        report.add("Population", f"{Path(path).name} has no CRS defined", FAIL)
        return None

    report.add("Population", f"Population raster: {Path(path).name}", OK, details)
    _check_overlap(report, "Population", "population raster", bounds, crs, boundaries)
    return bounds


def _check_overlap(report, group, label, bounds, crs, boundaries):
    """Compare a raster footprint against the boundary extent."""
    if boundaries is None:
        return
    try:
        left, bottom, right, top = transform_bounds(crs, boundaries.crs, *bounds)
    except Exception as exc:  # pragma: no cover — projection edge cases
        report.add(group, f"Could not compare the {label} extent to the boundaries ({exc})", WARN)
        return

    b_left, b_bottom, b_right, b_top = boundaries.total_bounds
    if right < b_left or left > b_right or top < b_bottom or bottom > b_top:
        report.add(
            group,
            f"The {label} does not overlap the administrative boundaries at all",
            FAIL,
            [
                f"{label}: ({left:.2f}, {bottom:.2f}) to ({right:.2f}, {top:.2f})",
                f"boundaries: ({b_left:.2f}, {b_bottom:.2f}) to ({b_right:.2f}, {b_top:.2f})",
            ],
        )
        return

    covered_x = min(right, b_right) - max(left, b_left)
    covered_y = min(top, b_top) - max(bottom, b_bottom)
    span_x = max(b_right - b_left, 1e-9)
    span_y = max(b_top - b_bottom, 1e-9)
    coverage = min(covered_x / span_x, covered_y / span_y)
    if coverage < 0.95:
        report.add(
            group,
            f"The {label} covers about {coverage:.0%} of the boundary extent - "
            f"units outside it will report zero",
            WARN,
        )


def _check_flood(cfg, report, boundaries):
    path = cfg["paths"]["flood_maps_dir"]
    if not is_configured(path):
        report.add("Flood hazard", "paths.flood_maps_dir is not set - this input is required", FAIL)
        return None

    try:
        rasters = discover_flood_rasters(path)
    except FloodDataError as exc:
        report.add("Flood hazard", str(exc), FAIL)
        return None

    report.add(
        "Flood hazard",
        f"{len(rasters)} return periods detected: {', '.join(str(rp) for rp in rasters)}",
        OK,
        [f"folders read from {path}"],
    )

    grids, first_crs, first_bounds = set(), None, None
    for return_period, raster_path in rasters.items():
        try:
            with rasterio.open(raster_path) as src:
                grids.add((src.transform.to_gdal(), src.height, src.width, str(src.crs)))
                if first_crs is None:
                    first_crs, first_bounds = src.crs, src.bounds
                if src.crs is None:
                    report.add(
                        "Flood hazard", f"RP{return_period}: {raster_path.name} has no CRS", FAIL
                    )
                if not np.issubdtype(np.dtype(src.dtypes[0]), np.floating):
                    report.add(
                        "Flood hazard",
                        f"RP{return_period}: depths stored as {src.dtypes[0]}; "
                        f"expected floating-point metres",
                        WARN,
                    )
        except rasterio.RasterioIOError as exc:
            report.add("Flood hazard", f"RP{return_period}: cannot open raster ({exc})", FAIL)

    if len(grids) > 1:
        report.add(
            "Flood hazard",
            f"Return-period rasters use {len(grids)} different grids; "
            f"pixel indices will be recomputed per raster (slower but correct)",
            WARN,
        )

    if first_crs is not None:
        _check_overlap(report, "Flood hazard", "flood rasters", first_bounds, first_crs, boundaries)

    if len(grids) == 1:
        _check_monotonicity(report, rasters, cfg["parameters"]["flood_threshold"])

    return rasters


def _check_monotonicity(report, rasters, threshold, sample_side=600):
    """
    Check that flood depth grows with the return period.

    The AAP integrates exposure over exceedance probability, which assumes a
    rarer event floods at least as much as a more frequent one. Hazard sets
    built from separate model runs sometimes break that in a small share of
    cells. The rasters are read decimated to a few hundred pixels a side, which
    is fast enough to run on every launch and precise enough to size the issue.
    """
    stack = []
    try:
        for raster_path in rasters.values():
            with rasterio.open(raster_path) as src:
                shape = (
                    min(sample_side, src.height),
                    min(sample_side, src.width),
                )
                block = src.read(1, out_shape=shape).astype(np.float32)
                if src.nodata is not None:
                    block = np.where(block == src.nodata, 0.0, block)
                stack.append(block)
    except rasterio.RasterioIOError:
        return  # opening problems are already reported by the caller

    flooded = np.stack(stack, axis=-1) > threshold
    wet = flooded.any(axis=-1)
    if not wet.any():
        report.add(
            "Flood hazard",
            f"No sampled cell exceeds the {threshold} m threshold - "
            f"check the depth units of the rasters",
            WARN,
        )
        return

    drops = (np.diff(flooded.astype(np.int8), axis=-1) < 0).any(axis=-1)
    share = drops.sum() / wet.sum()
    if share > 0.001:
        report.add(
            "Flood hazard",
            f"{share:.1%} of flooded cells stop being flooded at a longer return "
            f"period; the exposure curve is not monotonic",
            WARN,
            [
                "Source hazard sets built from separate model runs often show this.",
                "The AAP integration still runs, but treat it as a slight underestimate.",
            ],
        )
    else:
        report.add("Flood hazard", "Flood depth grows with the return period")


def _check_rwi(cfg, report):
    path = cfg["paths"].get("rwi")
    if not is_configured(path):
        report.add(
            "Relative Wealth Index",
            "Not configured - rwi_ave and the point-level wealth filter will be omitted",
            SKIP,
        )
        return False

    if not Path(path).exists():
        report.add("Relative Wealth Index", f"Configured but not found: {path}", FAIL)
        return False

    try:
        rwi = pd.read_csv(path)
    except Exception as exc:
        report.add("Relative Wealth Index", f"Cannot read {path}: {exc}", FAIL)
        return False

    missing = {"latitude", "longitude", "rwi"} - set(rwi.columns)
    if missing:
        report.add(
            "Relative Wealth Index",
            f"{Path(path).name} is missing column(s): {', '.join(sorted(missing))}",
            FAIL,
            [f"available: {', '.join(map(str, rwi.columns))}"],
        )
        return False

    values = pd.to_numeric(rwi["rwi"], errors="coerce")
    if values.notna().sum() == 0:
        report.add("Relative Wealth Index", f"{Path(path).name} has no numeric rwi values", FAIL)
        return False

    report.add(
        "Relative Wealth Index",
        f"{len(rwi):,} tiles read from {Path(path).name}",
        OK,
        [f"rwi range {values.min():.2f} to {values.max():.2f}"],
    )
    return True


def _check_socioeconomic(cfg, report, boundaries):
    """Validate the optional poverty and social registry layers."""
    available = {}
    labels = {
        "poverty": ("Poverty layer", "poverty_rate, pop_poverty and epop_poverty"),
        "social_registry": (
            "Social registry layer",
            "rs_coverage, pop_registered and epop_registered",
        ),
    }

    for name, (group, metrics) in labels.items():
        layer_cfg = cfg["socioeconomic"].get(name)
        if not layer_cfg:
            report.add(group, f"Not configured - {metrics} will be omitted", SKIP)
            available[name] = False
            continue

        fields = (
            [layer_cfg["rate_field"]]
            if name == "poverty"
            else [layer_cfg["persons_field"], layer_cfg["population_field"]]
        )
        try:
            values, stats = socio.join_layer(boundaries, layer_cfg, fields)
        except (socio.SocioeconomicError, OSError) as exc:
            report.add(group, str(exc), FAIL)
            available[name] = False
            continue

        method = (layer_cfg.get("join") or {}).get("method", "spatial")
        details = [
            f"fields: {', '.join(fields)}",
            f"join: {method} - {stats['contained']}/{stats['total']} matched directly"
            + (
                f", {stats['nearest_fallback']} by nearest unit"
                if stats["nearest_fallback"]
                else ""
            ),
        ]
        status = OK
        if stats["with_data"] == 0:
            report.add(
                group,
                f"Joined, but no unit received a value for {', '.join(fields)}",
                FAIL,
                details,
            )
            available[name] = False
            continue
        if stats["with_data"] < stats["total"]:
            status = WARN
            details.append(
                f"{stats['total'] - stats['with_data']} unit(s) will have no value"
            )

        details.extend(_value_notes(name, layer_cfg, values, fields, report, group))
        report.add(
            group,
            f"{Path(layer_cfg['path']).name}: {stats['with_data']}/{stats['total']} "
            f"units with data",
            status,
            details,
        )
        available[name] = True

    return available


def _value_notes(name, layer_cfg, values, fields, report, group):
    """Sanity-check the numeric ranges of a socioeconomic layer."""
    notes = []
    if name == "poverty":
        rate = values[fields[0]].dropna()
        units = str(layer_cfg.get("rate_units", "percent")).lower()
        notes.append(f"{fields[0]} range {rate.min():.2f} to {rate.max():.2f} ({units})")
        if units == "percent" and rate.max() <= 1.0:
            report.add(
                group,
                f"{fields[0]} never exceeds 1.0 but rate_units is 'percent' - "
                f"set rate_units: fraction if these are proportions",
                WARN,
            )
        if units == "fraction" and rate.max() > 1.0:
            report.add(
                group,
                f"{fields[0]} exceeds 1.0 but rate_units is 'fraction' - "
                f"set rate_units: percent if these are percentages",
                WARN,
            )
    else:
        persons, population = values[fields[0]], values[fields[1]]
        coverage = (persons / population.replace(0, np.nan)).dropna()
        notes.append(f"coverage ratio range {coverage.min():.2f} to {coverage.max():.2f}")
        over = int((coverage > 1.0).sum())
        if over:
            report.add(
                group,
                f"{over} unit(s) report more registered persons than population; "
                f"coverage will be clipped at 1.0",
                WARN,
            )
        zeros = int((population.fillna(0) <= 0).sum())
        if zeros:
            report.add(
                group,
                f"{zeros} unit(s) have a zero or missing {fields[1]}; "
                f"their coverage cannot be computed",
                WARN,
            )
    return notes


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_preflight(cfg: dict, verbose: bool = True) -> PreflightReport:
    """
    Validate every configured input and summarise what the run will produce.

    Returns
    -------
    PreflightReport — with ``context`` carrying the artefacts already loaded
    (``boundaries``, ``boundary_meta``, ``flood_rasters``, ``available``) so the
    pipeline does not have to read them a second time.

    Raises
    ------
    PreflightError — when any check fails.
    """
    report = PreflightReport()

    _check_parameters(cfg, report)
    _check_output_dir(cfg, report)
    boundaries, boundary_meta = _check_boundaries(cfg, report)
    _check_population(cfg, report, boundaries)
    flood_rasters = _check_flood(cfg, report, boundaries)
    has_rwi = _check_rwi(cfg, report)

    available = {"rwi": has_rwi, "poverty": False, "social_registry": False}
    if boundaries is not None:
        available.update(_check_socioeconomic(cfg, report, boundaries))
    else:
        for name in ("poverty", "social_registry"):
            if cfg["socioeconomic"].get(name):
                report.add(
                    "Socioeconomic layers",
                    f"{name}: cannot be validated because the boundaries failed to load",
                    FAIL,
                )

    report.context.update(
        boundaries=boundaries,
        boundary_meta=boundary_meta,
        flood_rasters=flood_rasters,
        available=available,
    )

    if verbose:
        print(report.render())
        print()
        _print_summary(report, available, flood_rasters)

    if report.failures:
        raise PreflightError(
            f"{len(report.failures)} preflight check(s) failed - "
            f"resolve them before running the analysis."
        )
    return report


def _print_summary(report, available, flood_rasters):
    """Print the metrics the run will produce, given what validated."""
    metrics = ["pop_tot", "epop_{rp} (per return period)", "epop_ave"]
    if available.get("rwi"):
        metrics.append("rwi_ave")
    if available.get("poverty"):
        metrics += ["poverty_rate", "pop_poverty", "epop_poverty"]
    if available.get("social_registry"):
        metrics += ["rs_coverage", "pop_registered", "epop_registered"]

    print("  Metrics this run will produce")
    for metric in metrics:
        print(f"    - {metric}")
    print(
        f"\n  {len(report.failures)} failed, {len(report.warnings)} warning(s), "
        f"{len(report.checks)} checks total."
    )
