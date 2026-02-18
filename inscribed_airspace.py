#!/usr/bin/env python3
"""
Airspace Safety Analyzer

Determines whether minimum safe airspace requirements (rectangles or circles)
can fit within a defined range polygon for drone flight testing.

Approach:

- Projects WGS84 lat/lon to a local Azimuthal Equidistant coordinate system
  centered on the polygon centroid for accurate metric calculations.
- For circles: erodes the polygon by the required radius using Shapely's
  negative buffer. If the result is non-empty, the circle fits.
- For rectangles: uses Minkowski erosion (intersection of polygon copies
  translated by each negated rectangle vertex) across all orientations.
  If any orientation yields a non-empty erosion, the rectangle fits.
- Generates KML files for Google Earth visualization of the range boundary,
  inner cordon (inset), and safety shapes.

Usage:
  python inscribed_airspace.py -c platforms.yaml -r range.csv -m all
  python inscribed_airspace.py -c platforms.yaml -r range.csv -m MQ-9_Reaper Coyote --inset 100
  python inscribed_airspace.py -c platforms.yaml -r range.csv -m all --inset 75 --angle-step 0.5
"""

import argparse
import csv
import math
import sys
import os
from pathlib import Path

import numpy as np
import yaml
from pyproj import Transformer, CRS
from shapely.geometry import Polygon, Point, MultiPolygon
from shapely.affinity import translate
import simplekml

# ─────────────────────────────────────────────
# Data Loading
# ─────────────────────────────────────────────

def load_config(config_path: str) -> dict:
    """Load YAML configuration file."""
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


