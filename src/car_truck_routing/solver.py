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
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pulp

from .config import Config, PlotConfig
from .data.generator import Depot, Location, Vehicle

PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
    clusters: Optional[List[Dict[str, object]]] = None


_STATUS_PRIORITY = {
    "Infeasible": 0,
    "Undefined": 1,
    "Unbounded": 1,
    "Not Solved": 1,
    "NotSolved": 1,
    "Feasible": 2,
    "Optimal": 3,
    "Trivial": 4,
}


def _merge_status(current: str, new: str) -> str:
    """Wählt die schlechtere (kritischere) von zwei Lösungsstatusmeldungen aus."""

    if current is None:
        return new
    if new is None:
        return current
    rank_current = _STATUS_PRIORITY.get(current, 0)
    rank_new = _STATUS_PRIORITY.get(new, 0)
    if rank_new < rank_current:
        return new
    if rank_new > rank_current:
        return current
    # Bei gleicher Stufe soll Feasible bevorzugt gegenüber Optimal bleiben, falls beides Feasible.
    if current == "Optimal" and new == "Feasible":
        return "Feasible"
    if current == "Feasible" and new == "Optimal":
        return "Feasible"
    return current


def _relative_path(path: Path, base: Optional[Path]) -> Optional[str]:
    if path is None or base is None:
        return None
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except (ValueError, RuntimeError):
        return None


def _slugify(value: str) -> str:
    candidate = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return candidate or "scenario"


