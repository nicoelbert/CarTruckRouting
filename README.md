# Demo: Zwei-stufiges Car-Truck-Routing

## Problemübersicht

Wir betrachten ein zweistufiges Transportnetzwerk für Fahrzeuge. Im ersten Schritt starten Autotransporter vom Depot `L0`, sammeln Fahrzeuge an Abholorten `S` ein, liefern sie an Übergabepunkten `H` ab und kehren nach `L0` zurück. Im zweiten Schritt übernehmen weitere Transporter aus einem Zieldepot `L1`, holen Fahrzeuge bei denselben Übergabepunkten ab, bringen sie zu ihren Zielorten `D` und fahren anschließend wieder nach `L1`. Jedes Fahrzeug besitzt eine definierte Quelle, ein Ziel, sowie Eigenschaften wie Überhöhe (muss auf dem oberen Deck stehen) und Überlänge (beansprucht zwei Stellplätze in Längsrichtung). Transporter gibt es in zwei Typen mit Gesamtstellplatzzahlen `4` bzw. `8`, die sich gleichmäßig auf oberes und unteres Deck verteilen.

Ziel ist es, Touren für alle Transporter zu planen und gleichzeitig jedem Fahrzeug genau eine Übergabestation zuzuweisen, sodass alle Kapazitäten eingehalten werden, maximale Tourdistanzen nicht überschritten werden und die Gesamtkosten minimiert werden. Die Formulierung ist so angelegt, dass sie später effizient in PuLP mit einem Open-Source-Solver (z. B. CBC) umgesetzt werden kann.

## Mengen und Parameter

- `A` – Fahrzeuge (Index `a`)
- `S` – Abholorte (Index `s`)
- `H` – Übergabepunkte (Index `h`)
- `D` – Zielorte (Index `d`)
- `K¹` – Menge der Stage-1-Fahrzeuge (Index `k`)
- `K²` – Menge der Stage-2-Fahrzeuge (Index `l`)
- `V¹ = {L0} ∪ S ∪ H` – Knoten der ersten Stufe, `V² = {L1} ∪ H ∪ D` – Knoten der zweiten Stufe
- `T` – Menge der Transportertypen (`t ∈ {4,8}`)
- `type(k)` – Typ des Stage-1-Fahrzeugs `k`, analog `type(l)` in Stufe 2
- `capTop_t = capBot_t = t / 2` – Stellplätze pro Deck und Typ
- `dist¹_{i,j}` – Distanz zwischen Knoten `i,j ∈ V¹`, analog `dist²_{i,j}` für `V²`
- `maxDist¹_k`, `maxDist²_l` – erlaubte Gesamtdistanz pro Transporter
- `cost¹_{i,j}`, `cost²_{i,j}` – Kosten für das Befahren der Kante (kann Distanz oder Betriebskosten repräsentieren)
- `src(a) ∈ S`, `dst(a) ∈ D` – Start- bzw. Zielort des Fahrzeugs `a`
- `overHeight_a ∈ {0,1}` – Muss Fahrzeug `a` oben stehen?
- `lengthUnits_a ∈ {1,2}` – Längseinheiten, die Fahrzeug `a` benötigt
- `M_top`, `M_bot` – hinreichend große Konstanten für Big-M-Constraints (z. B. größtmögliche Deckbeladung)
- `M_route` – Big-M für Subtour-Eliminierung bzw. Ladefortschritts-Constraints

Hilfsdefinitionen:

- `A_s = {a ∈ A | src(a) = s}`
- `A_h = {a ∈ A | h ist potenzielle Übergabe für a}` (alle Fahrzeuge; Einschränkungen entstehen durch Variablen)
- `A^H_d = {a ∈ A | dst(a) = d}`

## Entscheidungsvariablen

### Übergabe- und Deckzuweisung

- `w_{a,h} ∈ {0,1}` – Fahrzeug `a` wird an Übergabepunkt `h` zwischengelagert (`∑_{h∈H} w_{a,h} = 1`).

