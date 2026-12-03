"""Клиенты внешних гео-API: Nominatim, Photon и OSRM Table API."""

from __future__ import annotations

import httpx

from fairpoint.exceptions import (
    AddressNotFoundError,
    FairPointError,
    RoutingUnavailableError,
)
from fairpoint.geo import estimate_travel_seconds
from fairpoint.models import (
    CATEGORY_PRESETS,
    Category,
    Coord,
    TravelMode,
    Venue,
    match_category,
)
from fairpoint.session import GeoSession

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
PHOTON_URL = "https://photon.komoot.io/reverse"
OSRM_TABLE_URL = "https://router.project-osrm.org/table/v1/{mode}/{coords}"


def geocode_address(session: GeoSession, address: str) -> Coord:
    """Геокодирует адрес через Nominatim с использованием локального кеша."""
    cached = session.get_geocode(address)
    if cached is not None:
        return cached
    try:
        data = session.get_json(
            NOMINATIM_URL,
            params=[("q", address), ("format", "jsonv2"), ("limit", "1")],
        )
    except httpx.HTTPError as exc:
        raise FairPointError(f"Ошибка геокодирования Nominatim: {exc}") from exc
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise AddressNotFoundError(address)
    first = data[0]
    try:
        coord: Coord = (float(first["lat"]), float(first["lon"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise AddressNotFoundError(address) from exc
    session.put_geocode(address, coord)
    return coord


def fetch_venues(
    session: GeoSession,
    center: Coord,
    radius_m: float,
    categories: list[Category],
    limit: int = 25,
) -> list[Venue]:
    """Ищет реальные заведения (POI) вокруг точки через Photon по osm_tag."""
    if not categories:
        return []
    tags = sorted({tag for cat in categories for tag in CATEGORY_PRESETS[cat]})
    params: list[tuple[str, str]] = [
        ("lat", f"{center[0]:.6f}"),
        ("lon", f"{center[1]:.6f}"),
        ("radius", f"{max(radius_m / 1000.0, 0.1):.2f}"),
        ("limit", str(limit)),
        *[("osm_tag", tag) for tag in tags],
    ]
    try:
        data = session.get_json(PHOTON_URL, params=params)
    except httpx.HTTPError as exc:
        raise FairPointError(f"Ошибка поиска мест Photon: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("features"), list):
        return []

    venues: list[Venue] = []
    for item in data["features"]:
        if not isinstance(item, dict):
            continue
        props = item.get("properties")
        geom = item.get("geometry")
        if not isinstance(props, dict) or not isinstance(geom, dict):
            continue
        coords = geom.get("coordinates")
        name = str(props.get("name") or "").strip()
        osm_id = props.get("osm_id")
        if not name or not isinstance(osm_id, int):
            continue
        if not isinstance(coords, list) or len(coords) < 2:
            continue
        venue_tags = {f"{props.get('osm_key', '')}:{props.get('osm_value', '')}"}
        category = match_category(venue_tags, categories)
        if category is None:
            continue
        street = str(props.get("street") or "").strip()
        house = str(props.get("housenumber") or "").strip()
        addr = f"{street} {house}".strip()
        venues.append(
            Venue(
                osm_id=osm_id,
                name=name,
                category=category,
                coord=(float(coords[1]), float(coords[0])),
                tags=frozenset(venue_tags),
                address=addr,
            )
        )
    return venues


def fetch_duration_matrix(
    session: GeoSession,
    origins: list[Coord],
    destinations: list[Coord],
    mode: TravelMode,
) -> list[list[float]]:
    """Запрашивает матрицу длительностей (сек) одним пакетным вызовом OSRM Table API."""
    if not origins or not destinations:
        return []
    cached = [
        [session.get_route(mode, orig, dest) for dest in destinations]
        for orig in origins
    ]
    if all(val is not None for row in cached for val in row):
        return [[val for val in row if val is not None] for row in cached]

    all_points = origins + destinations
    coords_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in all_points)
    sources = ";".join(str(i) for i in range(len(origins)))
    dests = ";".join(str(len(origins) + j) for j in range(len(destinations)))
    url = OSRM_TABLE_URL.format(mode=mode, coords=coords_str)
    try:
        data = session.get_json(
            url,
            params={"sources": sources, "destinations": dests, "annotations": "duration"},
        )
    except httpx.HTTPError as exc:
        raise RoutingUnavailableError(f"OSRM недоступен: {exc}") from exc

    if not isinstance(data, dict) or data.get("code") != "Ok":
        raise RoutingUnavailableError("OSRM вернул некорректный статус")
    durations = data.get("durations")
    if not isinstance(durations, list) or len(durations) != len(origins):
        raise RoutingUnavailableError("Некорректная матрица длительностей OSRM")

    result: list[list[float]] = []
    for i, row in enumerate(durations):
        if not isinstance(row, list) or len(row) != len(destinations):
            raise RoutingUnavailableError("Некорректная строка матрицы OSRM")
        row_out: list[float] = []
        for j, cell in enumerate(row):
            if isinstance(cell, (int, float)):
                sec = float(cell)
                session.put_route(mode, origins[i], destinations[j], sec)
            elif cell is None:
                sec = estimate_travel_seconds(origins[i], destinations[j], mode)
            else:
                raise RoutingUnavailableError("Некорректное значение длительности OSRM")
            row_out.append(sec)
        result.append(row_out)
    return result
