"""
GAIA 2.0 — Configuration loading
=================================
Reads the YAML settings file, merges it over the built-in defaults and
normalises the optional sections so that every downstream module can assume a
stable configuration shape.

Optionality convention
----------------------
An optional input is **skipped** when its path is absent, ``null`` or an empty
string.  An optional input that *is* configured but cannot be read is an
**error** — it is reported by the preflight check before any computation
starts, so a typo never silently removes a metric from the results.
"""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "project": {
        "name": "",          # country / study-area label used in outputs and titles
        "hazard": "Flood",
    },
    "parameters": {
        "admin_level": 2,        # GADM administrative level to aggregate to
        "flood_threshold": 0.1,  # minimum flood depth (m) for a point to count as exposed
        "chunk_size": 1_000_000, # points processed per chunk in spatial queries
    },
    "paths": {
        "boundaries": None,          # required - GeoPackage of administrative boundaries
        "boundaries_layer": None,    # optional override; auto-detected from admin_level
        "population_raster": None,   # required
        "flood_maps_dir": None,      # required
        "rwi": None,                 # optional - Relative Wealth Index CSV
        "output_dir": "outputs",
    },
    "socioeconomic": {
        "poverty": None,          # optional ADM-level poverty layer
        "social_registry": None,  # optional ADM-level social registry layer
    },
}

# Fields each socioeconomic layer must declare when it is configured.
SOCIOECONOMIC_REQUIRED_FIELDS = {
    "poverty": ("rate_field",),
    "social_registry": ("persons_field", "population_field"),
}

SOCIOECONOMIC_DEFAULTS = {
    "poverty": {
        "rate_units": "percent",   # "percent" (0-100) or "fraction" (0-1)
        "label": "Poverty rate",
        "join": {"method": "spatial"},
    },
    "social_registry": {
        "label": "Social registry coverage",
        "join": {"method": "spatial"},
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` into a copy of ``base``."""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def is_configured(value) -> bool:
    """True when an optional path/section is actually set (not None / blank)."""
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    if isinstance(value, dict):
        return is_configured(value.get("path"))
    return True


def as_path(value):
    """Return a Path for a configured value, or None when it is not configured."""
    return Path(value) if is_configured(value) else None


class ConfigError(ValueError):
    """Raised when the settings file is structurally invalid."""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def load_config(path: str = "config/settings.yaml") -> dict:
    """
    Load ``path``, merge it over :data:`DEFAULT_CONFIG` and normalise the
    optional socioeconomic layers.

    Returns
    -------
    dict — the fully-resolved configuration.
    """
    config_path = Path(path)
    if not config_path.exists():
        raise ConfigError(f"Configuration file not found: {config_path}")

    with open(config_path, encoding="utf-8") as handle:
        user_cfg = yaml.safe_load(handle) or {}
    if not isinstance(user_cfg, dict):
        raise ConfigError(f"{config_path} must contain a YAML mapping at the top level.")

    cfg = _deep_merge(DEFAULT_CONFIG, user_cfg)
    cfg["socioeconomic"] = _normalise_socioeconomic(cfg.get("socioeconomic") or {})

    level = cfg["parameters"]["admin_level"]
    if not isinstance(level, int) or not 0 <= level <= 5:
        raise ConfigError(
            f"parameters.admin_level must be an integer between 0 and 5 (got {level!r})."
        )
    return cfg


def _normalise_socioeconomic(section: dict) -> dict:
    """Drop unconfigured layers, apply per-layer defaults, validate declarations."""
    normalised = {}
    for name, layer in section.items():
        if name not in SOCIOECONOMIC_REQUIRED_FIELDS:
            raise ConfigError(
                f"Unknown socioeconomic layer '{name}'. "
                f"Supported layers: {', '.join(SOCIOECONOMIC_REQUIRED_FIELDS)}."
            )
        if not is_configured(layer):
            continue
        merged = _deep_merge(SOCIOECONOMIC_DEFAULTS[name], layer)
        missing = [f for f in SOCIOECONOMIC_REQUIRED_FIELDS[name] if not merged.get(f)]
        if missing:
            raise ConfigError(
                f"socioeconomic.{name} is configured but is missing: {', '.join(missing)}."
            )
        method = (merged.get("join") or {}).get("method", "spatial")
        if method not in ("spatial", "attribute"):
            raise ConfigError(
                f"socioeconomic.{name}.join.method must be 'spatial' or 'attribute' "
                f"(got {method!r})."
            )
        if method == "attribute":
            join = merged["join"]
            for key in ("source_field", "boundary_field"):
                if not join.get(key):
                    raise ConfigError(
                        f"socioeconomic.{name}.join.method is 'attribute' but "
                        f"join.{key} is not set."
                    )
        normalised[name] = merged
    return normalised