### Stage 1 (Depot `L0`)

- `x¹_{k,i,j} ∈ {0,1}` – Transporter `k` fährt in Stufe 1 von Knoten `i` nach `j`.
- `u¹_k ∈ {0,1}` – Transporter `k` wird überhaupt eingesetzt (Start/Ende in `L0`).
- `y¹_{a,k,h} ∈ {0,1}` – Fahrzeug `a` wird in Stufe 1 von Transporter `k` von `src(a)` zum Übergabepunkt `h` gebracht.
- `θ¹_{a,k,h} ∈ {0,1}` – Fahrzeug `a` nutzt auf Transporter `k` in Stufe 1 das obere Deck (nur relevant, wenn `y¹_{a,k,h} = 1`).
- `topLoad¹_{k,i} ≥ 0`, `botLoad¹_{k,i} ≥ 0` – Längeneinheiten auf oberem bzw. unterem Deck direkt nach Verlassen von Knoten `i`.
- `t¹_{k,i} ≥ 0` – Reihenfolgevariable (Miller-Tucker-Zemlin) zur Subtour-Eliminierung.

### Stage 2 (Depot `L1`)

- `x²_{l,i,j} ∈ {0,1}` – Transporter `l` fährt in Stufe 2 von `i` nach `j`.
- `u²_l ∈ {0,1}` – Transporter `l` wird eingesetzt.
- `y²_{a,l,h} ∈ {0,1}` – Fahrzeug `a` wird in Stufe 2 von Transporter `l` vom Übergabepunkt `h` zum Ziel `dst(a)` gebracht.
- `θ²_{a,l,h} ∈ {0,1}` – Fahrzeug `a` nutzt auf Transporter `l` das obere Deck.
- `topLoad²_{l,i} ≥ 0`, `botLoad²_{l,i} ≥ 0` – Beladung nach Verlassen von Knoten `i` in Stufe 2.
- `t²_{l,i} ≥ 0` – Subtour-Eliminierung Stufe 2.

Jede Variablenfamilie wird später durch Kommentare im Code erläutert, sodass sich auch Einsteiger schnell zurechtfinden.

## Zielfunktion

Minimiere Gesamtkosten über beide Stufen:

```
min  ∑_{k∈K¹} ∑_{i,j∈V¹} cost¹_{i,j} · x¹_{k,i,j}
    + ∑_{l∈K²} ∑_{i,j∈V²} cost²_{i,j} · x²_{l,i,j}
    + ∑_{k∈K¹} fixCost¹_k · u¹_k
    + ∑_{l∈K²} fixCost²_l · u²_l
```

Fixkosten können optional gesetzt werden, um den Einsatz zusätzlicher Fahrzeuge zu penalisierten (anderenfalls `fixCost = 0`).

- `∑ cost¹ · x¹` – variable Fahrtkosten für Stage-1-Kanten.
- `∑ cost² · x²` – variable Fahrtkosten für Stage-2-Kanten.
- `∑ fixCost¹ · u¹` – fixe Kosten für den Einsatz zusätzlicher Stage-1-Transporter.
- `∑ fixCost² · u²` – fixe Kosten für den Einsatz zusätzlicher Stage-2-Transporter.

## Nebenbedingungen

### Übergabekopplung

1. **Eindeutige Übergabe:** `∑_{h∈H} w_{a,h} = 1` für alle `a ∈ A` – jedes Fahrzeug erhält genau einen Übergabepunkt.
2. **Kompatibilität Stage 1:** `∑_{k∈K¹} y¹_{a,k,h} = w_{a,h}` für alle `a ∈ A, h ∈ H` – nur wenn ein Fahrzeug `h` zugewiesen ist, muss ein Stage-1-Truck es dorthin bringen.
3. **Kompatibilität Stage 2:** `∑_{l∈K²} y²_{a,l,h} = w_{a,h}` für alle `a ∈ A, h ∈ H` – gleiche Kopplung für Stage 2, damit das Fahrzeug von `h` zum Ziel fährt.
4. **Deckbindung:** `θ¹_{a,k,h} = y¹_{a,k,h}` und `θ²_{a,l,h} = y²_{a,l,h}` falls `overHeight_a = 1`; ansonsten `0 ≤ θ ≤ y` – erzwingt oberes Deck für Überhöhe und erlaubt flexiblere Platzierung für normale Fahrzeuge.