def _solution_file_path(config: Config, max_trucks_per_vrp: int) -> Path:
    directory = (
        PROJECT_ROOT
        / "data"
        / "solutions"
        / _slugify(config.scenario)
        / f"v{max_trucks_per_vrp}"
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "solution.json"


def _write_solution(path: Path, payload: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)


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


def _generate_trucks_for_hub(
    stage_label: str,
    hub_id: str,
    total_demand: int,
    *,
    truck_capacity: int,
    reserve_trucks: int,
    min_trucks: int = 1,
) -> List[Dict[str, object]]:
    """
    Erzeugt eine minimale Flotte an Trucks, um die Nachfrage abzudecken.
    """

    if total_demand <= 0:
        return []

    truck_capacity = max(1, truck_capacity)
    reserve_trucks = max(0, reserve_trucks)
    min_trucks = max(1, min_trucks)

    base_trucks = max(min_trucks, math.ceil(total_demand / truck_capacity))
    target_trucks = base_trucks + reserve_trucks

    trucks: List[Dict[str, object]] = []
    for idx in range(1, target_trucks + 1):
        trucks.append(
            {
                "id": f"{stage_label}_H{hub_id}_TRUCK_{idx}",
                "capacity": truck_capacity,
            }
        )
    return trucks


def _angle_from(center_lat: float, center_lon: float, location: Location) -> float:
    """Gibt den Winkel des Standortes relativ zu einem Zentrum zurück."""

    return math.atan2(location.latitude - center_lat, location.longitude - center_lon)


def _partition_customers_sweep(
    customers: Dict[str, CustomerDemand],
    center_lat: float,
    center_lon: float,
    trucks: List[Dict[str, object]],
    log,
    hub_id: str,
    stage_label: str,
) -> List[Dict[str, object]]:
    """
    Gruppiert Kunden über einen Sweep-Algorithmus in Kapazitäts-beschränkte Cluster.

    Jeder Cluster wird einem Truck zugewiesen; überschüssige Kunden werden der letzten Tour angehängt.
    """

    if not customers or not trucks:
        return []

    sorted_ids = sorted(
        customers.keys(),
        key=lambda cid: _angle_from(center_lat, center_lon, customers[cid].location),
    )

    clusters: List[Dict[str, object]] = []
    truck_idx = 0
    current_truck = trucks[truck_idx]
    current_ids: List[str] = []
    current_load = 0

    for cust_id in sorted_ids:
        demand = customers[cust_id].demand
        if demand > current_truck["capacity"]:
            log(
                f"Warnung: Kunde {cust_id} (Hub {hub_id}, {stage_label}) hat Nachfrage {demand} > Truck-Kapazität {current_truck['capacity']}"
            )

        if current_ids and current_load + demand > current_truck["capacity"] and truck_idx < len(trucks) - 1:
            clusters.append(
                {
                    "truck": current_truck,
                    "customer_ids": current_ids,
                    "load": current_load,
                }
            )
            truck_idx += 1
            current_truck = trucks[truck_idx]
            current_ids = []
            current_load = 0

        current_ids.append(cust_id)
        current_load += demand

    if current_ids:
        clusters.append(
            {
                "truck": current_truck,
                "customer_ids": current_ids,
                "load": current_load,
            }
        )

    # Falls zu viele Cluster entstanden sind (mehr als Trucks), hänge die überschüssigen Kunden an die letzte Tour.
    while len(clusters) > len(trucks):
        spill = clusters.pop()
        clusters[-1]["customer_ids"].extend(spill["customer_ids"])
        clusters[-1]["load"] += spill["load"]
        log(
            f"Hinweis: Cluster zusammengelegt (Hub {hub_id}, {stage_label}), um Truckanzahl einzuhalten."
        )

    return clusters


# --------------------------------------------------------------------------- #
# VRP-Teilprobleme (Stage 1 und Stage 2)                                      #
# --------------------------------------------------------------------------- #


def _run_stage1_vrp(
    hub: Location,
    depot: Depot,
    customers: Dict[str, CustomerDemand],
    trucks: List[Dict[str, object]],
    log,
    cbc_log: bool,
    label: str,
) -> StageResult:
    """Löst ein VRP für Stage 1 mit den angegebenen Kunden und Trucks."""

    if not customers:
        log(f"Hub {hub.id}: Stage 1 {label} – keine Kunden.")
        return StageResult(status="Trivial", objective=0.0, routes=[])

    log(
        f"Hub {hub.id}: Stage 1 {label} startet ({len(customers)} Quellen, {len(trucks)} Trucks)."
    )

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

    arc_keys = [f"{i}->{j}" for i, j in arcs]
    x = pulp.LpVariable.dicts(
        f"x_stage1_{hub.id}",
        (truck_ids, arc_keys),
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
    total_vars = len(model.variables())
    binary_vars = sum(1 for var in model.variables() if var.cat == pulp.LpBinary)
    integer_vars = sum(
        1 for var in model.variables() if var.cat == pulp.LpInteger and var.cat != pulp.LpBinary
    )
    log(
        f"Hub {hub.id}: Stage 1 {label} – Modellgröße {total_vars} Variablen "
        f"(binär {binary_vars}, ganzzahlig {integer_vars}), {len(model.constraints)} Constraints."
    )
    model.solve(solver)
    solve_time = time.perf_counter() - start
    status = pulp.LpStatus[model.status]
    log(f"Hub {hub.id}: Stage 1 {label} CBC-Status {status}, Dauer {solve_time:.2f}s.")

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


def _solve_stage1_for_hub(
    hub: Location,
    depot: Depot,
    customers: Dict[str, CustomerDemand],
    trucks: List[Dict[str, object]],
    log,
    cbc_log: bool,
    max_trucks_per_vrp: int,
) -> StageResult:
    """Cluster-Bildung (Sweep) und anschließende VRP-Lösung für Stage 1."""

    if not customers:
        log(f"Hub {hub.id}: keine Fahrzeuge zu bedienen (Stage 1).")
        return StageResult(status="Trivial", objective=0.0, routes=[], clusters=[])

    clusters = _partition_customers_sweep(
        customers,
        center_lat=depot.latitude,
        center_lon=depot.longitude,
        trucks=trucks,
        log=log,
        hub_id=hub.id,
    stage_label="Stage 1",
)

    stage_status = "Optimal"
    total_distance = 0.0
    routes: List[RouteResult] = []
    summaries: List[Dict[str, object]] = []
    batch_size = max(1, max_trucks_per_vrp)

    atomic_indices = list(range(1, len(clusters) + 1))

    for start in range(0, len(clusters), batch_size):
        batch = clusters[start : start + batch_size]
        cluster_numbers = atomic_indices[start : start + len(batch)]
        batch_trucks = [cluster["truck"] for cluster in batch]
        batch_customer_ids = [cid for cluster in batch for cid in cluster["customer_ids"]]
        batch_customers = {cid: customers[cid] for cid in batch_customer_ids}
        capacities = [truck["capacity"] for truck in batch_trucks]
        total_load = sum(cluster["load"] for cluster in batch)
        total_customers = len(batch_customer_ids)
        label_suffix = (
            str(cluster_numbers[0])
            if len(cluster_numbers) == 1
            else f"{cluster_numbers[0]}-{cluster_numbers[-1]}"
        )
        log(
            f"Hub {hub.id}: Stage 1 Block {label_suffix} startet "
            f"({total_customers} Quellen, {len(batch_trucks)} Trucks, Kapazitäten {capacities}, Last {total_load})."
        )
        result = _run_stage1_vrp(
            hub,
            depot,
            batch_customers,
            batch_trucks,
            log,
            cbc_log,
            f"Cluster {label_suffix}",
        )

        routes.extend(result.routes)
        stage_status = _merge_status(stage_status, result.status)
        if result.objective is not None and not math.isnan(result.objective):
            total_distance += result.objective

        routes_by_truck = {route.truck_id: route for route in result.routes}
        ignore_nodes = {depot.id, hub.id}
        for local_idx, cluster in enumerate(batch):
            truck = cluster["truck"]
            truck_id = truck["id"]
            route = routes_by_truck.get(truck_id)
            route_distance = route.distance if route else 0.0
            served_customers = (
                [node for node in route.sequence if node not in ignore_nodes]
                if route
                else cluster["customer_ids"]
            )
            summaries.append(
                {
                    "block": label_suffix,
                    "cluster": cluster_numbers[local_idx],
                    "truck_id": truck_id,
                    "capacity": truck["capacity"],
                    "load": cluster["load"],
                    "customers": served_customers,
                    "status": result.status,
                    "objective": route_distance,
                }
            )

    return StageResult(status=stage_status, objective=total_distance, routes=routes, clusters=summaries)


def _run_stage2_vrp(
    hub: Location,
    depot: Depot,
    customers: Dict[str, CustomerDemand],
    trucks: List[Dict[str, object]],
    log,
    cbc_log: bool,
    label: str,
) -> StageResult:
    """Löst ein VRP für Stage 2 mit den angegebenen Kunden und Trucks."""

    if not customers:
        log(f"Hub {hub.id}: Stage 2 {label} – keine Kunden.")
        return StageResult(status="Trivial", objective=0.0, routes=[])

    log(
        f"Hub {hub.id}: Stage 2 {label} startet ({len(customers)} Ziele, {len(trucks)} Trucks)."
    )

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

    arc_keys = [f"{i}->{j}" for i, j in arcs]
    x = pulp.LpVariable.dicts(
        f"x_stage2_{hub.id}",
        (truck_ids, arc_keys),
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
    total_vars = len(model.variables())
    binary_vars = sum(1 for var in model.variables() if var.cat == pulp.LpBinary)
    integer_vars = sum(
        1
        for var in model.variables()
        if var.cat == pulp.LpInteger and var.cat != pulp.LpBinary
    )
    log(
        f"Hub {hub.id}: Stage 2 {label} – Modellgröße {total_vars} Variablen "
        f"(binär {binary_vars}, ganzzahlig {integer_vars}), {len(model.constraints)} Constraints."
    )
    model.solve(solver)
    solve_time = time.perf_counter() - start
    status = pulp.LpStatus[model.status]
    log(f"Hub {hub.id}: Stage 2 {label} CBC-Status {status}, Dauer {solve_time:.2f}s.")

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


def _solve_stage2_for_hub(
    hub: Location,
    depot: Depot,
    customers: Dict[str, CustomerDemand],
    trucks: List[Dict[str, object]],
    log,
    cbc_log: bool,
    max_trucks_per_vrp: int,
) -> StageResult:
    """Cluster-Bildung (Sweep) und anschließende VRP-Lösung für Stage 2."""

    if not customers:
        log(f"Hub {hub.id}: keine Fahrzeuge für Stage 2.")
        return StageResult(status="Trivial", objective=0.0, routes=[], clusters=[])

    clusters = _partition_customers_sweep(
        customers,
        center_lat=hub.latitude,
        center_lon=hub.longitude,
        trucks=trucks,
        log=log,
        hub_id=hub.id,
        stage_label="Stage 2",
    )

    stage_status = "Optimal"
    total_distance = 0.0
    routes: List[RouteResult] = []
    summaries: List[Dict[str, object]] = []
    batch_size = max(1, max_trucks_per_vrp)

    atomic_indices = list(range(1, len(clusters) + 1))

    for start in range(0, len(clusters), batch_size):
        batch = clusters[start : start + batch_size]
        cluster_numbers = atomic_indices[start : start + len(batch)]
        batch_trucks = [cluster["truck"] for cluster in batch]
        batch_customer_ids = [cid for cluster in batch for cid in cluster["customer_ids"]]
        batch_customers = {cid: customers[cid] for cid in batch_customer_ids}
        capacities = [truck["capacity"] for truck in batch_trucks]
        total_load = sum(cluster["load"] for cluster in batch)
        total_customers = len(batch_customer_ids)
        label_suffix = (
            str(cluster_numbers[0])
            if len(cluster_numbers) == 1
            else f"{cluster_numbers[0]}-{cluster_numbers[-1]}"
        )
        log(
            f"Hub {hub.id}: Stage 2 Block {label_suffix} startet "
            f"({total_customers} Ziele, {len(batch_trucks)} Trucks, Kapazitäten {capacities}, Last {total_load})."
        )
        result = _run_stage2_vrp(
            hub,
            depot,
            batch_customers,
            batch_trucks,
            log,
            cbc_log,
            f"Cluster {label_suffix}",
        )

        routes.extend(result.routes)
        stage_status = _merge_status(stage_status, result.status)
        if result.objective is not None and not math.isnan(result.objective):
            total_distance += result.objective

        routes_by_truck = {route.truck_id: route for route in result.routes}
        ignore_nodes = {depot.id, hub.id}
        for local_idx, cluster in enumerate(batch):
            truck = cluster["truck"]
            truck_id = truck["id"]
            route = routes_by_truck.get(truck_id)
            route_distance = route.distance if route else 0.0
            served_customers = (
                [node for node in route.sequence if node not in ignore_nodes]
                if route
                else cluster["customer_ids"]
            )
            summaries.append(
                {
                    "block": label_suffix,
                    "cluster": cluster_numbers[local_idx],
                    "truck_id": truck_id,
                    "capacity": truck["capacity"],
                    "load": cluster["load"],
                    "customers": served_customers,
                    "status": result.status,
                    "objective": route_distance,
                }
            )

    return StageResult(status=stage_status, objective=total_distance, routes=routes, clusters=summaries)


# --------------------------------------------------------------------------- #
# Gesamtsolver                                                                #
# --------------------------------------------------------------------------- #


def solve(config: Config) -> Dict[str, object]:
    """Orchestriert Hub-Zuordnung und Stage-Lösungen."""

    solver_options = config.extras.get("solver", {}) if config.extras else {}
    log_progress = bool(solver_options.get("log_progress", False))
    cbc_log = bool(solver_options.get("cbc_log", False))
    try:
        max_trucks_per_vrp = int(solver_options.get("max_trucks_per_vrp", 1))
    except (TypeError, ValueError):
        max_trucks_per_vrp = 1
    max_trucks_per_vrp = max(1, max_trucks_per_vrp)

    def _as_int(option_name: str, default: int) -> int:
        value = solver_options.get(option_name, default)
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    truck_capacity_default = _as_int("truck_capacity", 8)
    truck_capacity_stage1 = _as_int("truck_capacity_stage1", truck_capacity_default)
    truck_capacity_stage2 = _as_int("truck_capacity_stage2", truck_capacity_default)
    reserve_trucks_default = _as_int("reserve_trucks", 2)
    reserve_trucks_stage1 = _as_int("reserve_trucks_stage1", reserve_trucks_default)
    reserve_trucks_stage2 = _as_int("reserve_trucks_stage2", reserve_trucks_default)
    min_trucks_default = _as_int("min_trucks", 1)
    min_trucks_stage1 = _as_int("min_trucks_stage1", min_trucks_default)
    min_trucks_stage2 = _as_int("min_trucks_stage2", min_trucks_default)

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

    for hub in hubs:
        customers = _aggregate_demands_by_location(
            vehicles, hub_assignment, sources_lookup, hub.id, "source_id"
        )
        total_demand = sum(cd.demand for cd in customers.values())
        trucks = _generate_trucks_for_hub(
            "STAGE1",
            hub.id,
            total_demand,
            truck_capacity=truck_capacity_stage1,
            reserve_trucks=reserve_trucks_stage1,
            min_trucks=min_trucks_stage1,
        )
        result = _solve_stage1_for_hub(
            hub,
            depot_stage1,
            customers,
            trucks,
            _log,
            cbc_log,
            max_trucks_per_vrp,
        )
        stage1_results[hub.id] = result

    # 2b) Stage 2 lösen (pro Hub VRP auf Ziele).
    destinations_lookup = {loc.id: loc for loc in destinations}
    stage2_results: Dict[str, StageResult] = {}

    for hub in hubs:
        customers = _aggregate_demands_by_location(
            vehicles, hub_assignment, destinations_lookup, hub.id, "destination_id"
        )
        total_demand = sum(cd.demand for cd in customers.values())
        trucks = _generate_trucks_for_hub(
            "STAGE2",
            hub.id,
            total_demand,
            truck_capacity=truck_capacity_stage2,
            reserve_trucks=reserve_trucks_stage2,
            min_trucks=min_trucks_stage2,
        )
        result = _solve_stage2_for_hub(
            hub,
            depot_stage2,
            customers,
            trucks,
            _log,
            cbc_log,
            max_trucks_per_vrp,
        )
        stage2_results[hub.id] = result

    def _summarize_stage(results: Dict[str, StageResult], label: str) -> Dict[str, object]:
        summary_status = "Optimal"
        total_distance = 0.0
        all_routes = []
        cluster_rows: List[Dict[str, object]] = []
        for hub_id, result in results.items():
            summary_status = _merge_status(summary_status, result.status)
            if result.objective is not None and not math.isnan(result.objective):
                total_distance += result.objective
            for route in result.routes:
                all_routes.append((hub_id, route.truck_id, route.distance))
            for cluster in result.clusters or []:
                cluster_rows.append(
                    {
                        "hub": hub_id,
                        "cluster": cluster.get("cluster"),
                        "truck_id": cluster.get("truck_id"),
                        "status": cluster.get("status"),
                        "load": cluster.get("load"),
                        "capacity": cluster.get("capacity"),
                        "num_customers": len(cluster.get("customers", [])),
                    }
                )
        active_routes = len(all_routes)
        unique_trucks = len({truck for _, truck, _ in all_routes})
        _log(
            f"{label}: {active_routes} Routen, {unique_trucks} Trucks aktiv, "
            f"Distanz {total_distance:.2f}."
        )
        return {
            "status": summary_status,
            "total_distance": total_distance,
            "routes": [
                {"hub": hub, "truck_id": truck, "distance": dist}
                for hub, truck, dist in all_routes
            ],
            "clusters": cluster_rows,
        }

    summary_stage1 = _summarize_stage(stage1_results, "Stage 1 Zusammenfassung")
    summary_stage2 = _summarize_stage(stage2_results, "Stage 2 Zusammenfassung")

    total_objective = summary_stage1["total_distance"] + summary_stage2["total_distance"]
    overall_status = _merge_status(summary_stage1["status"], summary_stage2["status"])
    _log(
        f"Gesamtkosten: {total_objective:.2f} (Stage 1: {summary_stage1['total_distance']:.2f}, "
        f"Stage 2: {summary_stage2['total_distance']:.2f})."
    )
    _log(f"Gesamtlaufzeit: {time.perf_counter() - start_time:.2f}s.")

    config_dir = config.config_path.parent if config.config_path else None
    dataset_rel = _relative_path(config.dataset_path, config_dir)
    dataset_repo_rel = _relative_path(config.dataset_path, PROJECT_ROOT)

    solution_path = _solution_file_path(config, max_trucks_per_vrp)
    solution_dir = solution_path.parent
    solution_plot_output = solution_dir / "routes.png"
    network_plot_output = solution_dir / "network.png"
    config_plot_output = config.plot.output_path

    solution_payload: Dict[str, object] = {
        "scenario": config.scenario,
        "dataset_path": str(config.dataset_path),
        "dataset_rel": dataset_rel,
        "dataset_repo_rel": dataset_repo_rel,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "config": {
            "path": str(config.config_path) if config.config_path else None,
            "dir": str(config_dir) if config_dir else None,
        },
        "hub_assignment": hub_assignment,
        "stage1": {
            hub_id: {
                "status": result.status,
                "objective": result.objective,
                "routes": [
                    {"truck_id": r.truck_id, "sequence": r.sequence, "distance": r.distance}
                    for r in result.routes
                ],
                "clusters": result.clusters,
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
                "clusters": result.clusters,
            }
            for hub_id, result in stage2_results.items()
        },
        "objective": total_objective,
        "solver": {
            "cbc_log": cbc_log,
            "log_progress": log_progress,
            "max_trucks_per_vrp": max_trucks_per_vrp,
            "truck_capacity": {
                "stage1": truck_capacity_stage1,
                "stage2": truck_capacity_stage2,
            },
            "reserve_trucks": {
                "stage1": reserve_trucks_stage1,
                "stage2": reserve_trucks_stage2,
            },
            "min_trucks": {
                "stage1": min_trucks_stage1,
                "stage2": min_trucks_stage2,
            },
        },
        "plot": {
            "annotate": config.plot.annotate,
            "show": config.plot.show,
            "network_output_path": str(network_plot_output),
            "solution_output_path": str(solution_plot_output),
            "config_output_path": str(config_plot_output) if config_plot_output else None,
        },
        "summary": {
            "status": overall_status,
            "stage1": summary_stage1,
            "stage2": summary_stage2,
            "total_distance": total_objective,
        },
    }

    solution_payload["saved_to"] = str(solution_path)
    _write_solution(solution_path, solution_payload)

    return solution_payload


def load_solution(solution_path: str | Path) -> Dict[str, object]:
    """
    Lädt eine zuvor gespeicherte Solver-Lösung aus ``data/solutions`` (oder einem beliebigen Pfad).
    """

    path = Path(solution_path)
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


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
