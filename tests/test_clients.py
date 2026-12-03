"""Тесты для exceptions.py, GeoSession и API-клиентов на моках без походов в сеть."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from fairpoint.clients import fetch_duration_matrix, fetch_venues, geocode_address
from fairpoint.exceptions import (
    AddressNotFoundError,
    FairPointError,
    NoVenuesFoundError,
    RoutingUnavailableError,
)
from fairpoint.geo import estimate_travel_seconds
from fairpoint.models import Coord
from fairpoint.session import DEFAULT_USER_AGENT, GeoSession

SQUARE_1905: Coord = (56.8380, 60.5975)
URFU_MAIN: Coord = (56.8440, 60.6538)
CAFE_COORD: Coord = (56.8402, 60.6180)


def test_exception_messages_and_hierarchy() -> None:
    err_addr = AddressNotFoundError("Несуществующая ул. 999")
    err_venues = NoVenuesFoundError(["cafe", "coworking"], 2500.0)
    err_route = RoutingUnavailableError("timeout")

    assert isinstance(err_addr, FairPointError)
    assert isinstance(err_venues, FairPointError)
    assert isinstance(err_route, FairPointError)
    assert "Несуществующая ул. 999" in str(err_addr)
    assert "cafe, coworking" in str(err_venues)
    assert "2500" in str(err_venues)


def test_geosession_requires_context_manager() -> None:
    session = GeoSession()
    with pytest.raises(RuntimeError, match="with"):
        session.get_json("https://example.com")


def test_geosession_rate_limit_and_user_agent() -> None:
    seen_agents: list[str] = []
    now = [100.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)
        now[0] += dt

    def handler(request: httpx.Request) -> httpx.Response:
        seen_agents.append(request.headers["User-Agent"])
        return httpx.Response(200, json=[{"lat": "56.8380", "lon": "60.5975"}])

    transport = httpx.MockTransport(handler)
    with GeoSession(transport=transport, clock=fake_clock, sleep=fake_sleep) as session:
        geocode_address(session, "Екатеринбург, Ленина 1")
        now[0] += 0.2
        geocode_address(session, "Екатеринбург, Ленина 2")

    assert seen_agents == [DEFAULT_USER_AGENT, DEFAULT_USER_AGENT]
    assert len(sleeps) == 1
    assert sleeps[0] == pytest.approx(0.85, abs=1e-6)
    assert session.telemetry.api_calls == 2
    assert session.telemetry.cache_hits == 0
    assert session.telemetry.elapsed_ms >= 1000.0


def test_geosession_saves_cache_atomically_even_on_error(tmp_path: Path) -> None:
    cache_file = tmp_path / "cache.json"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"lat": "56.8380", "lon": "60.5975"}])

    transport = httpx.MockTransport(handler)
    with pytest.raises(RuntimeError, match="boom"):
        with GeoSession(cache_path=cache_file, transport=transport, host_delays={}) as session:
            geocode_address(session, "Площадь 1905 года")
            session.put_route("driving", SQUARE_1905, URFU_MAIN, 415.0)
            raise RuntimeError("boom")

    assert cache_file.exists()
    assert not cache_file.with_suffix(".json.tmp").exists()

    def fail_if_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Network should not be called on cache hit")

    with GeoSession(
        cache_path=cache_file,
        transport=httpx.MockTransport(fail_if_called),
    ) as session2:
        coord = geocode_address(session2, "  площадь 1905 года  ")
        cached_sec = session2.get_route("driving", SQUARE_1905, URFU_MAIN)

    assert coord == SQUARE_1905
    assert cached_sec == pytest.approx(415.0)
    assert session2.telemetry.api_calls == 0
    assert session2.telemetry.cache_hits == 2


def test_geocode_address_not_found_and_http_error() -> None:
    empty_transport = httpx.MockTransport(lambda req: httpx.Response(200, json=[]))
    with GeoSession(transport=empty_transport, host_delays={}) as session:
        with pytest.raises(AddressNotFoundError):
            geocode_address(session, "Нигде на Земле")

    err_transport = httpx.MockTransport(lambda req: httpx.Response(503))
    with GeoSession(transport=err_transport, host_delays={}) as session:
        with pytest.raises(FairPointError, match="Nominatim"):
            geocode_address(session, "Екатеринбург")


def test_fetch_venues_parses_photon_geojson_and_filters_tags() -> None:
    captured_tags: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_tags.extend(request.url.params.get_list("osm_tag"))
        payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "geometry": {"type": "Point", "coordinates": [60.6180, 56.8402]},
                    "properties": {
                        "osm_id": 101,
                        "name": "Simple Coffee",
                        "osm_key": "amenity",
                        "osm_value": "cafe",
                        "street": "проспект Ленина",
                        "housenumber": "46",
                    },
                },
                {
                    "geometry": {"type": "Point", "coordinates": [60.6190, 56.8410]},
                    "properties": {
                        "osm_id": 102,
                        "name": "",
                        "osm_key": "amenity",
                        "osm_value": "cafe",
                    },
                },
                {
                    "geometry": {"type": "Point", "coordinates": [60.6200, 56.8420]},
                    "properties": {
                        "osm_id": 103,
                        "name": "Остановка",
                        "osm_key": "highway",
                        "osm_value": "bus_stop",
                    },
                },
            ],
        }
        return httpx.Response(200, json=payload)

    with GeoSession(transport=httpx.MockTransport(handler)) as session:
        venues = fetch_venues(session, SQUARE_1905, radius_m=1500.0, categories=["cafe"])

    assert "amenity:cafe" in captured_tags
    assert len(venues) == 1
    assert venues[0].osm_id == 101
    assert venues[0].name == "Simple Coffee"
    assert venues[0].category == "cafe"
    assert venues[0].coord == CAFE_COORD
    assert venues[0].address == "проспект Ленина 46"


def test_fetch_duration_matrix_uses_osrm_and_grid_cache() -> None:
    requests_seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.url)
        return httpx.Response(
            200,
            json={
                "code": "Ok",
                "durations": [
                    [300.0, 540.0],
                    [420.0, None],
                ],
            },
        )

    origins = [SQUARE_1905, URFU_MAIN]
    dests = [CAFE_COORD, (56.8350, 60.6100)]

    with GeoSession(transport=httpx.MockTransport(handler)) as session:
        matrix = fetch_duration_matrix(session, origins, dests, "driving")
        assert len(requests_seen) == 1
        assert "/table/v1/driving/" in requests_seen[0].path
        assert requests_seen[0].params["sources"] == "0;1"
        assert requests_seen[0].params["destinations"] == "2;3"
        assert matrix[0] == [300.0, 540.0]
        assert matrix[1][0] == 420.0
        assert matrix[1][1] == pytest.approx(
            estimate_travel_seconds(URFU_MAIN, dests[1], "driving")
        )

        cached_only = fetch_duration_matrix(session, [SQUARE_1905], [CAFE_COORD], "driving")
        assert cached_only == [[300.0]]
        assert session.telemetry.api_calls == 1
        assert session.telemetry.cache_hits == 1


def test_fetch_duration_matrix_raises_routing_unavailable() -> None:
    err_transport = httpx.MockTransport(lambda req: httpx.Response(503))
    with GeoSession(transport=err_transport) as session:
        with pytest.raises(RoutingUnavailableError):
            fetch_duration_matrix(session, [SQUARE_1905], [CAFE_COORD], "foot")

    bad_status = httpx.MockTransport(lambda req: httpx.Response(200, json={"code": "NoRoute"}))
    with GeoSession(transport=bad_status) as session:
        with pytest.raises(RoutingUnavailableError):
            fetch_duration_matrix(session, [SQUARE_1905], [CAFE_COORD], "foot")
