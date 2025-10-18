"""
Sample data generator for the two-stage car-truck routing demo.

Creates synthetic locations in France (sources), Germany (destinations) and
handover hubs near the border. Vehicles are assigned randomly with deck
requirements. Everything is reproducible via an explicit seed so notebooks and
scripts can build identical demo instances.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple


@dataclass(frozen=True)
class Location:
    """Lightweight record describing a single point in the transport network."""

    id: str
    name: str
    country: str
    role: str
    latitude: float
    longitude: float

    def to_dict(self) -> Dict[str, object]:
        """Return a JSON-serialisable representation."""
        return asdict(self)


@dataclass(frozen=True)
class Depot:
    """Depot description for Stage 1 (L0) and Stage 2 (L1)."""

    id: str
    name: str
    country: str
    stage: str
    latitude: float
    longitude: float

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class Vehicle:
    """Synthetic vehicle with source/destination mapping and load requirements."""

    id: str
    source_id: str
    destination_id: str
    handover_candidates: Tuple[str, ...]
    over_height: bool
    length_units: int

    def to_dict(self) -> Dict[str, object]:
        """Return a JSON-serialisable representation."""
        return {
            "id": self.id,
            "source_id": self.source_id,
            "destination_id": self.destination_id,
            "handover_candidates": list(self.handover_candidates),
            "over_height": self.over_height,
            "length_units": self.length_units,
        }


@dataclass(frozen=True)
class LocationDataset:
    """Container grouping generated locations plus metadata."""

    sources: List[Location]
    handover_hubs: List[Location]
    destinations: List[Location]
    depots: List[Depot]
    metadata: Dict[str, object]

    def to_dict(self) -> Dict[str, object]:
        """Serialise into JSON-ready structure."""
        return {
            "sources": [loc.to_dict() for loc in self.sources],
            "handover_hubs": [loc.to_dict() for loc in self.handover_hubs],
            "destinations": [loc.to_dict() for loc in self.destinations],
            "depots": [depot.to_dict() for depot in self.depots],
            "metadata": dict(self.metadata),
        }


_FRENCH_BASE_CITIES: Sequence[Location] = (
    Location("FR_LYON", "Lyon", "FR", "base", 45.7640, 4.8357),
    Location("FR_PARIS", "Paris", "FR", "base", 48.8566, 2.3522),
    Location("FR_MARSEILLE", "Marseille", "FR", "base", 43.2965, 5.3698),
    Location("FR_BORDEAUX", "Bordeaux", "FR", "base", 44.8378, -0.5792),
    Location("FR_LILLE", "Lille", "FR", "base", 50.6292, 3.0573),
    Location("FR_NANTES", "Nantes", "FR", "base", 47.2184, -1.5536),
    Location("FR_TOURS", "Tours", "FR", "base", 47.3941, 0.6848),
    Location("FR_NICE", "Nice", "FR", "base", 43.7102, 7.2620),
    Location("FR_RENNES", "Rennes", "FR", "base", 48.1173, -1.6778),
    Location("FR_TOULOUSE", "Toulouse", "FR", "base", 43.6047, 1.4442),
)

_GERMAN_BASE_CITIES: Sequence[Location] = (
    Location("DE_BERLIN", "Berlin", "DE", "base", 52.5200, 13.4050),
    Location("DE_MUNICH", "Munich", "DE", "base", 48.1351, 11.5820),
    Location("DE_HAMBURG", "Hamburg", "DE", "base", 53.5511, 9.9937),
    Location("DE_FRANKFURT", "Frankfurt", "DE", "base", 50.1109, 8.6821),
    Location("DE_COLOGNE", "Cologne", "DE", "base", 50.9375, 6.9603),
    Location("DE_STUTTGART", "Stuttgart", "DE", "base", 48.7758, 9.1829),
    Location("DE_DUESSELDORF", "Duesseldorf", "DE", "base", 51.2277, 6.7735),
    Location("DE_LEIPZIG", "Leipzig", "DE", "base", 51.3397, 12.3731),
    Location("DE_DRESDEN", "Dresden", "DE", "base", 51.0504, 13.7373),
    Location("DE_HANNOVER", "Hannover", "DE", "base", 52.3759, 9.7320),
)

_FR_LAT_RANGE = (41.0, 51.5)
_FR_LON_RANGE = (-5.0, 9.5)
_DE_LAT_RANGE = (47.0, 55.1)
_DE_LON_RANGE = (5.5, 15.5)


def generate_sample_locations(
    *,
    seed: int = 42,
    num_sources: int = 50,
    num_destinations: int = 50,
    num_handover_hubs: int = 3,
) -> LocationDataset:
    """
    Build sample sources, handover hubs and destinations (without vehicles).

    Args:
        seed: Random seed to make the pseudo-random positions reproducible.
        num_sources: Number of French source locations to create.
        num_destinations: Number of German destination locations to create.
        num_handover_hubs: Number of cross-border hubs; defaults to 3.
    """

    rng = random.Random(seed)
    return _build_location_dataset(
        rng=rng,
        seed=seed,
        num_sources=num_sources,
        num_destinations=num_destinations,
        num_handover_hubs=num_handover_hubs,
    )


def generate_sample_vehicles(
    *,
    rng: random.Random,
    sources: Sequence[Location],
    destinations: Sequence[Location],
    hubs: Sequence[Location],
    count: int = 200,
    over_height_share: float = 0.15,
    long_vehicle_share: float = 0.1,
) -> List[Vehicle]:
    """
    Create synthetic vehicles with random source/destination assignments.

    Args:
        rng: Shared random generator for reproducibility.
        sources: Location objects eligible as pickup nodes.
        destinations: Location objects eligible as drop-off nodes.
        hubs: Available handover hubs; used to define candidate set.
        count: Number of vehicles to create.
        over_height_share: Approximate fraction requiring top deck.
        long_vehicle_share: Approximate fraction that needs two length units.
    """

    hub_ids = tuple(h.id for h in hubs)
    vehicles: List[Vehicle] = []
    for idx in range(count):
        source = rng.choice(sources)
        destination = rng.choice(destinations)
        over_height = rng.random() < over_height_share
        length_units = 2 if rng.random() < long_vehicle_share else 1
        vehicle = Vehicle(
            id=f"VEH_{idx + 1:04d}",
            source_id=source.id,
            destination_id=destination.id,
            handover_candidates=hub_ids,
            over_height=over_height,
            length_units=length_units,
        )
        vehicles.append(vehicle)
    return vehicles


def generate_sample_dataset(
    *,
    seed: int = 42,
    num_sources: int = 50,
    num_destinations: int = 50,
    num_handover_hubs: int = 3,
    num_vehicles: int = 200,
    over_height_share: float = 0.15,
    long_vehicle_share: float = 0.1,
) -> Dict[str, object]:
    """
    Produce a combined dataset (locations + vehicles) for quick demos.

    Returns:
        Dictionary with keys ``sources``, ``handover_hubs``, ``destinations``,
        ``vehicles`` and ``metadata``.
    """

    rng = random.Random(seed)
    location_dataset = _build_location_dataset(
        rng=rng,
        seed=seed,
        num_sources=num_sources,
        num_destinations=num_destinations,
        num_handover_hubs=num_handover_hubs,
    )
    vehicles = generate_sample_vehicles(
        rng=rng,
        sources=location_dataset.sources,
        destinations=location_dataset.destinations,
        hubs=location_dataset.handover_hubs,
        count=num_vehicles,
        over_height_share=over_height_share,
        long_vehicle_share=long_vehicle_share,
    )
    dataset = location_dataset.to_dict()
    dataset["vehicles"] = [vehicle.to_dict() for vehicle in vehicles]
    dataset["metadata"].update(
        {
            "num_vehicles": num_vehicles,
            "over_height_share": over_height_share,
            "long_vehicle_share": long_vehicle_share,
        }
    )
    return dataset


def save_dataset(data: Dict[str, object], output_path: Path) -> None:
    """Write generated data to ``output_path`` as JSON with indentation."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)