def load_range_polygon_csv(csv_path: str) -> list[tuple[float, float]]:
    """
    Load range polygon vertices from CSV.
    Expects columns: latitude, longitude (decimal degrees).
    Returns list of (lat, lon) tuples.
    """
    points = []
    with open(csv_path, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            lat = lon = None
            for key, val in row.items():
                k = key.strip().lower()
                if k in ("latitude", "lat"):
                    lat = float(val.strip())
                elif k in ("longitude", "lon", "long", "lng"):
                    lon = float(val.strip())
            if lat is None or lon is None:
                raise ValueError(
                    f"CSV must have 'latitude'/'lat' and 'longitude'/'lon' columns. "
                    f"Found columns: {list(row.keys())}"
                )
            points.append((lat, lon))

    if len(points) < 3:
        raise ValueError(f"Need at least 3 points to define a polygon, got {len(points)}")

    return points


# ─────────────────────────────────────────────
# Coordinate Projection
# ─────────────────────────────────────────────

def create_local_projection(
    lat_lon_points: list[tuple[float, float]],
) -> tuple[Transformer, Transformer, float, float]:
    """
    Create a local Azimuthal Equidistant projection centered on the polygon centroid.

    This projection preserves distances and directions from the center point,
    making it ideal for local-area metric calculations. Much more accurate than
    UTM for polygons that may span zone boundaries.

    Returns:
        to_local:    Transformer (lon, lat) -> (x_m, y_m)
        to_wgs84:    Transformer (x_m, y_m) -> (lon, lat)
        center_lat:  Projection center latitude
        center_lon:  Projection center longitude
    """
    lats = [p[0] for p in lat_lon_points]
    lons = [p[1] for p in lat_lon_points]
    center_lat = float(np.mean(lats))
    center_lon = float(np.mean(lons))

    local_crs = CRS.from_proj4(
        f"+proj=aeqd +lat_0={center_lat} +lon_0={center_lon} +datum=WGS84 +units=m"
    )
    wgs84 = CRS.from_epsg(4326)

    # always_xy=True: input/output order is (x, y) = (lon, lat) / (easting, northing)
    to_local = Transformer.from_crs(wgs84, local_crs, always_xy=True)
    to_wgs84 = Transformer.from_crs(local_crs, wgs84, always_xy=True)

    return to_local, to_wgs84, center_lat, center_lon


def project_to_local(
    lat_lon_points: list[tuple[float, float]], transformer: Transformer
) -> list[tuple[float, float]]:
    """Project (lat, lon) points to local (x, y) in meters."""
    projected = []
    for lat, lon in lat_lon_points:
        x, y = transformer.transform(lon, lat)  # always_xy: (lon, lat) -> (x, y)
        projected.append((x, y))
    return projected


def local_to_lonlat(
    xy_points: list[tuple[float, float]], transformer: Transformer
) -> list[tuple[float, float]]:
    """Convert local (x, y) back to (lon, lat)."""
    result = []
    for x, y in xy_points:
        lon, lat = transformer.transform(x, y)
        result.append((lon, lat))
    return result


# ─────────────────────────────────────────────
# Geometry Operations
# ─────────────────────────────────────────────

def make_valid(polygon: Polygon) -> Polygon:
    """Ensure polygon is valid, fix if necessary."""
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    return polygon


def largest_polygon(geom) -> Polygon:
    """Extract the largest polygon from a geometry (handles MultiPolygon)."""
    if isinstance(geom, MultiPolygon):
        return max(geom.geoms, key=lambda g: g.area)
    return geom


def inset_polygon(polygon: Polygon, inset_m: float) -> Polygon:
    """
    Inset (shrink) a polygon inward by a given number of meters.
    Uses Shapely's negative buffer which computes the Minkowski difference
    with a circle of the given radius.
    """
    result = polygon.buffer(-inset_m, join_style="mitre", mitre_limit=2.0)
    if result.is_empty:
        raise ValueError(
            f"Inset of {inset_m}m collapses the polygon to nothing. "
            f"The range is too small for this buffer distance."
        )
    return make_valid(result)


def max_inscribed_circle_radius(polygon: Polygon, tolerance: float = 0.5) -> float:
    """
    Find the radius of the largest circle that fits inside the polygon
    using binary search on the negative buffer.

    Args:
        polygon:   The polygon to test.
        tolerance: Search precision in meters.
    """
    bounds = polygon.bounds  # (minx, miny, maxx, maxy)
    max_possible = min(bounds[2] - bounds[0], bounds[3] - bounds[1]) / 2.0

    lo, hi = 0.0, max_possible
    while (hi - lo) > tolerance:
        mid = (lo + hi) / 2.0
        eroded = polygon.buffer(-mid)
        if eroded.is_empty or eroded.area <= 0:
            hi = mid
        else:
            lo = mid
    return lo


def can_circle_fit(
    polygon: Polygon, radius: float
) -> tuple[bool, Polygon | None, dict]:
    """
    Check if a circle of the given radius can be inscribed in the polygon.

    Returns:
        fits:    True if the circle fits
        shape:   The positioned circle polygon (for KML visualization)
        info:    Dict with additional details
    """
    eroded = polygon.buffer(-radius)
    fits = not eroded.is_empty and eroded.area > 0

    if fits:
        center = largest_polygon(eroded).representative_point()
        circle = Point(center.x, center.y).buffer(radius, resolution=128)
        info = {"center_x": center.x, "center_y": center.y}
    else:
        # Place at centroid for visualization (will overlap boundary)
        center = polygon.centroid
        circle = Point(center.x, center.y).buffer(radius, resolution=128)
        info = {"max_radius": max_inscribed_circle_radius(polygon)}

    return fits, circle, info


def can_rectangle_fit(
    polygon: Polygon, length: float, width: float, angle_step: float = 1.0
) -> tuple[bool, Polygon | None, float | None, dict]:
    """
    Check if a rectangle (length x width) fits inside the polygon at ANY
    position and orientation using Minkowski erosion.

    Algorithm:
      For each candidate rotation angle theta:
        1. Compute the 4 vertices of the rectangle centered at origin, rotated by theta.
        2. Minkowski erosion = intersection of (polygon translated by -v) for each vertex v.
        3. If the erosion is non-empty, the rectangle can be placed at any point
           within the erosion region and it will be fully inside the polygon.

    This is exact (not heuristic) for convex shapes and works well for
    concave polygons too, though it may miss very tight concave pockets
    at coarse angle steps.

    Args:
        polygon:     Target polygon (in meters).
        length:      Rectangle length in meters.
        width:       Rectangle width in meters.
        angle_step:  Rotation search granularity in degrees.

    Returns:
        fits:   True if rectangle fits at some orientation
        shape:  The positioned rectangle polygon
        angle:  The orientation angle in degrees (None if doesn't fit)
        info:   Dict with additional details
    """
    half_l = length / 2.0
    half_w = width / 2.0

    best_angle = None
    best_area = 0.0
    best_center = None

    for angle_deg in np.arange(0, 180, angle_step):
        theta = math.radians(angle_deg)
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)

        # Rectangle vertices centered at origin, rotated by theta
        vertices = [
            ( half_l * cos_t - half_w * sin_t,  half_l * sin_t + half_w * cos_t),
            (-half_l * cos_t - half_w * sin_t, -half_l * sin_t + half_w * cos_t),
            (-half_l * cos_t + half_w * sin_t, -half_l * sin_t - half_w * cos_t),
            ( half_l * cos_t + half_w * sin_t,  half_l * sin_t - half_w * cos_t),
        ]

        # Minkowski erosion: intersect translated copies
        eroded = polygon
        for vx, vy in vertices:
            shifted = translate(polygon, xoff=-vx, yoff=-vy)
            eroded = eroded.intersection(shifted)
            if eroded.is_empty:
                break

        if not eroded.is_empty and eroded.area > 0:
            # Track the orientation with the most placement freedom
            if eroded.area > best_area:
                best_area = eroded.area
                best_angle = angle_deg
                best_center = largest_polygon(eroded).representative_point()

    if best_angle is not None:
        theta = math.radians(best_angle)
        cos_t = math.cos(theta)
        sin_t = math.sin(theta)
        cx, cy = best_center.x, best_center.y

        rect_verts = [
            (cx + half_l * cos_t - half_w * sin_t, cy + half_l * sin_t + half_w * cos_t),
            (cx - half_l * cos_t - half_w * sin_t, cy - half_l * sin_t + half_w * cos_t),
            (cx - half_l * cos_t + half_w * sin_t, cy - half_l * sin_t - half_w * cos_t),
            (cx + half_l * cos_t + half_w * sin_t, cy + half_l * sin_t - half_w * cos_t),
        ]
        rect_poly = Polygon(rect_verts)
        info = {
            "angle_deg": best_angle,
            "placement_area_m2": best_area,
            "center_x": cx,
            "center_y": cy,
        }
        return True, rect_poly, best_angle, info

    # Doesn't fit — place at centroid for visualization
    centroid = polygon.centroid
    rect_verts = [
        (centroid.x - half_l, centroid.y - half_w),
        (centroid.x + half_l, centroid.y - half_w),
        (centroid.x + half_l, centroid.y + half_w),
        (centroid.x - half_l, centroid.y + half_w),
    ]
    info = {"max_inscribed_circle": max_inscribed_circle_radius(polygon)}
    return False, Polygon(rect_verts), None, info


