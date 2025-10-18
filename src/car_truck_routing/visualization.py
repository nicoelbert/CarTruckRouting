"""
Visualisierungshilfen für das Autotransporter-Demo-Projekt.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

import matplotlib.pyplot as plt

from .config import Config
from .data.generator import Depot, Location, Vehicle


@dataclass(frozen=True)
class NetworkData:
    sources: List[Location]
    hubs: List[Location]
    destinations: List[Location]
    depots: List[Depot]
    vehicles: List[Vehicle]


def load_network_data(dataset_path: Path) -> NetworkData:
    with dataset_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    sources = [Location(**item) for item in payload["sources"]]
    hubs = [Location(**item) for item in payload["handover_hubs"]]
    destinations = [Location(**item) for item in payload["destinations"]]
    depots = [Depot(**item) for item in payload.get("depots", [])]
    vehicles = [
        Vehicle(
            id=item["id"],
            source_id=item["source_id"],
            destination_id=item["destination_id"],
            handover_candidates=tuple(item.get("handover_candidates", [])),
            over_height=bool(item.get("over_height", False)),
            length_units=int(item.get("length_units", 1)),
        )
        for item in payload.get("vehicles", [])
    ]

    return NetworkData(
        sources=sources,
        hubs=hubs,
        destinations=destinations,
        vehicles=vehicles,
        depots=depots,
    )


def plot_network(
    config: Config,
    *,
    figsize: tuple[int, int] = (8, 8),
    return_figure: bool = True,
) -> plt.Figure | None:
    """
    Zeichnet das Netzwerk basierend auf dem in der Konfiguration referenzierten Datensatz.

    Args:
        config: Geladene Szenariokonfiguration.
        figsize: Größe der erzeugten Matplotlib-Figur.
        return_figure: Wenn ``True`` (Standard), wird die Figur zurückgegeben, sodass
            Jupyter sie direkt rendert. Bei ``False`` wird die Figur geschlossen, nachdem
            sie ggf. gespeichert und gezeigt wurde.
    """

    data = load_network_data(config.dataset_path)

    fig, ax = plt.subplots(figsize=figsize)

    _scatter_locations(
        ax, data.sources, marker="o", color="#1f77b4", label="Abholorte"
    )
    _scatter_locations(
        ax, data.hubs, marker="s", color="#d62728", label="Übergabehubs"
    )
    _scatter_locations(
        ax, data.destinations, marker="^", color="#2ca02c", label="Zielorte"
    )
    for depot in data.depots:
        ax.scatter(
            depot.longitude,
            depot.latitude,
            marker="*",
            color="#ff7f0e" if depot.stage == "L0" else "#9467bd",
            s=170,
            label=f"Depot {depot.stage}",
        )

    ax.set_title(f"Autotransporter-Netzwerk – {config.scenario}")
    ax.set_xlabel("Längengrad")
    ax.set_ylabel("Breitengrad")
    ax.legend(loc="best")
    ax.grid(True, alpha=0.3)

    if config.plot.annotate:
        _annotate(
            ax,
            list(data.sources)
            + list(data.hubs)
            + list(data.destinations)
            + list(data.depots),
        )

    if config.plot.output_path:
        config.plot.output_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(config.plot.output_path, dpi=150, bbox_inches="tight")

    if config.plot.show:
        plt.show()

    if return_figure:
        return fig

    plt.close(fig)
    return None


def _scatter_locations(ax, locations: Iterable[Location], **kwargs) -> None:
    latitudes = [loc.latitude for loc in locations]
    longitudes = [loc.longitude for loc in locations]
    ax.scatter(longitudes, latitudes, **kwargs)


def _annotate(ax, locations: Iterable[object]) -> None:
    for loc in locations:
        ax.annotate(
            loc.name,
            (loc.longitude, loc.latitude),
            textcoords="offset points",
            xytext=(0, 5),
            ha="center",
            fontsize=8,
        )