def _generate_locations_for_country(
    *,
    rng: random.Random,
    count: int,
    base_cities: Sequence[Location],
    lat_range: Sequence[float],
    lon_range: Sequence[float],
    id_prefix: str,
    role: str,
) -> List[Location]:
    locations: List[Location] = []
    for idx in range(count):
        base = base_cities[idx % len(base_cities)]
        group_index = idx // len(base_cities) + 1
        jitter_lat = rng.uniform(-0.6, 0.6)
        jitter_lon = rng.uniform(-0.9, 0.9)
        latitude = _clamp(base.latitude + jitter_lat, lat_range)
        longitude = _clamp(base.longitude + jitter_lon, lon_range)
        location = Location(
            id=f"{id_prefix}_{idx + 1:03d}",
            name=f"{base.name} Area {group_index:02d}",
            country=base.country,
            role=role,
            latitude=round(latitude, 6),
            longitude=round(longitude, 6),
        )
        locations.append(location)
    return locations


def _generate_handover_hubs(num_hubs: int) -> List[Location]:
    predefined: Iterable[Location] = (
        Location(
            id="HUB_STRASBOURG",
            name="Strasbourg/Kehl Hub",
            country="FR-DE",
            role="handover",
            latitude=48.5789,
            longitude=7.7518,
        ),
        Location(
            id="HUB_SAARBRUCKEN",
            name="Saarbrücken/Saarlouis Hub",
            country="FR-DE",
            role="handover",
            latitude=49.2994,
            longitude=6.7410,
        ),
        Location(
            id="HUB_BASEL",
            name="Basel/Weil am Rhein Hub",
            country="FR-DE",
            role="handover",
            latitude=47.5937,
            longitude=7.6075,
        ),
    )
    hubs = list(predefined)[:num_hubs]
    if len(hubs) < num_hubs:
        raise ValueError(
            "Requested more handover hubs than predefined examples are available."
        )
    return hubs