### Routing-Struktur Stage 1

5. **Start/Ende im Depot:**  
   `∑_{j∈V¹\{L0}} x¹_{k,L0,j} = u¹_k`, `∑_{i∈V¹\{L0}} x¹_{k,i,L0} = u¹_k` für alle `k ∈ K¹` – ein eingesetzter Truck startet und endet genau einmal im Depot.
6. **Flusserhaltung:**  
   `∑_{j∈V¹\{i}} x¹_{k,i,j} - ∑_{j∈V¹\{i}} x¹_{k,j,i} = 0` für alle `k ∈ K¹`, `i ∈ V¹ \ {L0}` – jede besuchte Location hat dieselbe Anzahl Ein- und Ausfahrten.
7. **Maximale Distanz:**  
   `∑_{i,j∈V¹} dist¹_{i,j} · x¹_{k,i,j} ≤ maxDist¹_k` für alle `k ∈ K¹` – begrenzt die Tourlänge jedes Stage-1-Trucks.
8. **Subtour-Eliminierung (MTZ):**  
   Für alle `k ∈ K¹` und `i ≠ j` in `V¹ \ {L0}`:  
   `t¹_{k,i} - t¹_{k,j} + |V¹| · x¹_{k,i,j} ≤ |V¹| - 1`.  
   Zusätzlich `1 ≤ t¹_{k,i} ≤ |V¹| - 1` wenn `∑_{j} x¹_{k,i,j} = 1` – verhindert isolierte Rundfahrten, die nicht im Depot verankert sind.

### Routing-Struktur Stage 2

Analog zu Stage 1 mit `L1`, `K²`, `V²`, `dist²`, `u²_l`, `x²_{l,i,j}`, `t²_{l,i}`, `maxDist²_l` – dieselben Argumente stellen sicher, dass Stage-2-Touren am Zieldepot starten/enden, zusammenhängend bleiben und Distanzlimits einhalten.

### Service-Verknüpfung Stage 1

9. **Pickup durch besuchte Fahrzeuge:**  
   `∑_{h∈H} y¹_{a,k,h} ≤ ∑_{j∈V¹} x¹_{k,src(a),j}` für alle `a,k`.  
   (Nur Fahrzeuge, die den Ort wirklich verlassen, können zugewiesen werden.) – verhindert die Zuweisung zu Trucks, die die Quelle gar nicht bedienen.
10. **Drop am richtigen Übergabepunkt:**  
    `y¹_{a,k,h} ≤ ∑_{j∈V¹} x¹_{k,h,j}` für alle `a,k,h` – ein Truck kann nur dann abladen, wenn er den Übergabepunkt tatsächlich anfährt.

### Service-Verknüpfung Stage 2

Gleiche Logik mit Start in `h` und Ziel `dst(a)`:

11. `∑_{h∈H} y²_{a,l,h} ≤ ∑_{j∈V²} x²_{l,h,j}` für alle `a,l` – Stage-2-Trucks dürfen nur Fahrzeuge laden, wenn sie den Übergabepunkt verlassen.
12. `y²_{a,l,h} ≤ ∑_{j∈V²} x²_{l,dst(a),j}` für alle `a,l,h` – garantiert, dass ausgeladene Fahrzeuge tatsächlich am Zielort ankommen.

### Deckkapazitäten Stage 1

13. **Beladungsfortschritts-Gleichungen (oberes Deck):**

