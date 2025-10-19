"""
Visualisierungshilfen für das Autotransporter-Demo-Projekt.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import matplotlib.pyplot as plt
import matplotlib.colors as mcolors

from .config import Config
from .data.generator import Depot, Location, Vehicle

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _slugify_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") or "scenario"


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
    output_path: Optional[Path] = None,
) -> plt.Figure | None:
    """
    Zeichnet das Netzwerk basierend auf dem in der Konfiguration referenzierten Datensatz.

    Args:
        config: Geladene Szenariokonfiguration.
        figsize: Größe der erzeugten Matplotlib-Figur.
        return_figure: Wenn ``True`` (Standard), wird die Figur zurückgegeben, sodass
            Jupyter sie direkt rendert. Bei ``False`` wird die Figur geschlossen, nachdem
            sie ggf. gespeichert und gezeigt wurde.
        output_path: Optionaler Pfad für die Ausgabe. Ohne Angabe wird zuerst
            ``config.plot.output_path`` verwendet und andernfalls automatisch ein
            Ordner unter ``data/solutions/<scenario>/`` angelegt.
    """

    data = load_network_data(config.dataset_path)

    fig, ax = plt.subplots(figsize=figsize)

    _scatter_locations(ax, data.sources, marker="o", color="#1f77b4", label="Abholorte")
    _scatter_locations(ax, data.hubs, marker="s", color="#d62728", label="Übergabehubs")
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

    target_path = output_path or config.plot.output_path
    if target_path is None:
        target_path = (
            PROJECT_ROOT
            / "data"
            / "solutions"
            / _slugify_name(config.scenario)
            / "network.png"
        )

    if target_path:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(target_path, dpi=150, bbox_inches="tight")

    if config.plot.show:
        # plt.show()
        pass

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


def plot_solution_network(
    source: Config | Dict[str, object] | str | Path,
    solution: Optional[Dict[str, object]] = None,
    *,
    stage: str = "both",
    figsize: tuple[int, int] = (9, 9),
    return_figure: bool = True,
    output_path: Optional[Path] = None,
    annotate: Optional[bool] = None,
) -> plt.Figure | None:
    """
    Visualisiert die berechneten VRP-Routen für Stage 1 und/oder Stage 2.

    Args:
        source: Geladene :class:`Config`, ein Lösungs-Dict oder der Pfad zu einer gespeicherten Lösung.
        solution: Optional bereits berechnete Solver-Ausgabe (nur in Kombination mit ``Config`` sinnvoll).
        stage: ``"stage1"``, ``"stage2"`` oder ``"both"`` zur Auswahl der darzustellenden Routen.
        figsize: Matplotlib-Figurgröße.
        return_figure: Bei ``True`` wird die Figur zurückgegeben, sonst geschlossen.
        output_path: Zielpfad für die Ausgabe-Grafik. Ohne Angabe wird ein sinnvoller Standard
            aus Konfiguration bzw. Lösungsdatei verwendet.
        annotate: Optionale Überschreibung für Knoten-Beschriftungen.
    """

    stage_lower = stage.lower()
    if stage_lower not in {"stage1", "stage2", "both"}:
        raise ValueError("stage must be one of {'stage1', 'stage2', 'both'}")

    scenario: str
    dataset_path: Path
    annotate_flag: bool
    show_flag: bool
    final_output_path: Optional[Path]
    solution_data: Dict[str, object]
    config: Optional[Config]
    solution_dir: Optional[Path] = None

    if isinstance(source, Config):
        config = source
        scenario = config.scenario
        dataset_path = config.dataset_path
        show_flag = config.plot.show

        if solution is None:
            from .solver import solve as _solve

            solution_data = _solve(config)
        else:
            if isinstance(solution, (str, Path)):
                from .solver import load_solution as _load_solution

                solution_data = _load_solution(solution)
            else:
                solution_data = solution

        scenario = solution_data.get("scenario", scenario)
        dataset_override = solution_data.get("dataset_path")
        if dataset_override:
            dataset_path = Path(dataset_override)
        saved_path = solution_data.get("saved_to")
        if saved_path:
            solution_dir = Path(saved_path).parent
        show_flag = bool(solution_data.get("plot", {}).get("show", show_flag))

        annotate_flag = annotate if annotate is not None else config.plot.annotate
        final_output_path = Path(output_path) if output_path else None
        if final_output_path is None:
            stored_output = solution_data.get("plot", {}).get("solution_output_path")
            if stored_output:
                final_output_path = Path(stored_output)
            elif config.plot.output_path:
                final_output_path = (
                    config.plot.output_path.parent
                    / f"{config.plot.output_path.stem}_solution{config.plot.output_path.suffix}"
                )
    else:
        if solution is not None:
            raise ValueError("When passing a solution or path as 'source', omit the 'solution' argument.")

        config = None
        if isinstance(source, (str, Path)):
            solution_path = Path(source)
            from .solver import load_solution as _load_solution

            solution_data = _load_solution(solution_path)
            solution_dir = solution_path.parent
        elif isinstance(source, dict):
            solution_data = source
        else:
            raise TypeError("source must be a Config, solution dict, or path to a solution JSON file.")

        scenario = solution_data.get("scenario", "Unbekanntes Szenario")
        dataset_path = _resolve_dataset_path(solution_data, solution_dir=solution_dir)
        show_flag = bool(solution_data.get("plot", {}).get("show", False))
        annotate_default = bool(solution_data.get("plot", {}).get("annotate", False))
        annotate_flag = annotate if annotate is not None else annotate_default

        if output_path:
            final_output_path = Path(output_path)
        else:
            stored_output = solution_data.get("plot", {}).get("solution_output_path")
            final_output_path = Path(stored_output) if stored_output else None

    data = load_network_data(dataset_path)
    coords = _build_coordinate_lookup(data)

    fig, ax = plt.subplots(figsize=figsize)

    _scatter_locations(ax, data.sources, marker="o", color="#1f77b4", label="Abholorte", zorder=3)
    _scatter_locations(ax, data.hubs, marker="s", color="#d62728", label="Übergabehubs", zorder=4)
    _scatter_locations(ax, data.destinations, marker="^", color="#2ca02c", label="Zielorte", zorder=3)
    for depot in data.depots:
        ax.scatter(
            depot.longitude,
            depot.latitude,
            marker="*",
            color="#ff7f0e" if depot.stage == "L0" else "#9467bd",
            s=170,
            label=f"Depot {depot.stage}",
            zorder=5,
        )

    ax.set_title(f"VRP-Routen – {scenario}")
    ax.set_xlabel("Längengrad")
    ax.set_ylabel("Breitengrad")
    ax.grid(True, alpha=0.3)

    show_stage1 = stage_lower in {"stage1", "both"}
    show_stage2 = stage_lower in {"stage2", "both"}

    if show_stage1:
        _plot_routes(
            ax,
            solution_data.get("stage1", {}),
            coords,
            base_color="#1f77b4",
        )

    if show_stage2:
        _plot_routes(
            ax,
            solution_data.get("stage2", {}),
            coords,
            base_color="#2ca02c",
        )

    _finalize_legend(ax)

    if annotate_flag:
        _annotate(
            ax,
            list(data.sources)
            + list(data.hubs)
            + list(data.destinations)
            + list(data.depots),
        )

    target_path = final_output_path
    if target_path:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(target_path, dpi=150, bbox_inches="tight")

    if final_output_path is None and solution_dir is not None:
        final_output_path = solution_dir / "routes.png"

    if show_flag:
        # plt.show()
        pass

    if return_figure:
        return fig

    plt.close(fig)
    return None


def _build_coordinate_lookup(data: NetworkData) -> Dict[str, Tuple[float, float]]:
    lookup: Dict[str, Tuple[float, float]] = {}
    for loc in data.sources + data.hubs + data.destinations:
        lookup[loc.id] = (loc.longitude, loc.latitude)
    for depot in data.depots:
        lookup[depot.id] = (depot.longitude, depot.latitude)
    return lookup


def _plot_routes(ax, stage_data, coords, *, base_color: str) -> None:
    """Zeichnet die Routenverläufe für eine Stage auf die bestehende Grafik."""

    line_styles = ["-", "--", "-.", ":"]
    shade_levels = [1.0, 0.8, 0.6, 0.45]
    base_rgb = mcolors.to_rgb(base_color)
    style_cycle = [
        (shade_levels[i % len(shade_levels)], line_styles[i // len(shade_levels) % len(line_styles)])
        for i in range(len(shade_levels) * len(line_styles))
    ]
    style_cache: Dict[str, Tuple[float, str]] = {}
    style_index = 0

    for hub_payload in stage_data.values():
        for route in hub_payload.get("routes", []):
            sequence = route.get("sequence") or []
            if len(sequence) < 2:
                continue
            truck_id = route.get("truck_id", f"anon-{style_index}")
            if truck_id not in style_cache:
                style_cache[truck_id] = style_cycle[style_index % len(style_cycle)]
                style_index += 1
            shade, linestyle = style_cache[truck_id]
            line_color = _blend_with_white(base_rgb, shade)
            for start, end in zip(sequence[:-1], sequence[1:]):
                if start not in coords or end not in coords:
                    continue
                xs = [coords[start][0], coords[end][0]]
                ys = [coords[start][1], coords[end][1]]
                ax.plot(
                    xs,
                    ys,
                    color=line_color,
                    linewidth=1.6,
                    alpha=0.85,
                    linestyle=linestyle,
                    zorder=2,
                )


def _blend_with_white(rgb: Tuple[float, float, float], weight: float) -> Tuple[float, float, float]:
    weight = max(0.0, min(1.0, weight))
    return tuple(weight * component + (1 - weight) * 1.0 for component in rgb)


def _finalize_legend(ax) -> None:
    handles, labels = ax.get_legend_handles_labels()
    seen = set()
    uniq_handles = []
    uniq_labels = []
    for handle, label in zip(handles, labels):
        if label == "_nolegend_" or label in seen:
            continue
        seen.add(label)
        uniq_handles.append(handle)
        uniq_labels.append(label)
    if uniq_handles:
        ax.legend(uniq_handles, uniq_labels, loc="best")
    elif getattr(ax, "legend_", None):
        ax.legend_.remove()


def _resolve_dataset_path(solution: Dict[str, object], *, solution_dir: Optional[Path]) -> Path:
    candidates: List[Path] = []

    def _add_candidate(candidate: Optional[Path]) -> None:
        if candidate is None:
            return
        resolved = Path(candidate).resolve()
        if resolved not in candidates:
            candidates.append(resolved)

    dataset_path = solution.get("dataset_path")
    if dataset_path:
        _add_candidate(Path(dataset_path))

    dataset_rel = solution.get("dataset_rel")
    if dataset_rel:
        if solution_dir:
            _add_candidate(solution_dir / dataset_rel)
        config_dir = solution.get("config", {}).get("dir") if isinstance(solution.get("config"), dict) else None
        if config_dir:
            _add_candidate(Path(config_dir) / dataset_rel)

    dataset_repo_rel = solution.get("dataset_repo_rel")
    if dataset_repo_rel:
        _add_candidate(PROJECT_ROOT / dataset_repo_rel)

    for candidate in candidates:
        if candidate.exists():
            return candidate

    raise FileNotFoundError(
        "Datensatz für die Visualisierung konnte nicht gefunden werden. "
        "Prüfe 'dataset_path' oder 'dataset_rel' im Solution-JSON."
    )
