"""Оркестрация сценария подбора справедливой точки встречи."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from fairpoint.analytics import CategorySummary, VenueRanking, build_analytics_report
from fairpoint.clients import geocode_address
from fairpoint.exceptions import AddressNotFoundError
from fairpoint.geo import weighted_centroid
from fairpoint.models import Category, Coord, Participant, SelectionMode, TravelMode
from fairpoint.search import RoutingSource, collect_candidates, compute_duration_matrix
from fairpoint.session import GeoSession, SessionTelemetry

DEFAULT_CACHE_PATH = Path(".fairpoint_cache.json")


@dataclass(frozen=True, slots=True)
class ParticipantInput:
    """Входные данные участника: координаты с карты либо текстовый адрес."""

    name: str
    weight: float = 1.0
    coord: Coord | None = None
    address: str | None = None


@dataclass(frozen=True, slots=True)
class SearchResult:
    """Полный результат подбора точки встречи для передачи в API."""

    centroid: Coord
    participants: list[Participant]
    used_radius_m: float
    routing_source: RoutingSource
    rankings: list[VenueRanking]
    category_summary: list[CategorySummary]
    summary_csv: str
    telemetry: SessionTelemetry


def find_meeting_points(
    inputs: list[ParticipantInput],
    categories: list[Category],
    travel_mode: TravelMode = "driving",
    selection_mode: SelectionMode = "fair",
    target_count: int = 12,
    top_n: int = 8,
    cache_path: Path | None = DEFAULT_CACHE_PATH,
    transport: httpx.BaseTransport | None = None,
) -> SearchResult:
    """Геокодирует участников, ищет заведения кольцами, считает матрицу и аналитику."""
    if len(inputs) < 2 or len(inputs) > 8:
        raise ValueError("participants count must be between 2 and 8")
    if not categories:
        raise ValueError("at least one category is required")

    with GeoSession(cache_path=cache_path, transport=transport) as session:
        participants: list[Participant] = []
        for item in inputs:
            if item.coord is not None:
                coord = item.coord
            elif item.address and item.address.strip():
                coord = geocode_address(session, item.address.strip())
            else:
                raise AddressNotFoundError("")
            participants.append(
                Participant(
                    name=item.name,
                    coord=coord,
                    weight=item.weight,
                    address=item.address,
                )
            )

        centroid = weighted_centroid(participants)
        venues, used_radius = collect_candidates(
            session,
            centroid,
            categories,
            target_count=target_count,
        )
        durations_sec, routing_source = compute_duration_matrix(
            session,
            participants,
            venues,
            travel_mode,
        )
        report = build_analytics_report(
            participants,
            venues,
            durations_sec,
            mode=selection_mode,
            top_n=top_n,
        )

    return SearchResult(
        centroid=centroid,
        participants=participants,
        used_radius_m=used_radius,
        routing_source=routing_source,
        rankings=report.rankings,
        category_summary=report.category_summary,
        summary_csv=report.summary_csv,
        telemetry=session.telemetry,
    )
