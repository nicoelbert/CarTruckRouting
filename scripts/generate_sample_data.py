"""
CLI helper to create sample location data for the car-truck routing demo.

Usage (from repository root):

    python scripts/generate_sample_data.py --output data/sample_locations.json

The script writes a JSON file containing sources (France), handover hubs
(border area) and destinations (Germany). Adjust counts with optional flags.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

repo_root = Path(__file__).resolve().parents[1]
src_path = repo_root / "src"
if str(src_path) not in sys.path:
    sys.path.insert(0, str(src_path))

from car_truck_routing.data.generator import (  # noqa: E402
    generate_sample_dataset,
    save_dataset,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate sample location data.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/sample_locations.json"),
        help="Target JSON file (default: data/sample_locations.json).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed used for reproducible coordinates (default: 42).",
    )
    parser.add_argument(
        "--sources",
        type=int,
        default=50,
        help="Number of French source locations to create (default: 50).",
    )
    parser.add_argument(
        "--destinations",
        type=int,
        default=50,
        help="Number of German destination locations to create (default: 50).",
    )
    parser.add_argument(
        "--hubs",
        type=int,
        default=3,
        help="Number of border handover hubs to include (default: 3).",
    )
    parser.add_argument(
        "--vehicles",
        type=int,
        default=200,
        help="Number of vehicles to synthesise (default: 200).",
    )
    parser.add_argument(
        "--over-height-share",
        type=float,
        default=0.15,
        help="Share of vehicles that must be placed on the top deck (default: 0.15).",
    )
    parser.add_argument(
        "--long-vehicle-share",
        type=float,
        default=0.10,
        help="Share of vehicles that require two length units (default: 0.10).",
    )
    parser.add_argument(
        "--max-per-location",
        type=int,
        default=None,
        help="Maximum number of vehicles per source/destination (default: unlimited).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    data = generate_sample_dataset(
        seed=args.seed,
        num_sources=args.sources,
        num_destinations=args.destinations,
        num_handover_hubs=args.hubs,
        num_vehicles=args.vehicles,
        over_height_share=args.over_height_share,
        long_vehicle_share=args.long_vehicle_share,
        max_vehicles_per_location=args.max_per_location,
    )
    save_dataset(data, args.output)
    print(
        "Wrote sample data to "
        f"{args.output} "
        f"(sources={args.sources}, hubs={args.hubs}, "
        f"destinations={args.destinations}, vehicles={args.vehicles})"
    )  # noqa: T201


if __name__ == "__main__":
    main()