# ─────────────────────────────────────────────
# KML Generation
# ─────────────────────────────────────────────

def polygon_to_kml_coords(
    polygon: Polygon, to_wgs84: Transformer
) -> list[tuple[float, float, float]]:
    """Convert a projected polygon to KML coordinates [(lon, lat, alt), ...]."""
    coords = list(polygon.exterior.coords)
    kml_coords = []
    for x, y in coords:
        lon, lat = to_wgs84.transform(x, y)
        kml_coords.append((lon, lat, 0))
    return kml_coords


def add_polygon_to_kml(
    folder,
    name: str,
    polygon,
    to_wgs84: Transformer,
    line_color: str,
    fill_color: str,
    line_width: int = 3,
    description: str = "",
):
    """Add a polygon (or MultiPolygon) to a KML folder."""
    geoms = polygon.geoms if isinstance(polygon, MultiPolygon) else [polygon]

    for i, geom in enumerate(geoms):
        suffix = f" ({i + 1})" if len(geoms) > 1 else ""
        pol = folder.newpolygon(name=f"{name}{suffix}")
        pol.outerboundaryis = polygon_to_kml_coords(geom, to_wgs84)
        pol.style.linestyle.color = line_color
        pol.style.linestyle.width = line_width
        pol.style.polystyle.color = fill_color
        if description:
            pol.description = description


