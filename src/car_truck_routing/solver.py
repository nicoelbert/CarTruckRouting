"""
Zweistufiger Autotransporter-Solver mit klarer Aufgabenteilung.

Vorgehen:
1. Fahrzeuge werden heuristisch einem Übergabehup zugeordnet
   (minimale Gesamtstrecke Quelle → Hub → Ziel, leichte Kapazitätsbalancierung).
2. Stage 1 und Stage 2 werden getrennt als klassische VRPs modelliert
   (MTZ-basierte Formulierung je Hub). Damit schrumpft der Suchraum drastisch.
3. Für jede Teilaufgabe kommt PuLP mit CBC zum Einsatz. Ergebnisse werden gesammelt,
   zu einer Gesamtlösung zusammengefasst und ausführlich geloggt.

Die Implementierung ist bewusst Schritt für Schritt kommentiert, sodass Leser:innen
auch ohne tieferes LP/IP-Wissen folgen können.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pulp

from .config import Config, PlotConfig
from .data.generator import Depot, Location, Vehicle


# --------------------------------------------------------------------------- #
# Datenzugriff und Distanzfunktionen                                          #
# --------------------------------------------------------------------------- #


def _load_dataset(
    dataset_path: Path,
) -> Tuple[List[Location], List[Location], List[Location], List[Depot], List[Vehicle]]:
    """Liest den JSON-Datensatz ein und wandelt ihn in Dataclasses um."""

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
    return sources, hubs, destinations, depots, vehicles


def _haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Berechnet Luftlinienentfernungen zwischen zwei Koordinaten in Kilometern."""

    radius = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return radius * c


# --------------------------------------------------------------------------- #
# Hilfsstrukturen                                                              #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CustomerDemand:
    """Aggregierte Nachfrage eines Standortes in Längeneinheiten."""

    location: Location
    demand: int


@dataclass(frozen=True)
class RouteResult:
    """Repräsentiert eine gefundene Truck-Route."""

    truck_id: str
    sequence: List[str]
    distance: float


@dataclass(frozen=True)
class StageResult:
    """Speichert Ergebnisdaten einer Stage (Stage 1 oder Stage 2)."""

    status: str
    objective: float
    routes: List[RouteResult]


# --------------------------------------------------------------------------- #
# Hub-Zuordnung und Demand-Aggregation                                        #
# --------------------------------------------------------------------------- #


def _assign_hubs(
    vehicles: Sequence[Vehicle],
    sources: Sequence[Location],
    hubs: Sequence[Location],
    destinations: Sequence[Location],
    log,
) -> Dict[str, str]:
    """
    Ordnet jedes Fahrzeug heuristisch einem Hub zu.

    Kostenmaß: Distanz Quelle → Hub + Hub → Ziel.
    Zusätzlich sorgt ein leichter Kapazitätsterm für ausgeglichene Hub-Last.
    """

    if not hubs:
        raise ValueError("Keine Übergabehubs im Datensatz vorhanden.")

    # Schneller Zugriff auf Koordinaten je Standort.
    source_lookup = {loc.id: loc for loc in sources}
    destination_lookup = {loc.id: loc for loc in destinations}
    hub_lookup = {loc.id: loc for loc in hubs}

    total_demand = sum(vehicle.length_units for vehicle in vehicles)
    target_per_hub = total_demand / len(hubs)
    log(f"Gesamtnachfrage {total_demand} Stellplätze → ca. {target_per_hub:.1f} pro Hub.")

    hub_loads: Dict[str, float] = {hub.id: 0.0 for hub in hubs}
    assignments: Dict[str, str] = {}

    # Fahrzeuge nach absteigender Nachfrage sortieren.
    vehicles_sorted = sorted(vehicles, key=lambda v: v.length_units, reverse=True)

    for vehicle in vehicles_sorted:
        source_loc = source_lookup[vehicle.source_id]
        destination_loc = destination_lookup[vehicle.destination_id]
        candidates = vehicle.handover_candidates or tuple(hub_lookup.keys())

        best_hub = None
        best_score = float("inf")

        for hub_id in candidates:
            hub_loc = hub_lookup[hub_id]
            base_cost = _haversine(
                source_loc.latitude, source_loc.longitude, hub_loc.latitude, hub_loc.longitude
            )
            base_cost += _haversine(
                hub_loc.latitude, hub_loc.longitude, destination_loc.latitude, destination_loc.longitude
            )
            # Penalty term, falls ein Hub schon stark ausgelastet ist.
            load_penalty = (hub_loads[hub_id] / max(1.0, target_per_hub)) * 50.0
            score = base_cost + load_penalty
            if score < best_score:
                best_score = score
                best_hub = hub_id

        if best_hub is None:
            raise ValueError("Kein zulässiger Hub für Fahrzeug gefunden.")

        assignments[vehicle.id] = best_hub
        hub_loads[best_hub] += vehicle.length_units

    log(
        "Hub-Zuordnung abgeschlossen: "
        + ", ".join(f"{hub_id} → {hub_loads[hub_id]:.1f} Einheiten" for hub_id in hub_loads)
    )
    return assignments


