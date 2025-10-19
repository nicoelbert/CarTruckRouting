# Zweistufiges Vehicle Routing – Schritt für Schritt erklärt

Diese Demo soll Menschen abholen, die bislang wenig oder gar keine Erfahrung mit Linear- bzw. Integer-Programmierung haben, und an einem realistischen Beispiel zeigen:

> **Wie plant man Touren für Autotransporter, wenn Fahrzeuge in zwei Stufen quer durch Europa bewegt werden müssen?**

Wir führen dich von den Daten über die Heuristiken bis zum eigentlichen Optimierungsmodell – alles mit offenen Tools (Python, PuLP, CBC) und nachvollziehbaren Zwischenschritten.

---

## 1. Problem in einfachen Worten

- **Zwei Depots**: In Frankreich (`L0`) starten Transporter, laden Autos an verschiedenen Quellen auf und liefern sie zu Übergabehubs an der Grenze. In Deutschland (`L1`) holen andere Transporter die Fahrzeuge von den Hubs ab und bringen sie zu ihren Zielen.
- **Fahrzeugeigenschaften**: Manche Autos sind lang (brauchen zwei Stellplätze), andere müssen ins Oberdeck (Überhöhe). Diese Infos stecken in den Daten, können später leicht im Modell berücksichtigt werden.
- **Ziel**: Alle Fahrzeuge sollen an ihren Zielort, die Transporter dürfen ihre Kapazität nicht überschreiten, und am Ende möchten wir möglichst kurze bzw. günstige Touren fahren.

Stell dir das als Puzzle vor: Wir entscheiden zuerst, zu welchem Hub ein Fahrzeug gehört, bilden dann kleine, gut handhabbare Teilprobleme und lösen diese mit einem klassischen Vehicle-Routing-Modell.

---

## 2. Der Lösungsfahrplan

| Schritt | Was passiert? | Warum machen wir das genau so? |
| --- | --- | --- |
| **1. Daten generieren** | Wir erzeugen ein synthetisches Szenario (Quellen, Hubs, Ziele, Fahrzeuge), damit sofort ausprobiert werden kann. | Realistische Testdaten sind die Basis für jedes Modell – und mit zufälligen Seeds bekommt jede*r identische Ergebnisse. |
| **2. Hub-Heuristik** | Jedes Fahrzeug wählt den Hub, der Quelle → Hub → Ziel am kürzesten macht (leichter Kapazitätsausgleich inklusive). | Einen exakten „besten“ Hub für jede Kombination zu suchen wäre teuer. Die Heuristik liefert in Sekunden gute Kandidaten. |
| **3. Sweep-Clustering** | Pro Hub ordnen wir die Fahrzeuge nach dem Winkel (= Lage auf einer Karte) und packen sie in kleine Tourpakete, die zur Transporter-Kapazität passen. | Die VRP-Teilprobleme werden kleiner und damit schneller lösbar. Außerdem bleiben Touren geographisch sinnvoll gebündelt. |
| **4. VRP lösen (PuLP + CBC)** | Für jedes Cluster formulieren wir ein klassisches Mixed-Integer-Programm (Miller-Tucker-Zemlin-Form). | Hier passiert „die Magie“: Der Solver garantiert, dass wir tatsächlich optimale/feasible Touren für jedes Paket bekommen. |
| **5. Ergebnisse speichern & visualisieren** | Die Lösung landet als JSON unter `data/solutions/…`, die Routen zeigen wir mit Matplotlib an. | Damit kannst du Vergleiche anstellen, Runs dokumentieren und in Notebooks direkt weiterarbeiten. |

Diese Kombination aus Heuristiken + exakter Optimierung ist in der Praxis Standard: Heuristiken strukturieren das Problem vor, der Solver erledigt die Feinplanung.

---

## 3. Schnellstart

### Voraussetzungen

- Python ≥ 3.9
- `pip install pulp matplotlib`
- (Optional) Ein Notebook-Umfeld wie Jupyter oder VS Code