def generate_kml(
    range_poly: Polygon,
    inset_poly,
    model_results: dict,
    to_wgs84: Transformer,
    output_path: str,
    inset_m: float = 0,
):
    """Generate a KML file with range, inset, and all safety shapes."""
    kml = simplekml.Kml(name="Airspace Safety Analysis")

    # --- Range Boundary ---
    range_folder = kml.newfolder(name="Range Boundary")
    add_polygon_to_kml(
        range_folder,
        "Range Airspace",
        range_poly,
        to_wgs84,
        line_color=simplekml.Color.white,
        fill_color=simplekml.Color.changealphaint(50, simplekml.Color.yellow),
        description=f"Total area: {range_poly.area:,.0f} m2",
    )

    # --- Inner Cordon ---
    if inset_poly is not None:
        inset_folder = kml.newfolder(name=f"Inner Cordon ({inset_m}m inset)")
        add_polygon_to_kml(
            inset_folder,
            f"Inner Cordon ({inset_m}m)",
            inset_poly,
            to_wgs84,
            line_color=simplekml.Color.orange,
            fill_color=simplekml.Color.changealphaint(35, simplekml.Color.orange),
            line_width=2,
            description=(
                f"Inset {inset_m}m from range boundary.\n"
                f"Area: {inset_poly.area:,.0f} m2"
            ),
        )

    # --- Safety Shapes ---
    color_cycle = [
        simplekml.Color.green,
        simplekml.Color.cyan,
        simplekml.Color.blue,
        simplekml.Color.magenta,
        simplekml.Color.white,
        simplekml.Color.yellowgreen,
    ]

    fits_folder = kml.newfolder(name="Models That Fit")
    nofit_folder = kml.newfolder(name="Models That Do NOT Fit")

    for i, (model_name, result) in enumerate(model_results.items()):
        color = color_cycle[i % len(color_cycle)]
        target_folder = fits_folder if result["fits"] else nofit_folder

        if result["shape"] is not None:
            status = "FITS" if result["fits"] else "DOES NOT FIT"
            fill = (
                simplekml.Color.changealphaint(70, color)
                if result["fits"]
                else simplekml.Color.changealphaint(50, simplekml.Color.red)
            )
            line = color if result["fits"] else simplekml.Color.red

            add_polygon_to_kml(
                target_folder,
                f"{model_name} [{status}]",
                result["shape"],
                to_wgs84,
                line_color=line,
                fill_color=fill,
                line_width=2,
                description=result["description"],
            )

    kml.save(output_path)


# ─────────────────────────────────────────────
# Main Analysis
# ─────────────────────────────────────────────