def _aggregate_demands_by_location(
    vehicles: Sequence[Vehicle],
    hub_assignment: Dict[str, str],
    location_lookup: Dict[str, Location],
    hub_id: str,
    attribute: str,
) -> Dict[str, CustomerDemand]:
    """
    Summiert die Nachfrage (Längeneinheiten) pro Standort, gefiltert auf einen Hub.

    Args:
        vehicles: alle Fahrzeuge.
        hub_assignment: Mapping Fahrzeug → Hub.
        location_lookup: Dict Standort-ID → Location-Dataclass.
        hub_id: betrachteter Hub.
        attribute: 'source_id' für Stage 1, 'destination_id' für Stage 2.
    """

    demands: Dict[str, int] = {}
    for vehicle in vehicles:
        if hub_assignment[vehicle.id] != hub_id:
            continue
        node_id = getattr(vehicle, attribute)
        demands[node_id] = demands.get(node_id, 0) + vehicle.length_units

    return {
        node_id: CustomerDemand(location=location_lookup[node_id], demand=demand)
        for node_id, demand in demands.items()
    }


def _generate_trucks_for_hub(stage_label: str, hub_id: str, total_demand: int) -> List[Dict[str, object]]:
    """
    Erzeugt eine minimale Flotte an Trucks (Kapazität 8 und 4), um die Nachfrage abdecken.
    """

    if total_demand <= 0:
        return []

    trucks: List[Dict[str, object]] = []
    remaining = total_demand
    truck_idx = 1
    while remaining > 0:
        capacity = 8 if remaining > 4 else 4
        trucks.append(
            {
                "id": f"{stage_label}_H{hub_id}_TRUCK_{truck_idx}",
                "capacity": capacity,
            }
        )
        remaining -= capacity
        truck_idx += 1
    return trucks


# --------------------------------------------------------------------------- #
# VRP-Teilprobleme (Stage 1 und Stage 2)                                      #
# --------------------------------------------------------------------------- #