### Einmaliges Setup

```bash
git clone https://github.com/nicoelbert/CarTruckRouting.git
cd CarTruckRouting
pip install -r requirements.txt  # falls vorhanden
```

### Das komplette Szenario in vier Notebook-Zellen

```python
# 1) Setup
from pathlib import Path
from car_truck_routing import load_config, generate_dataset_from_config
from car_truck_routing.solver import solve
from car_truck_routing.visualization import plot_network, plot_solution_network

name = "sample"
repo_root = Path("..").resolve()
config = load_config(repo_root / f"configs/{name}.json")
```

```python
# 2) Daten erzeugen (nur beim ersten Mal)
generate_dataset_from_config(config, overwrite=False)
```

```python
# 3) Netzwerk ansehen
plot_network(config)
```

```python
# 4) Solver starten und Touren zeichnen
result = solve(config)
print(f"Objective: {result['objective']:.2f}")
plot_solution_network(result["saved_to"])
```

Am Ende findest du alle Artefakte unter `data/solutions/<scenario>/v<max_trucks_per_vrp>/`, inklusive `solution.json`, `network.png` und `routes.png`.

---

## 4. Konfiguration verstehen

Alles wird über JSON-Dateien im Verzeichnis `configs/` gesteuert. Die wichtigsten Blöcke:

### `generator`

```json
"generator": {
  "seed": 42,
  "num_sources": 50,
  "num_destinations": 50,
  "num_handover_hubs": 3,
  "num_vehicles": 50,
  "over_height_share": 0.15,
  "long_vehicle_share": 0.10,
  "max_vehicles_per_location": 1,
  "output_path": "data/sample_locations.json"
}
```

- Steuert die Daten-Erzeugung.
- Mit `max_vehicles_per_location` stellst du sicher, dass je Standort höchstens ein Fahrzeug steht (gut für klare Beispiele).
- `generate_dataset_from_config` liest diesen Block automatisch aus.

### `plot`

```json
"plot": {
  "output_path": "data/solutions/beispiel/network.png",
  "show": false,
  "annotate": false
}
```

- Gibt an, wohin `plot_network` speichert und ob Punkte beschriftet werden.
- Wenn du `output_path` weglässt, landen Plots automatisch in `data/solutions/<scenario>/...`.

### `solver`

```json
"solver": {
  "log_progress": true,
  "cbc_log": false,
  "max_trucks_per_vrp": 1,
  "truck_capacity": 8,
  "reserve_trucks": 2
}
```

- `log_progress`: zusätzliche Konsolenausgabe.
- `cbc_log`: verbale CBC-Solverlogs an/aus.
- `max_trucks_per_vrp`: Wie viele Trucks gemeinsam optimiert werden. Größere Batches können bessere Lösungen bringen, dauern aber länger.
- `truck_capacity`, `reserve_trucks`: steuern, wie viele Fahrzeuge pro Hub vorgehalten werden.

Alle Solver-Parameter werden in der gespeicherten Lösung dokumentiert (`solution.json` → `solver`-Block).

---

## 5. Hinter den Kulissen

### Heuristiken

1. **Hub-Zuordnung**
   - Wir probieren nicht alle Kombinationsmöglichkeiten, sondern wählen den Hub mit minimaler Luftlinien-Distanz Quelle → Hub → Ziel.
   - Ein einfacher Kapazitätsausgleich sorgt dafür, dass einzelne Hubs nicht „überlaufen“.

2. **Sweep-Clustering**
   - Sortiere alle Fahrzeuge eines Hubs nach dem Winkel (Polarwinkel) und befülle nacheinander die vorab bereitgestellten Trucks.
   - Die Anzahl der Trucks je Hub ergibt sich aus `truck_capacity`, `reserve_trucks` und der Gesamtnachfrage. Jeder Truck (inkl. Reserve) bildet genau **ein Cluster** – so entsteht pro Hub eine Liste kleiner, geographisch sinnvoller Pakete.