def analyze(
    config_path: str,
    csv_path: str,
    models: list[str],
    inset_m: float,
    output_dir: str,
    angle_step: float,
    test_against_inset: bool,
):
    """Run the full airspace analysis pipeline."""

    config = load_config(config_path)
    defaults = config.get("defaults", {})

    # Use config default inset if not specified via CLI
    if inset_m <= 0:
        inset_m = defaults.get("inset_m", 0)
    if angle_step is None:
        angle_step = defaults.get("angle_step_deg", 1.0)

    # --- Load & Project ---
    lat_lon_points = load_range_polygon_csv(csv_path)
    to_local, to_wgs84, center_lat, center_lon = create_local_projection(lat_lon_points)
    projected_pts = project_to_local(lat_lon_points, to_local)

    range_poly = make_valid(Polygon(projected_pts))

    print("=" * 70)
    print("AIRSPACE SAFETY ANALYSIS")
    print("=" * 70)
    print(f"Range CSV:          {csv_path}")
    print(f"Config:             {config_path}")
    print(f"Projection center:  {center_lat:.6f}N, {center_lon:.6f}E")
    print(f"Projection:         Azimuthal Equidistant (local meters)")
    print(f"Range area:         {range_poly.area:,.0f} m2  ({range_poly.area / 1e6:,.4f} km2)")
    bounds = range_poly.bounds
    print(f"Range extent:       {bounds[2] - bounds[0]:,.0f}m (E-W) x {bounds[3] - bounds[1]:,.0f}m (N-S)")

    max_r = max_inscribed_circle_radius(range_poly)
    print(f"Max inscribed r:    {max_r:,.0f} m")
    print()

    # --- Inset ---
    inset_poly = None
    if inset_m > 0:
        try:
            inset_poly = inset_polygon(range_poly, inset_m)
            print(f"Inner cordon:       {inset_m}m inset")
            print(f"  Inset area:       {inset_poly.area:,.0f} m2  ({inset_poly.area / 1e6:,.4f} km2)")
            inset_max_r = max_inscribed_circle_radius(inset_poly)
            print(f"  Inset max r:      {inset_max_r:,.0f} m")
            print()
        except ValueError as e:
            print(f"WARNING: {e}")
            print()

    # Decide which polygon to test safety shapes against
    if test_against_inset and inset_poly is not None:
        test_poly = inset_poly
        test_label = "inset polygon"
    else:
        test_poly = range_poly
        test_label = "range polygon"

    print(f"Testing shapes against: {test_label}")
    print()

    # --- Select Models ---
    all_aircraft = config.get("aircraft", {})
    if not all_aircraft:
        print("ERROR: No aircraft defined in config.")
        sys.exit(1)

    if "all" in [m.lower() for m in models]:
        selected = all_aircraft
    else:
        selected = {}
        for m in models:
            if m in all_aircraft:
                selected[m] = all_aircraft[m]
            else:
                # Fuzzy match: case-insensitive
                matched = [k for k in all_aircraft if k.lower() == m.lower()]
                if matched:
                    selected[matched[0]] = all_aircraft[matched[0]]
                else:
                    print(f"WARNING: Model '{m}' not found in config. Skipping.")

        if not selected:
            print(f"No valid models selected. Available: {', '.join(all_aircraft.keys())}")
            sys.exit(1)

    # --- Analyze Each Model ---
    model_results = {}

    for model_name, mcfg in selected.items():
        shape_type = mcfg.get("shape", "circle")
        print("-" * 70)
        print(f"Model:  {model_name}")
        print(f"  Desc:   {mcfg.get('description', 'N/A')}")
        print(f"  Group:  {mcfg.get('group', '?')}")
        print(f"  Shape:  {shape_type}")

        if shape_type == "circle":
            radius = mcfg["radius_m"]
            print(f"  Req:    radius = {radius:,} m")

            fits, shape, info = can_circle_fit(test_poly, radius)
            desc = f"Circle: radius {radius:,}m"

            if fits:
                print(f"  Result: FITS -- circle r={radius}m inscribes in {test_label}")
            else:
                avail_r = info.get("max_radius", 0)
                print(f"  Result: DOES NOT FIT -- need {radius}m, max available ~{avail_r:,.0f}m")
                desc += f" (max avail: {avail_r:,.0f}m)"

        elif shape_type == "rectangle":
            length = mcfg["length_m"]
            width = mcfg["width_m"]
            print(f"  Req:    {length:,}m x {width:,}m")

            fits, shape, angle, info = can_rectangle_fit(
                test_poly, length, width, angle_step
            )
            desc = f"Rectangle: {length:,}m x {width:,}m"

            if fits:
                print(f"  Result: FITS -- {length}x{width}m at {angle:.1f} degrees orientation")
                print(f"          Placement freedom: {info['placement_area_m2']:,.0f} m2 of valid centers")
                desc += f" @ {angle:.1f} degrees"
            else:
                print(f"  Result: DOES NOT FIT -- {length}x{width}m exceeds {test_label} capacity")
        else:
            print(f"  WARNING: Unknown shape type '{shape_type}', skipping.")
            continue

        if mcfg.get("notes"):
            print(f"  Notes:  {mcfg['notes'].strip()}")

        model_results[model_name] = {
            "fits": fits,
            "shape": shape,
            "description": desc,
        }
        print()

    # --- Generate KML ---
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    kml_path = out_dir / "airspace_analysis.kml"
    generate_kml(range_poly, inset_poly, model_results, to_wgs84, str(kml_path), inset_m)

    # --- Summary ---
    print("=" * 70)
    print("SUMMARY")
    print("=" * 70)

    fits_count = sum(1 for r in model_results.values() if r["fits"])
    total = len(model_results)

    for model_name, result in model_results.items():
        icon = "FITS" if result["fits"] else "DOES NOT FIT"
        print(f"  {icon}  {model_name:<25s}  {result['description']}")

    print()
    print(f"  {fits_count}/{total} models fit within the {test_label}")
    print(f"  KML output: {kml_path.resolve()}")
    print("=" * 70)

    return model_results, str(kml_path)


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Analyze drone airspace safety requirements against range polygons.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s -c platforms.yaml -r range.csv -m all
  %(prog)s -c platforms.yaml -r range.csv -m MQ-9_Reaper Coyote --inset 100
  %(prog)s -c platforms.yaml -r range.csv -m all --inset 75 --angle-step 0.5
  %(prog)s -c platforms.yaml -r range.csv -m all --inset 50 --test-against-inset

