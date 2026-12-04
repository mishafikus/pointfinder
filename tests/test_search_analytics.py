"""Тесты для ленивого генератора колец, fallback OSRM и pandas-аналитики."""

from __future__ import annotations

import httpx
import pytest

from fairpoint.analytics import build_analytics_report
from fairpoint.exceptions import NoVenuesFoundError
from fairpoint.geo import estimate_travel_seconds
from fairpoint.models import Coord, Participant, Venue
from fairpoint.search import (
    collect_candidates,
    compute_duration_matrix,
    iter_candidate_rings,
)
from fairpoint.session import GeoSession

CENTER: Coord = (56.8380, 60.5975)
NEAR_COORD: Coord = (56.8390, 60.5990)
MID_COORD: Coord = (56.8490, 60.5975)


def _photon_feature(osm_id: int, name: str, coord: Coord, osm_value: str = "cafe") -> dict[str, object]:
    return {
        "geometry": {"type": "Point", "coordinates": [coord[1], coord[0]]},
        "properties": {
            "osm_id": osm_id,
            "name": name,
            "osm_key": "amenity",
            "osm_value": osm_value,
        },
    }


def test_iter_candidate_rings_stops_lazily_when_target_reached() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [
                    _photon_feature(1, "Coffee 1", NEAR_COORD),
                    _photon_feature(2, "Coffee 2", (56.8385, 60.5985)),
                    _photon_feature(3, "Coffee 3", (56.8375, 60.5965)),
                ],
            },
        )

    with GeoSession(transport=httpx.MockTransport(handler)) as session:
        venues, used_radius = collect_candidates(
            session,
            CENTER,
            ["cafe"],
            target_count=2,
            radii_m=(800.0, 1_600.0, 3_000.0),
        )

    assert calls == 1
    assert used_radius == 800.0
    assert [v.osm_id for v in venues] == [1, 2]


def test_iter_candidate_rings_deduplicates_and_filters_by_ring_radius() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "type": "FeatureCollection",
                "features": [
                    _photon_feature(1, "Near Cafe", NEAR_COORD),
                    _photon_feature(2, "Mid Cafe", MID_COORD),
                ],
            },
        )

    with GeoSession(transport=httpx.MockTransport(handler)) as session:
        rings = list(
            iter_candidate_rings(session, CENTER, ["cafe"], radii_m=(800.0, 2_000.0))
        )

    assert len(rings) == 2
    assert rings[0][0] == 800.0
    assert [v.osm_id for v in rings[0][1]] == [1]
    assert rings[1][0] == 2_000.0
    assert [v.osm_id for v in rings[1][1]] == [2]


def test_collect_candidates_raises_when_nothing_found() -> None:
    empty = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    with GeoSession(transport=empty) as session:
        with pytest.raises(NoVenuesFoundError) as exc_info:
            collect_candidates(session, CENTER, ["coworking"], radii_m=(500.0, 1_500.0))

    assert exc_info.value.max_radius_m == 1_500.0
    assert exc_info.value.categories == ["coworking"]


def test_compute_duration_matrix_falls_back_to_haversine_when_osrm_down() -> None:
    participants = [
        Participant(name="Аня", coord=CENTER),
        Participant(name="Борис", coord=MID_COORD),
    ]
    venues = [Venue(osm_id=10, name="Simple", category="cafe", coord=NEAR_COORD)]

    down_transport = httpx.MockTransport(lambda req: httpx.Response(503))
    with GeoSession(transport=down_transport) as session:
        matrix, source = compute_duration_matrix(session, participants, venues, "driving")

    assert source == "haversine_fallback"
    assert matrix[0][0] == pytest.approx(estimate_travel_seconds(CENTER, NEAR_COORD, "driving"))
    assert matrix[1][0] == pytest.approx(estimate_travel_seconds(MID_COORD, NEAR_COORD, "driving"))

    ok_transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"code": "Ok", "durations": [[120.0], [360.0]]})
    )
    with GeoSession(transport=ok_transport) as session:
        matrix_ok, source_ok = compute_duration_matrix(session, participants, venues, "driving")

    assert source_ok == "osrm"
    assert matrix_ok == [[120.0], [360.0]]


