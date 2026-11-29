"""Юнит-тесты для базовых моделей и геодезии (Этап 1)."""

from __future__ import annotations

import pytest

from fairpoint.geo import (
    AVG_SPEED_MPS,
    DETOUR_FACTOR,
    destination_bbox,
    estimate_travel_seconds,
    haversine_m,
    to_grid_cell,
    weighted_centroid,
)
from fairpoint.models import Coord, GridCell, Participant, match_category

# Опорные точки в Екатеринбурге
SQUARE_1905: Coord = (56.8380, 60.5975)  # Площадь 1905 года
URFU_MAIN: Coord = (56.8440, 60.6538)  # Главный корпус УрФУ


def test_participant_validation() -> None:
    p = Participant(name="Анна", coord=SQUARE_1905, weight=1.5)
    assert p.coord == SQUARE_1905

    with pytest.raises(ValueError, match="weight"):
        Participant(name="Анна", coord=SQUARE_1905, weight=0.0)

    with pytest.raises(ValueError, match="coordinates"):
        Participant(name="Анна", coord=(95.0, 60.0))


def test_match_category_uses_tag_intersection() -> None:
    assert match_category({"amenity:cafe", "wifi:yes"}, ["restaurant", "cafe"]) == "cafe"
    assert (
        match_category({"amenity:cafe", "amenity:restaurant"}, ["restaurant", "cafe"])
        == "restaurant"
    )
    assert match_category({"highway:bus_stop"}, ["cafe", "restaurant", "coworking"]) is None


def test_haversine_zero_and_symmetry() -> None:
    assert haversine_m(SQUARE_1905, SQUARE_1905) == pytest.approx(0.0, abs=1e-9)
    d_ab = haversine_m(SQUARE_1905, URFU_MAIN)
    d_ba = haversine_m(URFU_MAIN, SQUARE_1905)
    assert d_ab == pytest.approx(d_ba, rel=1e-9)
    assert 3_300.0 < d_ab < 3_700.0


def test_weighted_centroid_equal_and_weighted() -> None:
    p1 = Participant(name="A", coord=(56.80, 60.50), weight=1.0)
    p2 = Participant(name="B", coord=(56.90, 60.70), weight=1.0)
    assert weighted_centroid([p1, p2]) == pytest.approx((56.85, 60.60))

    p_heavy = Participant(name="A", coord=(56.80, 60.50), weight=3.0)
    assert weighted_centroid([p_heavy, p2]) == pytest.approx((56.825, 60.55))

    with pytest.raises(ValueError, match="empty"):
        weighted_centroid([])


def test_to_grid_cell_hashable_and_quantized() -> None:
    c1 = to_grid_cell((56.8381, 60.5971))
    c2 = to_grid_cell((56.8384, 60.5973))
    c3 = to_grid_cell(URFU_MAIN)

    assert c1 == c2
    assert c1 != c3

    cache: dict[tuple[GridCell, GridCell], float] = {(c1, c3): 420.0}
    assert cache[(c2, c3)] == 420.0

    with pytest.raises(ValueError, match="step_deg"):
        to_grid_cell(SQUARE_1905, step_deg=0.0)


def test_estimate_travel_seconds_detour_and_modes() -> None:
    assert estimate_travel_seconds(SQUARE_1905, SQUARE_1905, "driving") == pytest.approx(0.0)

    drive_sec = estimate_travel_seconds(SQUARE_1905, URFU_MAIN, "driving")
    foot_sec = estimate_travel_seconds(SQUARE_1905, URFU_MAIN, "foot")
    expected_drive = haversine_m(SQUARE_1905, URFU_MAIN) * DETOUR_FACTOR / AVG_SPEED_MPS["driving"]

    assert drive_sec == pytest.approx(expected_drive)
    assert foot_sec == pytest.approx(drive_sec * (AVG_SPEED_MPS["driving"] / AVG_SPEED_MPS["foot"]))

    with pytest.raises(ValueError, match="detour_factor"):
        estimate_travel_seconds(SQUARE_1905, URFU_MAIN, "foot", detour_factor=0.0)


def test_destination_bbox_geometry() -> None:
    radius = 1_500.0
    min_lon, min_lat, max_lon, max_lat = destination_bbox(SQUARE_1905, radius)

    assert min_lon < SQUARE_1905[1] < max_lon
    assert min_lat < SQUARE_1905[0] < max_lat

    north_dist = haversine_m(SQUARE_1905, (max_lat, SQUARE_1905[1]))
    east_dist = haversine_m(SQUARE_1905, (SQUARE_1905[0], max_lon))
    assert north_dist == pytest.approx(radius, rel=0.02)
    assert east_dist == pytest.approx(radius, rel=0.02)

    with pytest.raises(ValueError, match="radius_m"):
        destination_bbox(SQUARE_1905, -10.0)
