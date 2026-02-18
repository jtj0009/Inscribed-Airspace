# Inscribed Airspace

A command-line tool that determines whether minimum safe airspace requirements — circles or rectangles — can be **inscribed within a user-defined range polygon** for drone / UAS flight testing.

---

## Overview

When planning an unmanned aircraft test range, operators must verify that the range boundary is large enough to contain the required safe-separation airspace for each aircraft type. This tool automates that check:

1. Loads a range polygon from a CSV file (WGS84 lat/lon vertices).
2. Projects it into a local Azimuthal Equidistant coordinate system (metres) for accurate metric calculations.
3. Optionally shrinks the polygon by an **inner-cordon inset** (a safety buffer from the boundary).
4. For each selected aircraft model, tests whether its required airspace shape (circle or rectangle) fits inside the polygon at any position and orientation.
5. Reports pass/fail results and generates a **KML file** for Google Earth visualisation.

---

## Features

- **Circle fitting** — uses Shapely negative-buffer erosion; exact and fast.
- **Rectangle fitting** — uses **Minkowski erosion** across all orientations (0–180° in configurable steps); finds the optimal orientation automatically.
- **Inner-cordon inset** — shrinks the range polygon inward before testing, enforcing a safety buffer from the boundary fence.
- **KML output** — colour-coded polygons for the range boundary, inner cordon, and each aircraft's airspace shape.
- **Configurable aircraft database** — add or edit platforms in `platforms.yaml` without touching any code.
- **Case-insensitive model lookup** with fuzzy matching.

---

## Requirements