```
topLoad¹_{k,j} ≥ topLoad¹_{k,i}
                 + ∑_{a ∈ A_j} ∑_{h∈H} lengthUnits_a · θ¹_{a,k,h}
                 - ∑_{a ∈ A} lengthUnits_a · θ¹_{a,k,j}
                 - M_top · (1 - x¹_{k,i,j})
```

für alle `k ∈ K¹`, `i,j ∈ V¹`.
Die Ungleichung aktualisiert die belegte Länge auf dem oberen Deck entlang einer gefahrenen Kante und erlaubt nur Veränderungen, wenn die Kante genutzt wird.

14. **Beladungsfortschritts-Gleichungen (unteres Deck):**

```
botLoad¹_{k,j} ≥ botLoad¹_{k,i}
                 + ∑_{a ∈ A_j} ∑_{h∈H} lengthUnits_a · (y¹_{a,k,h} - θ¹_{a,k,h})
                 - ∑_{a ∈ A} lengthUnits_a · (y¹_{a,k,j} - θ¹_{a,k,j})
                 - M_bot · (1 - x¹_{k,i,j})
```

Die Struktur entspricht dem unteren Deck: geladen wird die Länge von Fahrzeugen ohne Oberdeckpflicht, entladen beim Verlassen des Drop-Orts.

15. **Kapazitätsbeschränkungen pro Deck:**  
   `0 ≤ topLoad¹_{k,i} ≤ capTop_{type(k)}` und `0 ≤ botLoad¹_{k,i} ≤ capBot_{type(k)}` für alle `k,i` – die Deckbeladung darf nie die physische Kapazität überschreiten.
16. **Beladung am Depot:** `topLoad¹_{k,L0} = botLoad¹_{k,L0} = 0` – Touren starten leer im Depot.
17. **Überlänge berücksichtigen:** Die Länge `lengthUnits_a` skaliert jede Aufnahme/Abgabe automatisch; Fahrzeuge mit `lengthUnits_a = 2` belegen zwei Stellplätze – dadurch werden besonders lange Fahrzeuge korrekt gezählt.

### Deckkapazitäten Stage 2

Identische Struktur mit `y²`, `θ²`, `topLoad²`, `botLoad²`, `capTop_{type(l)}`, `capBot_{type(l)}` und Depotbedingung `topLoad²_{l,L1} = botLoad²_{l,L1} = 0` – stellt sicher, dass Stage-2-Decks die gleichen Kapazitäts- und Ladefortschrittsregeln einhalten.

## Modellierungshinweise

- Die Formulierung nutzt nur binäre Variablen für Routenwahl (`x`), Fahrzeugeinsatz (`u`) sowie Fahrzeugzuweisung (`w`, `y`, `θ`). Alle Lade- und Reihenfolge-Variablen sind kontinuierlich, um die Anzahl der Ganzzahligkeiten gering zu halten.
- Big-M-Konstanten sollten so klein wie möglich gewählt werden. Für die Deckbeladung genügt `M_top = M_bot = max_{t∈T} capTop_t`, sodass keine künstlich großen Werte nötig sind.
- Subtour-Eliminierung mit MTZ ist für mittlere Instanzen ausreichend. Bei größeren Instanzen kann ein Flow-basiertes Verfahren (z. B. Single Commodity Flow) schneller konvergieren, benötigt aber zusätzliche kontinuierliche Variablen.
- Die Stage-1- und Stage-2-Routingprobleme sind voneinander entkoppelt, werden jedoch durch die Übergabevariablen `w`, `y` und `θ` gekoppelt. Dadurch lässt sich das Modell in PuLP strukturieren (Funktionen für Stage 1 und Stage 2) und später mit dem CBC- oder HiGHS-Solver lösen.
- Falls mehrere Fahrzeuge an derselben physischen Location stehen, kann das Modell entweder mit einem einzigen Knoten pro Location arbeiten (wie oben) oder – falls nötig – mit mehrfachen Serviceknoten pro Fahrzeug, um eine genauere Tourreihenfolge zu erzwingen. Die hier gezeigte Variante erlaubt mehreren Transportern, denselben Standort anzufahren, was in der Praxis häufig notwendig ist.
- Weitere optionale Nebenbedingungen wie Zeitfenster, Pausen oder Synchronisation zwischen den Stufen können auf Basis der vorhandenen Struktur ergänzt werden, ohne neue ganzzahlige Variablen einzuführen.