def _solve_stage1_for_hub(
    hub: Location,
    depot: Depot,
    customers: Dict[str, CustomerDemand],
    trucks: List[Dict[str, object]],
    log,
    cbc_log: bool,
) -> StageResult:
    """
    Löst ein Stage-1-VRP (Depot L0 → Quellen → Hub → Depot L0) für einen Hub.
    """

    if not customers:
        log(f"Hub {hub.id}: keine Fahrzeuge zu bedienen.")
        return StageResult(status="Trivial", objective=0.0, routes=[])

    log(f"Hub {hub.id}: starte Stage-1-VRP mit {len(customers)} Quellen und {len(trucks)} Trucks.")

    model = pulp.LpProblem(f"Stage1_{hub.id}", pulp.LpMinimize)

    truck_ids = [truck["id"] for truck in trucks]
    customer_ids = list(customers.keys())
    num_customers = len(customer_ids)

    # Koordinaten für Distanzberechnung.
    coords = {
        depot.id: (depot.latitude, depot.longitude),
        hub.id: (hub.latitude, hub.longitude),
        **{cust_id: (cust.location.latitude, cust.location.longitude) for cust_id, cust in customers.items()},
    }

    def dist(i: str, j: str) -> float:
        lat_i, lon_i = coords[i]
        lat_j, lon_j = coords[j]
        return _haversine(lat_i, lon_i, lat_j, lon_j)

    # Erlaubte Kantenstruktur (Depot -> Quelle, Quelle -> Quelle, Quelle -> Hub, Hub -> Depot).
    arcs: List[Tuple[str, str]] = []
    for cust in customer_ids:
        arcs.append((depot.id, cust))
        for other in customer_ids:
            if cust == other:
                continue
            arcs.append((cust, other))
        arcs.append((cust, hub.id))
    arcs.append((hub.id, depot.id))

    x = pulp.LpVariable.dicts(
        f"x_stage1_{hub.id}",
        (truck_ids, [f"{i}->{j}" for i, j in arcs]),
        lowBound=0,
        upBound=1,
        cat="Binary",
    )
    use = pulp.LpVariable.dicts(f"use_stage1_{hub.id}", truck_ids, 0, 1, cat="Binary")
    mtz = pulp.LpVariable.dicts(
        f"mtz_stage1_{hub.id}",
        (truck_ids, customer_ids),
        lowBound=0,
        upBound=num_customers,
        cat="Continuous",
    )

    # Zielfunktion (Streckensumme).
    model += pulp.lpSum(
        dist(i, j) * x[truck_id][f"{i}->{j}"]
        for truck_id in truck_ids
        for (i, j) in arcs
    )

    # Depotbedingungen.
    for truck_id in truck_ids:
        model += (
            pulp.lpSum(x[truck_id][f"{depot.id}->{cust}"] for cust in customer_ids)
            == use[truck_id]
        )
        model += x[truck_id][f"{hub.id}->{depot.id}"] == use[truck_id]
        model += (
            pulp.lpSum(x[truck_id][f"{cust}->{hub.id}"] for cust in customer_ids)
            == use[truck_id]
        )

    # Kundenfluss (Ein- und Ausgänge gleichen sich je Truck).
    for truck_id in truck_ids:
        for cust in customer_ids:
            incoming = (
                x[truck_id][f"{depot.id}->{cust}"]
                + pulp.lpSum(x[truck_id][f"{other}->{cust}"] for other in customer_ids if other != cust)
            )
            outgoing = (
                pulp.lpSum(x[truck_id][f"{cust}->{other}"] for other in customer_ids if other != cust)
                + x[truck_id][f"{cust}->{hub.id}"]
            )
            model += incoming == outgoing

    # Jeder Kunde genau einmal bedienen.
    for cust in customer_ids:
        model += (
            pulp.lpSum(
                x[truck_id][f"{depot.id}->{cust}"]
                + pulp.lpSum(x[truck_id][f"{other}->{cust}"] for other in customer_ids if other != cust)
                for truck_id in truck_ids
            )
            == 1
        )

    # Kapazitätsgrenzen je Truck.
    for truck in trucks:
        truck_id = truck["id"]
        capacity = truck["capacity"]
        load = pulp.lpSum(
            customers[cust].demand
            * (
                pulp.lpSum(x[truck_id][f"{cust}->{other}"] for other in customer_ids if other != cust)
                + x[truck_id][f"{cust}->{hub.id}"]
            )
            for cust in customer_ids
        )
        model += load <= capacity

    # Subtour-Eliminierung (MTZ).
    for truck_id in truck_ids:
        for cust in customer_ids:
            outgoing_sum = (
                pulp.lpSum(x[truck_id][f"{cust}->{other}"] for other in customer_ids if other != cust)
                + x[truck_id][f"{cust}->{hub.id}"]
            )
            model += mtz[truck_id][cust] >= outgoing_sum
            model += mtz[truck_id][cust] <= num_customers * outgoing_sum
        for i in customer_ids:
            for j in customer_ids:
                if i == j:
                    continue
                model += (
                    mtz[truck_id][i]
                    - mtz[truck_id][j]
                    + num_customers * x[truck_id][f"{i}->{j}"]
                    <= num_customers - 1
                )

    solver = pulp.PULP_CBC_CMD(msg=cbc_log)
    start = time.perf_counter()
    model.solve(solver)
    solve_time = time.perf_counter() - start
    status = pulp.LpStatus[model.status]
    log(f"Hub {hub.id}: CBC-Status {status} (Stage 1, Dauer {solve_time:.2f}s).")

    if status not in {"Optimal", "Feasible"}:
        return StageResult(status=status, objective=float("nan"), routes=[])

    # Routen extrahieren.
    routes: List[RouteResult] = []
    total_distance = 0.0
    for truck in trucks:
        truck_id = truck["id"]
        if use[truck_id].value() < 0.5:
            continue

        # Kanten mit Wert 1 sammeln.
        arc_map: Dict[str, str] = {}
        for (i, j) in arcs:
            if x[truck_id][f"{i}->{j}"].value() > 0.5:
                arc_map[i] = j

        seq = [depot.id]
        current = depot.id
        distance = 0.0
        while current != depot.id or len(seq) == 1:
            next_node = arc_map.get(current)
            if next_node is None:
                break
            seq.append(next_node)
            distance += dist(current, next_node)
            current = next_node
            if current == depot.id:
                break

        routes.append(RouteResult(truck_id=truck_id, sequence=seq, distance=distance))
        total_distance += distance

    return StageResult(status=status, objective=total_distance, routes=routes)


