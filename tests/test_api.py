"""Интеграционные тесты FastAPI-сервиса через TestClient на моках без сети."""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from fairpoint.api import create_app


def _make_transport(
    *,
    geocode_found: bool = True,
    venues_found: bool = True,
    osrm_ok: bool = True,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "nominatim.openstreetmap.org":
            if not geocode_found:
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[{"lat": "56.8380", "lon": "60.5975"}])

        if host == "photon.komoot.io":
            if not venues_found:
                return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
            return httpx.Response(
                200,
                json={
                    "type": "FeatureCollection",
                    "features": [
                        {
                            "geometry": {"type": "Point", "coordinates": [60.6250, 56.8410]},
                            "properties": {
                                "osm_id": 1001,
                                "name": "Simple Coffee",
                                "osm_key": "amenity",
                                "osm_value": "cafe",
                                "street": "проспект Ленина",
                                "housenumber": "46",
                            },
                        },
                        {
                            "geometry": {"type": "Point", "coordinates": [60.6280, 56.8420]},
                            "properties": {
                                "osm_id": 1002,
                                "name": "Гастроли",
                                "osm_key": "amenity",
                                "osm_value": "restaurant",
                                "street": "8 Марта",
                                "housenumber": "4",
                            },
                        },
                    ],
                },
            )

        if host == "router.project-osrm.org":
            if not osrm_ok:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "code": "Ok",
                    "durations": [
                        [360.0, 540.0],
                        [420.0, 480.0],
                    ],
                },
            )

        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_health_endpoint(tmp_path: Path) -> None:
    app = create_app(cache_path=tmp_path / "cache.json", transport=_make_transport())
    client = TestClient(app)

    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_search_success_with_address_and_coords(tmp_path: Path) -> None:
    app = create_app(cache_path=tmp_path / "cache.json", transport=_make_transport())
    client = TestClient(app)

    payload = {
        "participants": [
            {"name": "Аня", "address": "Екатеринбург, Площадь 1905 года", "weight": 1.0},
            {"name": "Борис", "lat": 56.8440, "lon": 60.6538, "weight": 1.0},
        ],
        "categories": ["cafe", "restaurant"],
        "travel_mode": "driving",
        "selection_mode": "fair",
    }
    resp = client.post("/api/search", json=payload)

    assert resp.status_code == 200
    body = resp.json()
    assert body["routing_source"] == "osrm"
    assert len(body["rankings"]) == 2
    assert body["rankings"][0]["venue"]["name"] == "Simple Coffee"
    assert len(body["category_summary"]) == 2
    assert body["telemetry"]["api_calls"] >= 3
    assert "osm_id,name,category" in body["summary_csv"]


def test_search_falls_back_when_osrm_unavailable(tmp_path: Path) -> None:
    app = create_app(
        cache_path=tmp_path / "cache.json",
        transport=_make_transport(osrm_ok=False),
    )
    client = TestClient(app)

    payload = {
        "participants": [
            {"name": "Аня", "lat": 56.8380, "lon": 60.5975},
            {"name": "Борис", "lat": 56.8440, "lon": 60.6538},
        ],
        "categories": ["cafe", "restaurant"],
        "travel_mode": "foot",
        "selection_mode": "fast",
    }
    resp = client.post("/api/search", json=payload)

    assert resp.status_code == 200
    body = resp.json()
    assert body["routing_source"] == "haversine_fallback"
    assert len(body["rankings"]) == 2
    assert body["rankings"][0]["mean_min"] > 0


def test_search_returns_422_when_address_not_found(tmp_path: Path) -> None:
    app = create_app(
        cache_path=tmp_path / "cache.json",
        transport=_make_transport(geocode_found=False),
    )
    client = TestClient(app)

    payload = {
        "participants": [
            {"name": "Аня", "address": "Несуществующая улица 999"},
            {"name": "Борис", "lat": 56.8440, "lon": 60.6538},
        ],
        "categories": ["cafe"],
    }
    resp = client.post("/api/search", json=payload)

    assert resp.status_code == 422
    assert resp.json()["error"] == "address_not_found"


def test_search_returns_404_when_no_venues_found(tmp_path: Path) -> None:
    app = create_app(
        cache_path=tmp_path / "cache.json",
        transport=_make_transport(venues_found=False),
    )
    client = TestClient(app)

    payload = {
        "participants": [
            {"name": "Аня", "lat": 56.8380, "lon": 60.5975},
            {"name": "Борис", "lat": 56.8440, "lon": 60.6538},
        ],
        "categories": ["coworking"],
    }
    resp = client.post("/api/search", json=payload)

    assert resp.status_code == 404
    assert resp.json()["error"] == "no_venues_found"


def test_search_validates_payload_constraints(tmp_path: Path) -> None:
    app = create_app(cache_path=tmp_path / "cache.json", transport=_make_transport())
    client = TestClient(app)

    resp_one = client.post(
        "/api/search",
        json={"participants": [{"name": "Аня", "lat": 56.838, "lon": 60.597}]},
    )
    assert resp_one.status_code == 422

    resp_no_loc = client.post(
        "/api/search",
        json={
            "participants": [
                {"name": "Аня"},
                {"name": "Борис", "lat": 56.844, "lon": 60.653},
            ]
        },
    )
    assert resp_no_loc.status_code == 422


def test_search_csv_endpoint_and_index_page(tmp_path: Path) -> None:
    app = create_app(cache_path=tmp_path / "cache.json", transport=_make_transport())
    client = TestClient(app)

    payload = {
        "participants": [
            {"name": "Аня", "lat": 56.8380, "lon": 60.5975},
            {"name": "Борис", "lat": 56.8440, "lon": 60.6538},
        ],
        "categories": ["cafe", "restaurant"],
    }
    csv_resp = client.post("/api/search/csv", json=payload)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "Simple Coffee" in csv_resp.text

    home = client.get("/")
    assert home.status_code == 200
    assert "FairPoint" in home.text