3. **VRP in Batches lösen**
   - Wir fassen bis zu `max_trucks_per_vrp` Cluster zusammen und lösen sie gemeinsam als kleines VRP (MTZ-Formulierung) mit PuLP/CBC.
   - Größere Batches ermöglichen bessere Koordination zwischen mehreren Trucks, kleinere Batches laufen schneller. Du kannst die Parameter jederzeit deiner Rechenzeit anpassen.

### Exaktes VRP-Modell (pro Paket)

- Variablen: klassische Kanten-Selektion (`x_{i,j}`) je Truck, plus MTZ-Ladevariablen zur Subtour-Eliminierung.
- Constraints:
  - Jeder Truck startet/endet im passenden Depot.
  - Jeder Kunde (Quelle oder Ziel) wird genau einmal besucht.
  - Kapazitätsrestriktionen pro Truck.
  - MTZ-Constraints verhindern subtouren.
- Solver: `PuLP` formuliert das MIP, `CBC` löst es.

Dank der vorangestellten Heuristiken bleibt jede Instanz klein genug, dass CBC sie schnell löst – und wir behalten trotzdem Optimierungs-Güte auf Clusterebene.

---

## 6. Wo du weiterbauen kannst

- **Deck-Logik**: `over_height` und `length_units` liegen in den Daten. Aktuell behandeln wir Trucks als „eine Ebene“. Du kannst leicht Bedingungen ergänzen, die z. B. das Oberdeck limitieren.
- **Weitere Nebenbedingungen**: Zeitfenster, Fahrtrouten in Stage 1/2 koppeln, Prioritäten.
- **Andere Solver**: PuLP kann auch kommerzielle Solver (Gurobi, CPLEX) ansteuern, wenn verfügbar.
- **Mehr Visualisierung**: Die JSON-Struktur ist bewusst einfach gehalten – ideal, um in Dashboards oder Power BI weiterzuarbeiten.

---

## 7. Nützliche Dateien auf einen Blick

| Datei / Ordner | Funktion |
| --- | --- |
| `configs/*.json` | Szenariokonfigurationen (Generator, Plot, Solver) |
| `data/*.json` | Generierte Demodaten (können jederzeit überschrieben werden) |
| `src/car_truck_routing/config.py` | Laden der Configs + Generator-Wrapper |
| `src/car_truck_routing/data/generator.py` | Daten-Erzeugung und Hilfsfunktionen |
| `src/car_truck_routing/solver.py` | Gesamte Pipeline inkl. Heuristiken und MIP |
| `src/car_truck_routing/visualization.py` | Plot-Funktionen für Netzwerk & Routen |
| `scripts/generate_sample_data.py` | CLI zum manuellen Generieren |
| `data/solutions/...` | Automatisch erstellte Lösungen, Plots, Metadaten (aus `.gitignore`) |

---

## 8. Häufige Fragen

**Benötige ich PuLP/CBC schon zum Plotten?**  
Nein. `plot_network` funktioniert auch ohne Solver. Erst `solve` bzw. `plot_solution_network` benötigen PuLP und CBC.

**Kann ich eigene Daten benutzen?**  
Ja. Erstelle eine JSON-Datei mit denselben Schlüsseln wie `data/sample_locations.json` und verweise in der Config darauf. Alternativ passe den Generator an.

**Warum speichert der Solver automatisch?**  
So kannst du Einstellungen variieren und später nachvollziehen, mit welchen Parametern welche Lösung entstand – inklusive Plots.

**Zukunft: Overheight/Deck-Handling?**  
Das Feld steht bereit. Im Moment behandeln wir alle Fahrzeuge gleich, aber im Solver lässt sich die Decklogik schnell nachrüsten.

---

Viel Spaß beim Experimentieren! Wenn du Fragen hast oder andere Ideen ausprobieren möchtest, öffne gerne ein Issue oder starte eine Diskussion. Dieses Demo-Repo soll ausdrücklich zum Lernen und Weiterbauen motivieren.
