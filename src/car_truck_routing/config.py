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
from typing import Any, Dict, Optional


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
class GeneratorConfig:
    """Parameter set used when generating demo datasets."""

    seed: int = 42
    num_sources: int = 50
    num_destinations: int = 50
    num_handover_hubs: int = 3
    num_vehicles: int = 200
    over_height_share: float = 0.15
    long_vehicle_share: float = 0.1
    max_vehicles_per_location: Optional[int] = None
    output_path: Path | None = None

    @staticmethod
    def from_dict(
        data: Dict[str, Any] | None,
        *,
        base_dir: Path,
        default_output: Path,
    ) -> "GeneratorConfig":
        if not data:
            return GeneratorConfig(output_path=default_output)

        output_raw = data.get("output_path")
        output_path = (
            _resolve_path(base_dir, output_raw, must_exist=False)
            if output_raw
            else default_output
        )

        max_per_location = data.get("max_vehicles_per_location")
        if max_per_location is not None:
            max_per_location = int(max_per_location)

        return GeneratorConfig(
            seed=int(data.get("seed", 42)),
            num_sources=int(data.get("num_sources", 50)),
            num_destinations=int(data.get("num_destinations", 50)),
            num_handover_hubs=int(data.get("num_handover_hubs", 3)),
            num_vehicles=int(data.get("num_vehicles", 200)),
            over_height_share=float(data.get("over_height_share", 0.15)),
            long_vehicle_share=float(data.get("long_vehicle_share", 0.1)),
            max_vehicles_per_location=max_per_location,
            output_path=output_path,
        )


@dataclass(frozen=True)
class Config:
    """Top-level configuration object."""

    scenario: str
    dataset_path: Path
    plot: PlotConfig = field(default_factory=PlotConfig)
    extras: Dict[str, Any] = field(default_factory=dict)
    config_path: Path | None = None
    generator: GeneratorConfig | None = None


def load_config(path: Path) -> Config:
    """
    Load a configuration JSON file and expand relative paths.
    """

    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    scenario = raw.get("scenario", "default")
    base_dir = path.parent.resolve()

    dataset_rel = raw["dataset_path"]
    dataset_path = _resolve_path(base_dir, dataset_rel, must_exist=False)

    plot = PlotConfig.from_dict(raw.get("plot"), base_dir=base_dir)
    generator = GeneratorConfig.from_dict(
        raw.get("generator"),
        base_dir=base_dir,
        default_output=dataset_path,
    )

    if not dataset_path.exists() and raw.get("generator") is None:
        raise FileNotFoundError(
            f"Dataset path does not exist: {dataset_path}. "
            "Provide a generator configuration to allow on-demand creation."
        )

    known_keys = {"scenario", "dataset_path", "plot", "generator"}
    extras = {key: value for key, value in raw.items() if key not in known_keys}

    return Config(
        scenario=scenario,
        dataset_path=dataset_path,
        plot=plot,
        extras=extras,
        config_path=path.resolve(),
        generator=generator,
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
        if resolved.exists():
            return resolved

    if not must_exist:
        return search_order[-1]

    raise FileNotFoundError(
        f"Could not locate path '{value}' relative to {base_dir} or {base_dir.parent}"
    )