CSV Format:
  latitude,longitude
  34.500000,-117.200000
  34.520000,-117.150000
  ...
""",
    )
    parser.add_argument(
        "-c", "--config", required=True, help="YAML config file with aircraft definitions"
    )
    parser.add_argument(
        "-r", "--range-csv", required=True, help="CSV file with range polygon vertices (lat, lon)"
    )
    parser.add_argument(
        "-m", "--models", nargs="+", required=True,
        help='Aircraft model names to analyze, or "all"',
    )
    parser.add_argument(
        "--inset", type=float, default=0,
        help="Inner cordon inset distance in meters (default: from config or 0)",
    )
    parser.add_argument(
        "--test-against-inset", action="store_true", default=True,
        help="Test safety shapes against the inset polygon instead of the full range (default: True)",
    )
    parser.add_argument(
        "--test-against-range", action="store_true",
        help="Test safety shapes against the full range polygon (overrides --test-against-inset)",
    )
    parser.add_argument(
        "-o", "--output-dir", default="./output",
        help="Output directory for KML files (default: ./output)",
    )
    parser.add_argument(
        "--angle-step", type=float, default=None,
        help="Rectangle rotation search step in degrees (default: from config or 1.0). "
        "Smaller = more precise but slower.",
    )

    args = parser.parse_args()

    test_against_inset = True
    if args.test_against_range:
        test_against_inset = False

    analyze(
        config_path=args.config,
        csv_path=args.range_csv,
        models=args.models,
        inset_m=args.inset,
        output_dir=args.output_dir,
        angle_step=args.angle_step if args.angle_step else 1.0,
        test_against_inset=test_against_inset,
    )


if __name__ == "__main__":
    main()
