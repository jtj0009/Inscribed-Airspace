"""
Unit tests for inscribed_airspace.py

Covers:
  - load_config / load_range_polygon_csv
  - create_local_projection / project_to_local / local_to_lonlat
  - make_valid / largest_polygon
  - inset_polygon / max_inscribed_circle_radius
  - can_circle_fit / can_rectangle_fit
  - Integration scenarios
"""
import math

import pytest
import yaml
from shapely.geometry import MultiPolygon, Point, Polygon

from inscribed_airspace import (
    can_circle_fit,
    can_rectangle_fit,
    create_local_projection,
    inset_polygon,
    largest_polygon,
    load_config,
    load_range_polygon_csv,
    local_to_lonlat,
    make_valid,
    max_inscribed_circle_radius,
    project_to_local,
)

# ─────────────────────────────────────────────
# Shared fixtures
# ─────────────────────────────────────────────

@pytest.fixture
def large_square():
    """10 km x 10 km square centred at origin."""
    return Polygon([(-5000, -5000), (5000, -5000), (5000, 5000), (-5000, 5000)])


@pytest.fixture
def small_square():
    """200 m x 200 m square centred at origin."""
    return Polygon([(-100, -100), (100, -100), (100, 100), (-100, 100)])


@pytest.fixture
def wide_rectangle():
    """4 km x 1 km rectangle centred at origin."""
    return Polygon([(-2000, -500), (2000, -500), (2000, 500), (-2000, 500)])


@pytest.fixture
def sample_lat_lon_points():
    """A simple square polygon in lat/lon near the Mojave Desert."""
    return [
        (34.5000, -117.2000),
        (34.5900, -117.2000),
        (34.5900, -117.1000),
        (34.5000, -117.1000),
    ]


# ─────────────────────────────────────────────
# load_config
# ─────────────────────────────────────────────

