"""Ленивый поиск кандидатов кольцами и расчёт матрицы времён с fallback."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Literal

from fairpoint.clients import fetch_duration_matrix, fetch_venues
from fairpoint.exceptions import NoVenuesFoundError, RoutingUnavailableError
from fairpoint.geo import estimate_travel_seconds, haversine_m
from fairpoint.models import Category, Coord, Participant, TravelMode, Venue
from fairpoint.session import GeoSession

DEFAULT_RING_RADII_M: tuple[float, ...] = (800.0, 1_600.0, 3_000.0, 5_000.0)
RoutingSource = Literal["osrm", "haversine_fallback"]


def iter_candidate_rings(
    session: GeoSession,
    center: Coord,
    categories: list[Category],
    radii_m: tuple[float, ...] = DEFAULT_RING_RADII_M,
    limit_per_ring: int = 25,
) -> Iterator[tuple[float, list[Venue]]]:
    """Лениво расширяет радиус поиска кольцами вокруг центра и дедуплицирует по osm_id."""
    seen_ids: set[int] = set()
    for radius_m in radii_m:
        raw = fetch_venues(session, center, radius_m, categories, limit=limit_per_ring)
        fresh: list[Venue] = []
        for venue in raw:
            if venue.osm_id in seen_ids:
                continue
            if haversine_m(center, venue.coord) > radius_m:
                continue
            seen_ids.add(venue.osm_id)
            fresh.append(venue)
        yield radius_m, fresh


def collect_candidates(
    session: GeoSession,
    center: Coord,
    categories: list[Category],
    target_count: int = 12,
    radii_m: tuple[float, ...] = DEFAULT_RING_RADII_M,
) -> tuple[list[Venue], float]:
    """Собирает кандидатов из генератора и останавливается сразу по достижении target_count."""
    if target_count <= 0:
        raise ValueError("target_count must be positive")
    collected: list[Venue] = []
    used_radius = radii_m[0] if radii_m else 0.0
    for radius_m, batch in iter_candidate_rings(session, center, categories, radii_m):
        used_radius = radius_m
        collected.extend(batch)
        if len(collected) >= target_count:
            break
    if not collected:
        raise NoVenuesFoundError(list(categories), used_radius)
    return collected[:target_count], used_radius


def compute_duration_matrix(
    session: GeoSession,
    participants: list[Participant],
    venues: list[Venue],
    mode: TravelMode,
) -> tuple[list[list[float]], RoutingSource]:
    """Считает матрицу времён через OSRM или автоматически переходит на гаверсинус."""
    origins = [p.coord for p in participants]
    destinations = [v.coord for v in venues]
    try:
        return fetch_duration_matrix(session, origins, destinations, mode), "osrm"
    except RoutingUnavailableError:
        fallback = [
            [estimate_travel_seconds(orig, dest, mode) for dest in destinations]
            for orig in origins
        ]
        return fallback, "haversine_fallback"
