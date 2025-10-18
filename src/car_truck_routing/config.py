"""
Configuration helpers for car-truck routing demo runs.

Configuration files are JSON documents with at minimum:
    {
        "scenario": "...",
        "dataset_path": "data/sample_locations.json"
    }

Optional nested dictionaries (e.g. ``plot``) are preserved in ``extras``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict


@dataclass(frozen=True)
class PlotConfig:
    """Plot-specific settings."""

    output_path: Path | None = None
    show: bool = False
    annotate: bool = False

    @staticmethod
    def from_dict(data: Dict[str, Any] | None, base_dir: Path) -> "PlotConfig":
        if not data:
            return PlotConfig()
        output = data.get("output_path")
        output_path = (
            _resolve_path(base_dir, output, must_exist=False) if output else None
        )
        return PlotConfig(
            output_path=output_path,
            show=bool(data.get("show", False)),
            annotate=bool(data.get("annotate", False)),
        )


@dataclass(frozen=True)
class Config:
    """Top-level configuration object."""

    scenario: str
    dataset_path: Path
    plot: PlotConfig = field(default_factory=PlotConfig)
    extras: Dict[str, Any] = field(default_factory=dict)


def load_config(path: Path) -> Config:
    """
    Load a configuration JSON file and expand relative paths.
    """

    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    scenario = raw.get("scenario", "default")
    base_dir = path.parent.resolve()

    dataset_rel = raw["dataset_path"]
    dataset_path = _resolve_path(base_dir, dataset_rel, must_exist=True)

    plot = PlotConfig.from_dict(raw.get("plot"), base_dir=base_dir)

    known_keys = {"scenario", "dataset_path", "plot"}
    extras = {key: value for key, value in raw.items() if key not in known_keys}

    return Config(
        scenario=scenario,
        dataset_path=dataset_path,
        plot=plot,
        extras=extras,
    )


def _resolve_path(base_dir: Path, value: str, *, must_exist: bool) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        if must_exist and not candidate.exists():
            raise FileNotFoundError(f"Path does not exist: {candidate}")
        return candidate

    search_order = [
        (base_dir / candidate).resolve(),
        (base_dir.parent / candidate).resolve(),
    ]

    for resolved in search_order:
        if resolved.exists() or not must_exist:
            return resolved

    raise FileNotFoundError(
        f"Could not locate path '{value}' relative to {base_dir} or {base_dir.parent}"
    )