class TestLoadConfig:
    def test_loads_valid_yaml(self, tmp_path):
        config_data = {
            "defaults": {"inset_m": 50, "angle_step_deg": 1.0},
            "aircraft": {
                "Test_Circle": {"shape": "circle", "radius_m": 500, "group": 1}
            },
        }
        config_file = tmp_path / "test_config.yaml"
        config_file.write_text(yaml.dump(config_data))

        result = load_config(str(config_file))

        assert result["defaults"]["inset_m"] == 50
        assert result["defaults"]["angle_step_deg"] == 1.0
        assert "Test_Circle" in result["aircraft"]

    def test_loads_aircraft_fields(self, tmp_path):
        config_data = {
            "aircraft": {
                "My_UAS": {
                    "shape": "rectangle",
                    "length_m": 2000,
                    "width_m": 1000,
                    "group": 4,
                    "description": "A test UAS",
                }
            }
        }
        config_file = tmp_path / "cfg.yaml"
        config_file.write_text(yaml.dump(config_data))

        result = load_config(str(config_file))
        uas = result["aircraft"]["My_UAS"]

        assert uas["shape"] == "rectangle"
        assert uas["length_m"] == 2000
        assert uas["width_m"] == 1000

    def test_raises_on_missing_file(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_config(str(tmp_path / "nonexistent.yaml"))


# ─────────────────────────────────────────────
# load_range_polygon_csv
# ─────────────────────────────────────────────

class TestLoadRangePolygonCSV:
    def test_loads_latitude_longitude_columns(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "latitude,longitude\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )
        points = load_range_polygon_csv(str(csv_file))

        assert len(points) == 3
        assert points[0] == (34.5000, -117.2000)

    def test_loads_short_column_names(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "lat,lon\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )
        points = load_range_polygon_csv(str(csv_file))
        assert len(points) == 3

    def test_accepts_lng_column(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "lat,lng\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )
        points = load_range_polygon_csv(str(csv_file))
        assert len(points) == 3

    def test_strips_whitespace_from_column_names(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            " latitude , longitude \n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )
        points = load_range_polygon_csv(str(csv_file))
        assert len(points) == 3

    def test_raises_on_too_few_points(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "latitude,longitude\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
        )
        with pytest.raises(ValueError, match="at least 3 points"):
            load_range_polygon_csv(str(csv_file))

    def test_raises_on_missing_lat_lon_columns(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "x,y\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )
        with pytest.raises(ValueError, match="latitude"):
            load_range_polygon_csv(str(csv_file))

    def test_values_are_floats(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "latitude,longitude\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )
        points = load_range_polygon_csv(str(csv_file))
        for lat, lon in points:
            assert isinstance(lat, float)
            assert isinstance(lon, float)

    def test_preserves_point_order(self, tmp_path):
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "latitude,longitude\n"
            "10.0,20.0\n"
            "30.0,40.0\n"
            "50.0,60.0\n"
        )
        points = load_range_polygon_csv(str(csv_file))
        assert points == [(10.0, 20.0), (30.0, 40.0), (50.0, 60.0)]


# ─────────────────────────────────────────────
# Coordinate projection
# ─────────────────────────────────────────────

class TestCoordinateProjection:
    def test_create_local_projection_returns_four_values(self, sample_lat_lon_points):
        result = create_local_projection(sample_lat_lon_points)
        assert len(result) == 4

    def test_projection_center_is_mean_of_inputs(self, sample_lat_lon_points):
        _, _, center_lat, center_lon = create_local_projection(sample_lat_lon_points)
        lats = [p[0] for p in sample_lat_lon_points]
        lons = [p[1] for p in sample_lat_lon_points]
        assert abs(center_lat - sum(lats) / len(lats)) < 1e-9
        assert abs(center_lon - sum(lons) / len(lons)) < 1e-9

    def test_origin_maps_back_to_center(self, sample_lat_lon_points):
        _, to_wgs84, center_lat, center_lon = create_local_projection(sample_lat_lon_points)
        # (0, 0) in local coords should be the projection centre
        lon, lat = to_wgs84.transform(0.0, 0.0)
        assert abs(lat - center_lat) < 1e-6
        assert abs(lon - center_lon) < 1e-6

    def test_project_to_local_returns_correct_count(self, sample_lat_lon_points):
        to_local, _, _, _ = create_local_projection(sample_lat_lon_points)
        result = project_to_local(sample_lat_lon_points, to_local)
        assert isinstance(result, list)
        assert len(result) == len(sample_lat_lon_points)

    def test_round_trip_preserves_coordinates(self, sample_lat_lon_points):
        to_local, to_wgs84, _, _ = create_local_projection(sample_lat_lon_points)
        projected = project_to_local(sample_lat_lon_points, to_local)
        recovered = local_to_lonlat(projected, to_wgs84)
        # recovered is (lon, lat); original is (lat, lon)
        for (orig_lat, orig_lon), (rec_lon, rec_lat) in zip(
            sample_lat_lon_points, recovered
        ):
            assert abs(rec_lat - orig_lat) < 1e-6
            assert abs(rec_lon - orig_lon) < 1e-6

    def test_centre_point_projects_near_origin(self, sample_lat_lon_points):
        to_local, _, center_lat, center_lon = create_local_projection(sample_lat_lon_points)
        x, y = to_local.transform(center_lon, center_lat)
        assert abs(x) < 1e-3
        assert abs(y) < 1e-3


# ─────────────────────────────────────────────
# make_valid
# ─────────────────────────────────────────────

class TestMakeValid:
    def test_valid_polygon_is_unchanged(self, large_square):
        result = make_valid(large_square)
        assert result.is_valid
        assert abs(result.area - large_square.area) < 1e-6

    def test_invalid_polygon_is_fixed(self):
        # Bow-tie / figure-eight (self-intersecting = invalid)
        bowtie = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
        assert not bowtie.is_valid
        fixed = make_valid(bowtie)
        assert fixed.is_valid

    def test_returns_polygon_type(self, large_square):
        result = make_valid(large_square)
        assert hasattr(result, "area")


# ─────────────────────────────────────────────
# largest_polygon
# ─────────────────────────────────────────────

class TestLargestPolygon:
    def test_single_polygon_returns_itself(self, large_square):
        result = largest_polygon(large_square)
        assert result is large_square

    def test_multipolygon_returns_largest(self):
        small = Polygon([(-1, -1), (1, -1), (1, 1), (-1, 1)])      # area = 4
        big = Polygon([(10, 10), (20, 10), (20, 20), (10, 20)])     # area = 100
        mp = MultiPolygon([small, big])
        result = largest_polygon(mp)
        assert abs(result.area - 100) < 1e-6

    def test_multipolygon_with_many_parts(self):
        polys = [
            Polygon([(i * 10, 0), (i * 10 + i + 1, 0),
                     (i * 10 + i + 1, i + 1), (i * 10, i + 1)])
            for i in range(1, 6)
        ]
        mp = MultiPolygon(polys)
        result = largest_polygon(mp)
        assert result.area == max(p.area for p in polys)


# ─────────────────────────────────────────────
# inset_polygon
# ─────────────────────────────────────────────

class TestInsetPolygon:
    def test_inset_shrinks_area(self, large_square):
        inset = inset_polygon(large_square, 100)
        assert inset.area < large_square.area

    def test_inset_is_contained_within_original(self, large_square):
        inset = inset_polygon(large_square, 100)
        assert large_square.contains(inset)

    def test_inset_boundary_shifted_inward(self, large_square):
        inset_m = 500
        inset = inset_polygon(large_square, inset_m)
        orig_bounds = large_square.bounds
        inset_bounds = inset.bounds
        # Each side shrinks inward by at least inset_m (mitre join may be exact)
        assert inset_bounds[0] >= orig_bounds[0] + inset_m - 1
        assert inset_bounds[1] >= orig_bounds[1] + inset_m - 1
        assert inset_bounds[2] <= orig_bounds[2] - inset_m + 1
        assert inset_bounds[3] <= orig_bounds[3] - inset_m + 1

    def test_excessive_inset_raises_valueerror(self, small_square):
        # 200 m inset collapses the 200 m x 200 m square
        with pytest.raises(ValueError, match="collapses the polygon"):
            inset_polygon(small_square, 200)

    def test_result_is_valid(self, large_square):
        result = inset_polygon(large_square, 100)
        assert result.is_valid

    def test_zero_inset_raises_or_is_noop(self, large_square):
        # A zero inset should not collapse anything
        result = inset_polygon(large_square, 0)
        assert result.area > 0


# ─────────────────────────────────────────────
# max_inscribed_circle_radius
# ─────────────────────────────────────────────

class TestMaxInscribedCircleRadius:
    def test_square_radius_equals_half_side(self, large_square):
        # 10 km x 10 km square → max inscribed circle r ≈ 5000 m
        radius = max_inscribed_circle_radius(large_square, tolerance=1.0)
        assert abs(radius - 5000) < 15

    def test_narrow_rectangle_radius_equals_half_width(self, wide_rectangle):
        # 4 km x 1 km rectangle → max inscribed circle r ≈ 500 m
        radius = max_inscribed_circle_radius(wide_rectangle, tolerance=1.0)
        assert abs(radius - 500) < 15

    def test_radius_is_positive(self, large_square):
        radius = max_inscribed_circle_radius(large_square)
        assert radius > 0

    def test_finer_tolerance_is_at_least_as_accurate(self, large_square):
        r_fine = max_inscribed_circle_radius(large_square, tolerance=0.5)
        r_coarse = max_inscribed_circle_radius(large_square, tolerance=100.0)
        # Both are close to 5000, but fine should be tighter
        assert abs(r_fine - 5000) <= abs(r_coarse - 5000) + 1

    def test_smaller_polygon_has_smaller_radius(self, large_square, small_square):
        r_large = max_inscribed_circle_radius(large_square, tolerance=1.0)
        r_small = max_inscribed_circle_radius(small_square, tolerance=1.0)
        assert r_large > r_small


# ─────────────────────────────────────────────
# can_circle_fit
# ─────────────────────────────────────────────

class TestCanCircleFit:
    def test_small_circle_fits_in_large_square(self, large_square):
        fits, shape, info = can_circle_fit(large_square, radius=100)
        assert fits is True
        assert shape is not None

    def test_oversized_circle_does_not_fit(self, large_square):
        fits, shape, info = can_circle_fit(large_square, radius=6000)
        assert fits is False
        assert shape is not None  # still returns shape for visualisation

    def test_near_maximum_radius_fits(self, large_square):
        fits, _, _ = can_circle_fit(large_square, radius=4900)
        assert fits is True

    def test_just_over_maximum_radius_does_not_fit(self, large_square):
        fits, _, _ = can_circle_fit(large_square, radius=5100)
        assert fits is False

    def test_fits_returns_center_info(self, large_square):
        fits, shape, info = can_circle_fit(large_square, radius=100)
        assert fits is True
        assert "center_x" in info
        assert "center_y" in info

    def test_no_fit_returns_max_radius_info(self, large_square):
        fits, shape, info = can_circle_fit(large_square, radius=6000)
        assert fits is False
        assert "max_radius" in info
        assert info["max_radius"] > 0

    def test_shape_area_matches_circle_formula(self, large_square):
        radius = 100
        fits, shape, _ = can_circle_fit(large_square, radius=radius)
        assert fits is True
        expected_area = math.pi * radius ** 2
        assert abs(shape.area - expected_area) / expected_area < 0.01  # < 1 %

    def test_fitted_circle_is_within_polygon(self, large_square):
        fits, shape, _ = can_circle_fit(large_square, radius=100)
        assert fits is True
        # Allow a tiny tolerance for floating-point boundary effects
        assert large_square.buffer(0.1).covers(shape)

    def test_circle_in_narrow_polygon(self, wide_rectangle):
        # Max circle in 4 km x 1 km rect is ~500 m
        fits_ok, _, _ = can_circle_fit(wide_rectangle, radius=400)
        fits_fail, _, _ = can_circle_fit(wide_rectangle, radius=600)
        assert fits_ok is True
        assert fits_fail is False


# ─────────────────────────────────────────────
# can_rectangle_fit
# ─────────────────────────────────────────────

class TestCanRectangleFit:
    def test_small_rectangle_fits_in_large_square(self, large_square):
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=100, width=50
        )
        assert fits is True
        assert shape is not None
        assert angle is not None

    def test_oversized_rectangle_does_not_fit(self, large_square):
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=15000, width=8000
        )
        assert fits is False
        assert angle is None

    def test_axis_aligned_rectangle_fits(self, large_square):
        # 8 km x 4 km rectangle comfortably inside 10 km x 10 km square
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=8000, width=4000, angle_step=5.0
        )
        assert fits is True

    def test_long_thin_rectangle_fits_via_rotation(self):
        # An 8 km x 8 km square; a 7 km x 1 km rectangle fits axis-aligned
        square = Polygon([(-4000, -4000), (4000, -4000), (4000, 4000), (-4000, 4000)])
        fits, shape, angle, info = can_rectangle_fit(
            square, length=7000, width=500, angle_step=5.0
        )
        assert fits is True

    def test_no_fit_returns_none_angle(self, small_square):
        # 200 m x 200 m square: a 500 m x 50 m rectangle cannot fit
        fits, shape, angle, info = can_rectangle_fit(
            small_square, length=500, width=50
        )
        assert fits is False
        assert angle is None

    def test_fits_returns_placement_area(self, large_square):
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=100, width=50
        )
        assert fits is True
        assert "placement_area_m2" in info
        assert info["placement_area_m2"] > 0

    def test_fits_returns_center_coordinates(self, large_square):
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=100, width=50
        )
        assert fits is True
        assert "center_x" in info
        assert "center_y" in info

    def test_no_fit_returns_max_inscribed_circle_info(self, small_square):
        fits, shape, angle, info = can_rectangle_fit(
            small_square, length=500, width=50
        )
        assert fits is False
        assert "max_inscribed_circle" in info

    def test_fitted_rectangle_intersects_polygon(self, large_square):
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=100, width=50
        )
        assert fits is True
        assert large_square.intersects(shape)

    def test_angle_is_between_0_and_180(self, large_square):
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=3000, width=1000, angle_step=5.0
        )
        assert fits is True
        assert 0.0 <= angle < 180.0

    def test_square_rectangle_fits_in_square(self, large_square):
        # A square rectangle (equal sides) should always fit if small enough
        fits, shape, angle, info = can_rectangle_fit(
            large_square, length=1000, width=1000, angle_step=10.0
        )
        assert fits is True

    def test_coarse_and_fine_step_agree_on_obvious_fit(self, large_square):
        fits_coarse, _, _, _ = can_rectangle_fit(
            large_square, length=100, width=50, angle_step=10.0
        )
        fits_fine, _, _, _ = can_rectangle_fit(
            large_square, length=100, width=50, angle_step=1.0
        )
        assert fits_coarse is True
        assert fits_fine is True


