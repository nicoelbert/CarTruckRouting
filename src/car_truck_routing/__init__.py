"""
Toolkit for building demonstration models and data for the car-truck routing problem.
"""

from .config import Config, PlotConfig, GeneratorConfig, load_config  # noqa: F401
from .data.generator import generate_dataset_from_config  # noqa: F401

try:  # pragma: no cover - optional dependency during lightweight usage
    from .solver import load_solution  # noqa: F401
except ModuleNotFoundError as exc:  # pragma: no cover
    def load_solution(*_args, **_kwargs):  # type: ignore
        raise RuntimeError(
            "Loading solver results requires the 'pulp' package to be installed."
        ) from exc

from .visualization import plot_network, plot_solution_network  # noqa: F401