def _solve_stage2_for_hub(
    hub: Location,
    depot: Depot,
    customers: Dict[str, CustomerDemand],
    trucks: List[Dict[str, object]],
    log,
    cbc_log: bool,
) -> StageResult:
    """
    Löst ein Stage-2-VRP (Depot L1 → Hub → Ziele → Depot L1) für einen Hub.
    """

    if not customers:
        log(f"Hub {hub.id}: keine Fahrzeuge für Stage 2.")
        return StageResult(status="Trivial", objective=0.0, routes=[])

    log(f"Hub {hub.id}: starte Stage-2-VRP mit {len(customers)} Zielen und {len(trucks)} Trucks.")

    model = pulp.LpProblem(f"Stage2_{hub.id}", pulp.LpMinimize)

    truck_ids = [truck["id"] for truck in trucks]
    customer_ids = list(customers.keys())
    num_customers = len(customer_ids)

    coords = {
        depot.id: (depot.latitude, depot.longitude),
        hub.id: (hub.latitude, hub.longitude),
        **{cust_id: (cust.location.latitude, cust.location.longitude) for cust_id, cust in customers.items()},
    }

    def dist(i: str, j: str) -> float:
        lat_i, lon_i = coords[i]
        lat_j, lon_j = coords[j]
        return _haversine(lat_i, lon_i, lat_j, lon_j)

    # Erlaubte Kanten: Depot -> Hub, Hub -> Ziel, Ziel -> Ziel, Ziel -> Depot.
    arcs: List[Tuple[str, str]] = [(depot.id, hub.id)]
    for cust in customer_ids:
        arcs.append((hub.id, cust))
        for other in customer_ids:
            if cust == other:
                continue
            arcs.append((cust, other))
        arcs.append((cust, depot.id))

    x = pulp.LpVariable.dicts(
        f"x_stage2_{hub.id}",
        (truck_ids, [f"{i}->{j}" for i, j in arcs]),
        lowBound=0,
        upBound=1,
        cat="Binary",
    )
    use = pulp.LpVariable.dicts(f"use_stage2_{hub.id}", truck_ids, 0, 1, cat="Binary")
    mtz = pulp.LpVariable.dicts(
        f"mtz_stage2_{hub.id}",
        (truck_ids, customer_ids),
        lowBound=0,
        upBound=num_customers,
        cat="Continuous",
    )

    model += pulp.lpSum(
        dist(i, j) * x[truck_id][f"{i}->{j}"]
        for truck_id in truck_ids
        for (i, j) in arcs
    )

    for truck_id in truck_ids:
        model += x[truck_id][f"{depot.id}->{hub.id}"] == use[truck_id]
        model += (
            pulp.lpSum(x[truck_id][f"{hub.id}->{cust}"] for cust in customer_ids)
            == use[truck_id]
        )
        model += (
            pulp.lpSum(x[truck_id][f"{cust}->{depot.id}"] for cust in customer_ids)
            == use[truck_id]
        )

    for truck_id in truck_ids:
        for cust in customer_ids:
            incoming = (
                x[truck_id][f"{hub.id}->{cust}"]
                + pulp.lpSum(x[truck_id][f"{other}->{cust}"] for other in customer_ids if other != cust)
            )
            outgoing = (
                pulp.lpSum(x[truck_id][f"{cust}->{other}"] for other in customer_ids if other != cust)
                + x[truck_id][f"{cust}->{depot.id}"]
            )
            model += incoming == outgoing

    for cust in customer_ids:
        model += (
            pulp.lpSum(
                x[truck_id][f"{hub.id}->{cust}"]
                + pulp.lpSum(x[truck_id][f"{other}->{cust}"] for other in customer_ids if other != cust)
                for truck_id in truck_ids
            )
            == 1
        )

    for truck in trucks:
        truck_id = truck["id"]
        capacity = truck["capacity"]
        load = pulp.lpSum(
            customers[cust].demand
            * (
                pulp.lpSum(x[truck_id][f"{cust}->{other}"] for other in customer_ids if other != cust)
                + x[truck_id][f"{cust}->{depot.id}"]
            )
            for cust in customer_ids
        )
        model += load <= capacity

    for truck_id in truck_ids:
        for cust in customer_ids:
            outgoing_sum = (
                pulp.lpSum(x[truck_id][f"{cust}->{other}"] for other in customer_ids if other != cust)
                + x[truck_id][f"{cust}->{depot.id}"]
            )
            model += mtz[truck_id][cust] >= outgoing_sum
            model += mtz[truck_id][cust] <= num_customers * outgoing_sum
        for i in customer_ids:
            for j in customer_ids:
                if i == j:
                    continue
                model += (
                    mtz[truck_id][i]
                    - mtz[truck_id][j]
                    + num_customers * x[truck_id][f"{i}->{j}"]
                    <= num_customers - 1
                )

    solver = pulp.PULP_CBC_CMD(msg=cbc_log)
    start = time.perf_counter()
    model.solve(solver)
    solve_time = time.perf_counter() - start
    status = pulp.LpStatus[model.status]
    log(f"Hub {hub.id}: CBC-Status {status} (Stage 2, Dauer {solve_time:.2f}s).")

    if status not in {"Optimal", "Feasible"}:
        return StageResult(status=status, objective=float("nan"), routes=[])

    routes: List[RouteResult] = []
    total_distance = 0.0
    for truck in trucks:
        truck_id = truck["id"]
        if use[truck_id].value() < 0.5:
            continue

        arc_map: Dict[str, str] = {}
        for (i, j) in arcs:
            if x[truck_id][f"{i}->{j}"].value() > 0.5:
                arc_map[i] = j

        seq = [depot.id]
        current = depot.id
        distance = 0.0
        while True:
            next_node = arc_map.get(current)
            if next_node is None:
                break
            seq.append(next_node)
            distance += dist(current, next_node)
            current = next_node
            if current == depot.id:
                break
        routes.append(RouteResult(truck_id=truck_id, sequence=seq, distance=distance))
        total_distance += distance

    return StageResult(status=status, objective=total_distance, routes=routes)


