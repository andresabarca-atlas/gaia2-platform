"""
GAIA 2.0 — Flood Impact Analysis
=================================
Computes the Annual Average affected Population (AAP) due to floods at two levels:

  1. Administrative units (the level set by ``parameters.admin_level``) — for the dashboard
  2. Individual population points — for granular analysis

The country, administrative level and every input path come from the
configuration file; nothing in this script is specific to a study area.

Usage
-----
    python run_floods.py
    python run_floods.py --config config/settings.yaml
    python run_floods.py --check-only        # validate the inputs and stop

Outputs (written to paths.output_dir)
-------
    adm_flood_results.gpkg       administrative units with exposure columns
    population_points_flood.csv  point-level results (exposed points only)
    run_metadata.json            what was run, with what inputs, and what it produced
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from methodology.common import socioeconomic as socio
from methodology.common.config import ConfigError, load_config
from methodology.common.exposure import (
    assign_boundary_index,
    assign_rwi,
    raster_to_points,
)
from methodology.common.preflight import PreflightError, run_preflight
from methodology.floods.impact import (
    aggregate_to_boundaries,
    calculate_annual_average,
    sample_flood_exposure,
)

RESULTS_FILENAME = "adm_flood_results.gpkg"
POINTS_FILENAME = "population_points_flood.csv"
METADATA_FILENAME = "run_metadata.json"

# Boundary attributes carried into the results; everything else GADM ships
# (alternate spellings, native-script names) is dropped to keep the output lean.
BOUNDARY_ATTRIBUTES = ("GID_0", "COUNTRY", "TYPE_", "ENGTYPE_")


def _step(number, total, message):
    print(f"[{number}/{total}] {message}")


def _boundary_columns(boundaries, meta):
    """Identifier and label columns to carry through to the results."""
    keep = [meta["id_col"], meta["name_col"]]
    if meta["parent_name_col"]:
        keep.append(meta["parent_name_col"])
    level = meta["admin_level"]
    for column in (*BOUNDARY_ATTRIBUTES, f"TYPE_{level}", f"ENGTYPE_{level}"):
        if column in boundaries.columns and column not in keep:
            keep.append(column)
    return [c for c in dict.fromkeys(keep) if c in boundaries.columns]


def main(config_path: str = "config/settings.yaml", check_only: bool = False) -> int:
    cfg = load_config(config_path)
    paths = cfg["paths"]
    params = cfg["parameters"]
    project = cfg["project"]

    label = project.get("name") or "study area"
    print(f"\nGAIA 2.0 - {project.get('hazard', 'Flood')} impact analysis: {label}")
    print("=" * 62)

    # ------------------------------------------------------------------
    # 0. Preflight — validate every input before doing any work
    # ------------------------------------------------------------------
    print("\n[0/7] Checking input data...")
    report = run_preflight(cfg)

    if check_only:
        print("\nPreflight only - no analysis was run.")
        return 0

    boundaries = report.context["boundaries"]
    boundary_meta = report.context["boundary_meta"]
    flood_rasters = report.context["flood_rasters"]
    available = report.context["available"]
    return_periods = list(flood_rasters)

    out_dir = Path(paths["output_dir"])
    chunk_size = params["chunk_size"]

    print()

    # ------------------------------------------------------------------
    # 1. Population point layer
    # ------------------------------------------------------------------
    _step(1, 7, "Converting population raster to points...")
    points, points_crs = raster_to_points(paths["population_raster"])
    print(f"      {len(points):,} populated pixels")

    # ------------------------------------------------------------------
    # 2. Relative Wealth Index (optional)
    # ------------------------------------------------------------------
    if available["rwi"]:
        _step(2, 7, "Assigning Relative Wealth Index (nearest neighbour)...")
        points = assign_rwi(points, paths["rwi"], points_crs, chunk_size)
    else:
        _step(2, 7, "Relative Wealth Index not configured - skipping")

    # ------------------------------------------------------------------
    # 3. Locate every point in its administrative unit
    # ------------------------------------------------------------------
    _step(3, 7, f"Locating points in ADM{boundary_meta['admin_level']} units...")
    boundary_index = assign_boundary_index(points, boundaries, points_crs, chunk_size)
    outside = int((boundary_index < 0).sum())
    if outside:
        print(f"      {outside:,} points fall outside the boundaries and are excluded")

    # ------------------------------------------------------------------
    # 4. Flood exposure per return period
    # ------------------------------------------------------------------
    _step(4, 7, f"Sampling flood exposure for {len(return_periods)} return periods...")
    points = sample_flood_exposure(
        points,
        flood_rasters=flood_rasters,
        threshold=params["flood_threshold"],
        points_crs=points_crs,
    )

    # ------------------------------------------------------------------
    # 5. Annual Average affected Population
    # ------------------------------------------------------------------
    _step(5, 7, "Computing the Annual Average affected Population (AAP)...")
    points = calculate_annual_average(points, return_periods=return_periods)
    exposed_points = points[points["epop_ave"] > 0].copy()

    results = aggregate_to_boundaries(
        points[[c for c in points.columns if c != "epop_ave"]],
        boundary_index,
        boundaries[_boundary_columns(boundaries, boundary_meta) + ["geometry"]],
        return_periods,
    )

    # ------------------------------------------------------------------
    # 6. Optional socioeconomic layers
    # ------------------------------------------------------------------
    _step(6, 7, "Adding socioeconomic layers...")
    socioeconomic_summary = {}
    for name, builder in socio.BUILDERS.items():
        if not available.get(name):
            print(f"      {name}: not configured - skipped")
            continue
        results, stats = builder(results, cfg["socioeconomic"][name])
        socioeconomic_summary[name] = {
            "source": str(cfg["socioeconomic"][name]["path"]),
            "source_field": stats["source_field"],
            "label": cfg["socioeconomic"][name].get("label", name),
            "units_with_data": stats["with_data"],
            "columns": stats["columns"],
        }
        print(
            f"      {name}: {stats['with_data']}/{stats['total']} units "
            f"-> {', '.join(stats['columns'])}"
        )

    # ------------------------------------------------------------------
    # 7. Write outputs
    # ------------------------------------------------------------------
    _step(7, 7, "Writing outputs...")
    out_dir.mkdir(parents=True, exist_ok=True)
    results_path = out_dir / RESULTS_FILENAME
    points_path = out_dir / POINTS_FILENAME
    metadata_path = out_dir / METADATA_FILENAME

    results.to_file(results_path, driver="GPKG")

    point_columns = ["population", "longitude", "latitude"]
    if "rwi" in exposed_points.columns:
        point_columns.append("rwi")
    point_columns.append("epop_ave")
    exposed_points[point_columns].round(
        {"population": 3, "longitude": 6, "latitude": 6, "rwi": 4, "epop_ave": 4}
    ).to_csv(points_path, index=False)

    metadata = _build_metadata(
        cfg, boundary_meta, flood_rasters, available, socioeconomic_summary,
        results, exposed_points,
    )
    metadata_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    _print_summary(results, metadata, results_path, points_path, metadata_path)
    return 0


def _build_metadata(
    cfg, boundary_meta, flood_rasters, available, socioeconomic_summary,
    results, exposed_points,
):
    """Describe the run so the dashboard and downstream users can read it back."""
    total_population = float(results["pop_tot"].sum())
    total_aap = float(results["epop_ave"].sum())
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "project": dict(cfg["project"]),
        "admin_level": boundary_meta["admin_level"],
        "boundary_layer": boundary_meta["layer"],
        "id_column": boundary_meta["id_col"],
        "name_column": boundary_meta["name_col"],
        "parent_name_column": boundary_meta["parent_name_col"],
        "unit_count": int(len(results)),
        "return_periods": [int(rp) for rp in flood_rasters],
        "flood_threshold_m": cfg["parameters"]["flood_threshold"],
        "optional_layers": {k: bool(v) for k, v in available.items()},
        "socioeconomic": socioeconomic_summary,
        "totals": {
            "population": total_population,
            "epop_ave": total_aap,
            "share_affected_pct": (
                total_aap / total_population * 100 if total_population else None
            ),
            "exposed_points": int(len(exposed_points)),
        },
        "columns": [c for c in results.columns if c != "geometry"],
        "outputs": {
            "results": RESULTS_FILENAME,
            "points": POINTS_FILENAME,
        },
    }


def _print_summary(results, metadata, results_path, points_path, metadata_path):
    totals = metadata["totals"]
    level = metadata["admin_level"]

    print("\n-- Results ----------------------------------")
    print(f"  Total population           : {totals['population']:>13,.0f}")
    print(f"  Annual avg. affected (AAP) : {totals['epop_ave']:>13,.0f} people/year")
    if totals["share_affected_pct"] is not None:
        print(f"  AAP / total population     : {totals['share_affected_pct']:>13.2f} %")
    for column, caption in (
        ("pop_poverty", "Population in poverty     "),
        ("epop_poverty", "AAP in poverty            "),
        ("pop_registered", "Population registered     "),
        ("epop_registered", "AAP registered            "),
    ):
        if column in results.columns:
            print(f"  {caption} : {float(results[column].sum()):>13,.0f}")
    print(f"  ADM{level} units{' ' * 20}: {metadata['unit_count']:>13,}")
    print(f"  Exposed population points  : {totals['exposed_points']:>13,}")
    print(f"\n  ADM{level} results -> {results_path}")
    print(f"  Point results  -> {points_path}")
    print(f"  Run metadata   -> {metadata_path}")
    print("---------------------------------------------")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="GAIA 2.0 - Flood impact analysis")
    parser.add_argument(
        "--config",
        default="config/settings.yaml",
        help="Path to the YAML configuration file (default: config/settings.yaml)",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Run the input validation checks and exit without computing results",
    )
    args = parser.parse_args()

    try:
        sys.exit(main(args.config, args.check_only))
    except (ConfigError, PreflightError) as exc:
        print(f"\n{exc}", file=sys.stderr)
        sys.exit(1)