Damit steht eine saubere theoretische Grundlage, die im nächsten Schritt in PuLP implementiert und mit realen Daten (Distanzmatrix, Fahrzeugattribute etc.) befüllt werden kann.

## Beispiel-Daten erzeugen

- `scripts/generate_sample_data.py` baut mit Hilfe des Pakets `car_truck_routing` ein reproduzierbares Demo-Dataset.  
  ```bash
  python scripts/generate_sample_data.py --output data/sample_locations.json
  ```
- Ausgabeformat `data/sample_locations.json`: Abschnitte `sources` (50 französische Startpunkte), `handover_hubs` (3 Grenz-Hubs), `destinations` (50 deutsche Zielpunkte), `depots` (L0 in Frankreich, L1 in Deutschland) sowie `vehicles` (200 Fahrzeuge) plus Metadaten zur Reproduzierbarkeit.
- Optional lassen sich Anzahl und Zufalls-Seed mit `--sources`, `--destinations`, `--hubs`, `--vehicles`, `--seed` und die Eigenschaftenverteilungen (`--over-height-share`, `--long-vehicle-share`) anpassen.
- Python-Modul: `src/car_truck_routing/data/generator.py` – stellt Funktionen `generate_sample_dataset`, `generate_sample_locations`, `generate_sample_vehicles` und `save_dataset` bereit, damit spätere Notebooks dieselbe Logik importieren können.

## Konfiguration, Visualisierung & Solver

- Szenariokonfigurationen liegen als JSON in `configs/`. Beispiel: `configs/sample.json` verweist auf das Sample-Dataset und enthält Optionen für die Visualisierung.
- Für schnelle Tests gibt es `configs/sample_small.json`, das auf `data/sample_small.json` (5 Quellen, 5 Ziele, 10 Fahrzeuge) verweist und Solver-Logging (`solver.log_progress`) aktiviert.
- Python-API:
```python
from pathlib import Path
from car_truck_routing import load_config
from car_truck_routing.visualization import plot_network

config = load_config(Path("configs/sample.json"))
fig = plot_network(config)  # speichert automatisch nach plots/sample_network.png
fig
```
- Möchtest du innerhalb eines Scripts nur das Bild erzeugen, ohne es im Notebook zu rendern, rufe `plot_network(config, return_figure=False)` auf.
- Der Solver in `src/car_truck_routing/solver.py` arbeitet zweistufig: erst heuristische Hub-Zuordnung, dann je Hub ein getrenntes VRP für Stage 1 (Quelle → Hub) und Stage 2 (Hub → Ziel). Ein Lauf sieht so aus:
  ```python
  from pathlib import Path
  from car_truck_routing import load_config
  from car_truck_routing.solver import solve
  
  cfg = load_config(Path("configs/sample_small.json"))  # für schnellen Mini-Test
  result = solve(cfg)
  print(result["objective"])
  print(result["stage1"]["HUB_STRASBOURG"]["routes"])
```
- Für den Solver wird PuLP benötigt (`pip install pulp`). Die aktuelle Implementierung ist bewusst modular gehalten, damit weitere Varianten (z. B. Flow-basierte Formulierungen oder feinere Kapazitätslogik) ergänzt werden können.
- Setze `solver.cbc_log` auf `true`, wenn der CBC-Standardoutput (inkl. Knoten, MIP-Gap, etc.) angezeigt werden soll; `solver.log_progress` ergänzt zusätzliche High-Level-Logs.
- Weitere Plot-Optionen (`plot.show`, `plot.annotate`, benutzerdefinierter `output_path`) lassen sich pro Konfiguration setzen und später um zusätzliche Solver-Einstellungen erweitern.
