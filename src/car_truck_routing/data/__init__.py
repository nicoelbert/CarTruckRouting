"""
Data utilities for creating sample instances of the car-truck routing problem.
"""

from .generator import (  # noqa: F401
    Depot,
    Location,
    LocationDataset,
    Vehicle,
    generate_sample_dataset,
    generate_dataset_from_config,
    generate_sample_locations,
    generate_sample_vehicles,
    save_dataset,
)