- Python 3.10+
- [numpy](https://numpy.org/)
- [pyyaml](https://pyyaml.org/)
- [pyproj](https://pyproj4.github.io/pyproj/)
- [shapely](https://shapely.readthedocs.io/)
- [simplekml](https://simplekml.readthedocs.io/)

Install all dependencies:

```bash
pip install -r requirements.txt
```

---

## Quick Start

### 1. Prepare a range polygon CSV

Create a CSV file with the vertices of your range boundary in decimal-degree WGS84:

```csv
latitude,longitude
34.500000,-117.200000
34.520000,-117.200000
34.520000,-117.150000
34.500000,-117.150000
```

Column names are case-insensitive. Accepted variations:
| Latitude column | Longitude column |
|---|---|
| `latitude`, `lat` | `longitude`, `lon`, `long`, `lng` |

### 2. Run the tool

```bash
# Test all aircraft against the full range polygon
python inscribed_airspace.py -c platforms.yaml -r range.csv -m all

# Test specific models with a 100 m inner-cordon inset
python inscribed_airspace.py -c platforms.yaml -r range.csv -m RQ-20_Puma Coyote --inset 100

# Test all models with a 50 m inset, testing against the inset polygon
python inscribed_airspace.py -c platforms.yaml -r range.csv -m all --inset 50 --test-against-inset

# Higher-precision rectangle search (0.5 degree steps instead of 1)
python inscribed_airspace.py -c platforms.yaml -r range.csv -m all --inset 75 --angle-step 0.5
```

### 3. View the KML

Open `output/airspace_analysis.kml` in **Google Earth** to see:
- **Range boundary** (white/yellow fill)
- **Inner cordon** (orange, if an inset was applied)
- **Airspace shapes that fit** (green/cyan/blue, etc.)
- **Airspace shapes that do NOT fit** (red)

---

## Command-Line Reference

```
usage: inscribed_airspace.py [-h] -c CONFIG -r RANGE_CSV -m MODELS [MODELS ...]
                             [--inset INSET] [--test-against-inset]
                             [--test-against-range] [-o OUTPUT_DIR]
                             [--angle-step ANGLE_STEP]
```

| Flag | Description |
|---|---|
| `-c CONFIG` | Path to YAML config file with aircraft definitions |
| `-r RANGE_CSV` | Path to CSV file with range polygon vertices |
| `-m MODELS ...` | Space-separated model names, or `all` |
| `--inset INSET` | Inner-cordon inset distance in metres (default: from config or 0) |
| `--test-against-inset` | Test shapes against the inset polygon (default: True when inset > 0) |
| `--test-against-range` | Test shapes against the full range polygon (overrides `--test-against-inset`) |
| `-o OUTPUT_DIR` | Directory for KML output (default: `./output`) |
| `--angle-step ANGLE_STEP` | Rectangle rotation search step in degrees (default: from config or 1.0) |

---

## Configuration: `platforms.yaml`

Aircraft airspace requirements are defined in YAML. The tool ships with a database of common military and commercial UAS platforms.

### File structure

```yaml
defaults:
  inset_m: 50          # Global default inner-cordon inset
  angle_step_deg: 1.0  # Rectangle rotation search precision

aircraft:

  My_Platform:
    description: "Human-readable description"
    group: 2                # UAS group classification (1-5)
    shape: circle           # "circle" or "rectangle"
    radius_m: 500           # Required for shape: circle
    notes: "Optional notes"

  My_Fixed_Wing:
    description: "Fixed-wing test aircraft"
    group: 3
    shape: rectangle
    length_m: 2000          # Required for shape: rectangle
    width_m: 1000           # Required for shape: rectangle
    notes: "Racetrack pattern"
```

### Pre-configured platforms

| Model | Group | Shape | Dimensions |
|---|---|---|---|
| MQ-9 Reaper | 5 | Rectangle | 5000 m x 3000 m |
| MQ-1C Gray Eagle | 5 | Rectangle | 4000 m x 2500 m |
| ScanEagle | 4 | Rectangle | 2000 m x 1000 m |
| RQ-7 Shadow | 4 | Rectangle | 3000 m x 1500 m |
| RQ-21 Blackjack | 3 | Rectangle | 1500 m x 800 m |
| Generic_FW_Test | 3 | Rectangle | 2500 m x 1200 m |
| RQ-20 Puma AE | 2 | Circle | r = 500 m |
| Coyote | 2 | Circle | r = 400 m |
| Coyote Swarm (6-ship) | 2 | Circle | r = 800 m |
| RQ-11 Raven | 1 | Circle | r = 300 m |
| DJI M300 | 1 | Circle | r = 200 m |
| Skydio X10 | 1 | Circle | r = 150 m |

---

## How It Works

### Coordinate projection

All calculations are performed in **metres** using an Azimuthal Equidistant (AEQD) projection centred on the polygon centroid. This preserves distances and directions from the centre point, making it more accurate than UTM for polygons that may span zone boundaries or sit far from a standard zone centre.

### Circle fitting

A circle of radius *r* fits inside a polygon if and only if the **negative buffer** (erosion by *r*) of the polygon is non-empty. Shapely's `polygon.buffer(-r)` performs this test efficiently.

### Rectangle fitting

For a rectangle of dimensions *L x W*, the tool searches all orientations theta in [0, 180) degrees in steps of `angle_step` degrees. At each angle:

1. The four vertices of the rectangle (centred at the origin, rotated by theta) are computed.
2. **Minkowski erosion** is applied: the working polygon is intersected with copies of itself shifted by the negation of each vertex.
3. If the erosion result is non-empty, the rectangle can be placed at any point within that region and will lie entirely inside the polygon.

The orientation with the **largest erosion area** (maximum placement freedom) is selected as the result.

This algorithm is mathematically exact for convex polygons and provides reliable results for concave polygons at fine angle steps.

### Inner-cordon inset

The polygon is shrunk inward using Shapely's negative buffer with a **mitre join style** (`mitre_limit=2.0`). This maintains sharp corners while ensuring the inner boundary keeps a consistent clearance from all edges.

---

## Output

### Terminal

```
======================================================================
AIRSPACE SAFETY ANALYSIS
======================================================================
Range CSV:          range.csv
Config:             platforms.yaml
Projection center:  34.545000N, -117.175000E
Range area:         86,500,000 m2  (86.5000 km2)
Range extent:       9,800m (E-W) x 9,900m (N-S)
Max inscribed r:    4,900 m

Testing shapes against: range polygon

----------------------------------------------------------------------
Model:  RQ-20_Puma
  Desc:   AeroVironment RQ-20 Puma AE - Group 2 small UAS
  Group:  2
  Shape:  circle
  Req:    radius = 500 m
  Result: FITS -- circle r=500m inscribes in range polygon

----------------------------------------------------------------------
Model:  MQ-9_Reaper
  Desc:   General Atomics MQ-9 Reaper - Group 5 MALE UAS
  Group:  5
  Shape:  rectangle
  Req:    5,000m x 3,000m
  Result: DOES NOT FIT -- 5000x3000m exceeds range polygon capacity

======================================================================
SUMMARY
======================================================================
  FITS          RQ-20_Puma                Circle: radius 500m
  DOES NOT FIT  MQ-9_Reaper              Rectangle: 5,000m x 3,000m

  1/2 models fit within the range polygon
  KML output: /path/to/output/airspace_analysis.kml
======================================================================
```

### KML file

The generated `airspace_analysis.kml` contains folders viewable in Google Earth:

| Folder | Contents |
|---|---|
| Range Boundary | Outer boundary of the range polygon |
| Inner Cordon | Inset polygon (only present when `--inset > 0`) |
| Models That Fit | Correctly-positioned airspace shapes (green/cyan) |
| Models That Do NOT Fit | Shapes placed at centroid for reference (red) |

---

## Running Tests

The test suite uses [pytest](https://pytest.org) and covers all geometry functions, coordinate projection, and data loading.

```bash
pip install pytest
pytest tests/ -v
```

62 tests covering:
- `load_config` and `load_range_polygon_csv` (including error cases)
- Coordinate round-trip projection accuracy
- `make_valid`, `largest_polygon`
- `inset_polygon` (including collapse detection)
- `max_inscribed_circle_radius` binary search accuracy
- `can_circle_fit` (fit/no-fit, info dict, shape geometry)
- `can_rectangle_fit` (fit/no-fit, rotation, placement freedom)
- Integration scenarios (inset + fit, pipeline from CSV to geometry)

> **Note:** Tests mock the `simplekml` dependency so the suite runs without it installed.

---

## Project Structure

```
Inscribed-Airspace/
├── inscribed_airspace.py              # Main application
├── platforms.yaml                     # Aircraft airspace database
├── requirements.txt                   # Python dependencies
├── tests/
│   ├── conftest.py                    # pytest setup and simplekml mock
│   └── test_inscribed_airspace.py     # 62 unit + integration tests
└── README.md
```

---

## License

This project is released into the public domain under the [Unlicense](LICENSE). Do whatever you want with it.