def _generate_depots() -> List[Depot]:
    return [
        Depot(
            id="DEPOT_L0",
            name="Depot L0 (Frankreich)",
            country="FR",
            stage="L0",
            latitude=47.3220,
            longitude=5.0415,
        ),
        Depot(
            id="DEPOT_L1",
            name="Depot L1 (Deutschland)",
            country="DE",
            stage="L1",
            latitude=50.1109,
            longitude=8.6821,
        ),
    ]


def _build_location_dataset(
    *,
    rng: random.Random,
    seed: int,
    num_sources: int,
    num_destinations: int,
    num_handover_hubs: int,
) -> LocationDataset:
    sources = _generate_locations_for_country(
        rng=rng,
        count=num_sources,
        base_cities=_FRENCH_BASE_CITIES,
        lat_range=_FR_LAT_RANGE,
        lon_range=_FR_LON_RANGE,
        id_prefix="FR_SRC",
        role="source",
    )
    destinations = _generate_locations_for_country(
        rng=rng,
        count=num_destinations,
        base_cities=_GERMAN_BASE_CITIES,
        lat_range=_DE_LAT_RANGE,
        lon_range=_DE_LON_RANGE,
        id_prefix="DE_DST",
        role="destination",
    )
    hubs = _generate_handover_hubs(num_handover_hubs)
    depots = _generate_depots()
    metadata = {
        "seed": seed,
        "num_sources": num_sources,
        "num_handover_hubs": num_handover_hubs,
        "num_destinations": num_destinations,
    }
    return LocationDataset(
        sources=list(sources),
        handover_hubs=list(hubs),
        destinations=list(destinations),
        depots=depots,
        metadata=metadata,
    )


def _clamp(value: float, value_range: Sequence[float]) -> float:
    lower, upper = value_range
    return min(max(value, lower), upper)