# ─────────────────────────────────────────────
# Integration scenarios
# ─────────────────────────────────────────────

class TestIntegration:
    def test_circle_fits_after_inset(self, large_square):
        inset = inset_polygon(large_square, 500)
        fits, _, _ = can_circle_fit(inset, radius=100)
        assert fits is True

    def test_rectangle_fits_after_inset(self, large_square):
        inset = inset_polygon(large_square, 500)
        fits, _, _, _ = can_rectangle_fit(inset, length=100, width=50)
        assert fits is True

    def test_inset_reduces_max_inscribed_radius(self, large_square):
        inset = inset_polygon(large_square, 500)
        r_orig = max_inscribed_circle_radius(large_square, tolerance=1.0)
        r_inset = max_inscribed_circle_radius(inset, tolerance=1.0)
        assert r_inset < r_orig

    def test_circle_that_fits_in_full_polygon_may_not_fit_in_inset(self):
        # Inset by 4000 m leaves only a tiny region in the 10 km square.
        square = Polygon([(-5000, -5000), (5000, -5000), (5000, 5000), (-5000, 5000)])
        fits_full, _, _ = can_circle_fit(square, radius=4500)
        assert fits_full is True
        inset = inset_polygon(square, 4000)
        fits_inset, _, _ = can_circle_fit(inset, radius=4500)
        assert fits_inset is False

    def test_full_csv_to_geometry_pipeline(self, tmp_path):
        """Load a CSV, project, build polygon, and run a fit check end-to-end."""
        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "latitude,longitude\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
            "34.5000,-117.1000\n"
        )
        lat_lon_points = load_range_polygon_csv(str(csv_file))
        to_local, to_wgs84, _, _ = create_local_projection(lat_lon_points)
        projected_pts = project_to_local(lat_lon_points, to_local)
        range_poly = make_valid(Polygon(projected_pts))

        assert range_poly.is_valid
        assert range_poly.area > 0

        fits, shape, info = can_circle_fit(range_poly, radius=100)
        assert fits is True

    def test_config_and_csv_load_together(self, tmp_path):
        """Verify that config and CSV load independently and produce expected types."""
        config_data = {
            "defaults": {"inset_m": 50, "angle_step_deg": 5.0},
            "aircraft": {
                "Mini_UAS": {
                    "shape": "circle",
                    "radius_m": 200,
                    "group": 1,
                    "description": "Test drone",
                }
            },
        }
        config_file = tmp_path / "config.yaml"
        config_file.write_text(yaml.dump(config_data))

        csv_file = tmp_path / "range.csv"
        csv_file.write_text(
            "latitude,longitude\n"
            "34.5000,-117.2000\n"
            "34.5900,-117.2000\n"
            "34.5900,-117.1000\n"
        )

        config = load_config(str(config_file))
        points = load_range_polygon_csv(str(csv_file))

        assert "aircraft" in config
        assert len(points) == 3

    def test_rectangle_placement_area_decreases_with_larger_shape(self, large_square):
        """Larger rectangles should have less placement freedom."""
        _, _, _, info_small = can_rectangle_fit(
            large_square, length=100, width=50, angle_step=5.0
        )
        _, _, _, info_large = can_rectangle_fit(
            large_square, length=4000, width=2000, angle_step=5.0
        )
        # Both fit, but larger rectangle has less room to move
        assert info_small["placement_area_m2"] > info_large["placement_area_m2"]