def test_build_analytics_report_fair_vs_fast_and_weights() -> None:
    p1 = Participant(name="Аня", coord=CENTER, weight=1.0)
    p2 = Participant(name="Борис", coord=MID_COORD, weight=1.0)
    v_balanced = Venue(osm_id=1, name="Центр", category="cafe", coord=NEAR_COORD)
    v_skewed = Venue(osm_id=2, name="У Ани", category="restaurant", coord=CENTER)

    durations_sec = [
        [600.0, 120.0],
        [600.0, 840.0],
    ]

    fair_report = build_analytics_report(
        [p1, p2], [v_balanced, v_skewed], durations_sec, mode="fair"
    )
    assert fair_report.rankings[0].venue.osm_id == 1
    assert fair_report.rankings[0].max_min == pytest.approx(10.0)
    assert fair_report.rankings[0].mean_min == pytest.approx(10.0)
    assert fair_report.rankings[0].std_min == pytest.approx(0.0)
    assert fair_report.rankings[0].sum_min == pytest.approx(20.0)
    assert fair_report.rankings[0].participant_minutes == [10.0, 10.0]

    fast_report = build_analytics_report(
        [p1, p2], [v_balanced, v_skewed], durations_sec, mode="fast"
    )
    assert fast_report.rankings[0].venue.osm_id == 2
    assert fast_report.rankings[0].mean_min == pytest.approx(8.0)
    assert fast_report.rankings[0].sum_min == pytest.approx(16.0)

    p1_priority = Participant(name="Аня", coord=CENTER, weight=3.0)
    weighted_fair = build_analytics_report(
        [p1_priority, p2], [v_balanced, v_skewed], durations_sec, mode="fair"
    )
    assert weighted_fair.rankings[0].venue.osm_id == 2


def test_build_analytics_report_category_groupby_and_csv() -> None:
    participants = [
        Participant(name="Аня", coord=CENTER),
        Participant(name="Борис", coord=MID_COORD),
    ]
    venues = [
        Venue(osm_id=1, name="Кафе 1", category="cafe", coord=NEAR_COORD),
        Venue(osm_id=2, name="Кафе 2", category="cafe", coord=CENTER),
        Venue(osm_id=3, name="Ресторан 1", category="restaurant", coord=MID_COORD),
    ]
    durations_sec = [
        [300.0, 600.0, 900.0],
        [300.0, 600.0, 900.0],
    ]

    report = build_analytics_report(participants, venues, durations_sec, mode="fair")

    assert len(report.category_summary) == 2
    cafe_stats = report.category_summary[0]
    rest_stats = report.category_summary[1]

    assert cafe_stats.category == "cafe"
    assert cafe_stats.venues_count == 2
    assert cafe_stats.best_score == pytest.approx(5.0)
    assert cafe_stats.avg_mean_min == pytest.approx(7.5)

    assert rest_stats.category == "restaurant"
    assert rest_stats.venues_count == 1
    assert rest_stats.best_score == pytest.approx(15.0)

    lines = report.summary_csv.strip().splitlines()
    assert lines[0] == "osm_id,name,category,max_min,mean_min,std_min,sum_min,score"
    assert len(lines) == 4
    assert "Кафе 1" in lines[1]


def test_build_analytics_report_validates_inputs() -> None:
    p = Participant(name="Аня", coord=CENTER)
    v = Venue(osm_id=1, name="Кафе", category="cafe", coord=NEAR_COORD)

    with pytest.raises(ValueError, match="empty"):
        build_analytics_report([], [v], [])

    with pytest.raises(ValueError, match="shape"):
        build_analytics_report([p], [v], [[100.0, 200.0]])