# --------------------------------------------------------------------------- #
# Gesamtsolver                                                                #
# --------------------------------------------------------------------------- #


def solve(config: Config) -> Dict[str, object]:
    """Orchestriert Hub-Zuordnung und Stage-Lösungen."""

    solver_options = config.extras.get("solver", {}) if config.extras else {}
    log_progress = bool(solver_options.get("log_progress", False))
    cbc_log = bool(solver_options.get("cbc_log", False))

    def _log(message: str) -> None:
        if log_progress:
            print(f"[Solver] {message}")

    start_time = time.perf_counter()
    _log("Daten werden geladen …")
    sources, hubs, destinations, depots, vehicles = _load_dataset(config.dataset_path)

    depot_lookup = {depot.stage: depot for depot in depots}
    depot_stage1 = depot_lookup.get("L0")
    depot_stage2 = depot_lookup.get("L1")
    if depot_stage1 is None or depot_stage2 is None:
        raise ValueError("Datensatz benötigt Depot L0 und Depot L1.")

    _log(
        f"{len(vehicles)} Fahrzeuge, {len(sources)} Abholorte, "
        f"{len(destinations)} Zielorte, {len(hubs)} Hubs geladen."
    )

    # 1) Hub-Zuordnung.
    hub_assignment = _assign_hubs(vehicles, sources, hubs, destinations, _log)

    # 2a) Stage 1 lösen (pro Hub VRP auf Quellen).
    sources_lookup = {loc.id: loc for loc in sources}
    stage1_results: Dict[str, StageResult] = {}
    stage1_total = 0.0

    for hub in hubs:
        customers = _aggregate_demands_by_location(
            vehicles, hub_assignment, sources_lookup, hub.id, "source_id"
        )
        total_demand = sum(cd.demand for cd in customers.values())
        trucks = _generate_trucks_for_hub("STAGE1", hub.id, total_demand)
        result = _solve_stage1_for_hub(hub, depot_stage1, customers, trucks, _log, cbc_log)
        stage1_results[hub.id] = result
        if result.status in {"Optimal", "Feasible"}:
            stage1_total += result.objective

    # 2b) Stage 2 lösen (pro Hub VRP auf Ziele).
    destinations_lookup = {loc.id: loc for loc in destinations}
    stage2_results: Dict[str, StageResult] = {}
    stage2_total = 0.0

    for hub in hubs:
        customers = _aggregate_demands_by_location(
            vehicles, hub_assignment, destinations_lookup, hub.id, "destination_id"
        )
        total_demand = sum(cd.demand for cd in customers.values())
        trucks = _generate_trucks_for_hub("STAGE2", hub.id, total_demand)
        result = _solve_stage2_for_hub(hub, depot_stage2, customers, trucks, _log, cbc_log)
        stage2_results[hub.id] = result
        if result.status in {"Optimal", "Feasible"}:
            stage2_total += result.objective

    total_objective = stage1_total + stage2_total
    _log(
        f"Stage 1 Gesamtkosten: {stage1_total:.2f}, "
        f"Stage 2 Gesamtkosten: {stage2_total:.2f}, "
        f"Total: {total_objective:.2f}"
    )
    _log(f"Gesamtlaufzeit: {time.perf_counter() - start_time:.2f}s.")

    return {
        "scenario": config.scenario,
        "hub_assignment": hub_assignment,
        "stage1": {
            hub_id: {
                "status": result.status,
                "objective": result.objective,
                "routes": [
                    {"truck_id": r.truck_id, "sequence": r.sequence, "distance": r.distance}
                    for r in result.routes
                ],
            }
            for hub_id, result in stage1_results.items()
        },
        "stage2": {
            hub_id: {
                "status": result.status,
                "objective": result.objective,
                "routes": [
                    {"truck_id": r.truck_id, "sequence": r.sequence, "distance": r.distance}
                    for r in result.routes
                ],
            }
            for hub_id, result in stage2_results.items()
        },
        "objective": total_objective,
    }


# Optionaler CLI-Einstiegspunkt.
if __name__ == "__main__":
    demo_config = Config(
        scenario="Beispiel",
        dataset_path=Path("data/sample_locations.json"),
        plot=PlotConfig(),
        extras={"solver": {"log_progress": True, "cbc_log": False}},
    )
    solution = solve(demo_config)
    print(json.dumps(solution, indent=2, ensure_ascii=False))
