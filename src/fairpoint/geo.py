"""Геодезические расчёты: гаверсинус, взвешенный центроид, сетка и fallback-время."""

from __future__ import annotations

import math

from fairpoint.models import Coord, GridCell, Participant, TravelMode

EARTH_RADIUS_M: float = 6_371_000.0
DETOUR_FACTOR: float = 1.35
GRID_STEP_DEG: float = 0.001  # ~111 м по широте

# Средние городские скорости (м/с) для резервного расчёта при недоступности OSRM.
AVG_SPEED_MPS: dict[TravelMode, float] = {
    "driving": 30_000.0 / 3_600.0,  # ~30 км/ч по городу
    "foot": 5_000.0 / 3_600.0,  # ~5 км/ч пешком
}


def haversine_m(a: Coord, b: Coord) -> float:
    """Расстояние по дуге большого круга между двумя точками в метрах."""
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    sin_half_lat = math.sin(dlat / 2.0)
    sin_half_lon = math.sin(dlon / 2.0)
    h = (
        sin_half_lat * sin_half_lat
        + math.cos(lat1) * math.cos(lat2) * sin_half_lon * sin_half_lon
    )
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, h)))


def weighted_centroid(participants: list[Participant]) -> Coord:
    """Вычисляет взвешенный географический центр (lat, lon) для списка участников."""
    if not participants:
        raise ValueError("participants list must not be empty")
    total_weight = sum(p.weight for p in participants)
    lat = sum(p.coord[0] * p.weight for p in participants) / total_weight
    lon = sum(p.coord[1] * p.weight for p in participants) / total_weight
    return (lat, lon)


def to_grid_cell(coord: Coord, step_deg: float = GRID_STEP_DEG) -> GridCell:
    """Округляет координаты до ячейки сетки GridCell — хешируемого ключа кеша."""
    if step_deg <= 0:
        raise ValueError("step_deg must be positive")
    lat, lon = coord
    return (round(lat / step_deg), round(lon / step_deg))


def estimate_travel_seconds(
    origin: Coord,
    destination: Coord,
    mode: TravelMode,
    detour_factor: float = DETOUR_FACTOR,
) -> float:
    """Оценивает время в пути (сек) по гаверсинусу с коэффициентом извилистости."""
    if detour_factor <= 0:
        raise ValueError("detour_factor must be positive")
    distance_m = haversine_m(origin, destination) * detour_factor
    return distance_m / AVG_SPEED_MPS[mode]


def destination_bbox(
    center: Coord,
    radius_m: float,
) -> tuple[float, float, float, float]:
    """Возвращает bbox (min_lon, min_lat, max_lon, max_lat) для радиуса вокруг точки."""
    if radius_m < 0:
        raise ValueError("radius_m must be non-negative")
    lat, lon = center
    delta_lat = math.degrees(radius_m / EARTH_RADIUS_M)
    cos_lat = max(math.cos(math.radians(lat)), 1e-6)
    delta_lon = math.degrees(radius_m / (EARTH_RADIUS_M * cos_lat))
    return (
        max(-180.0, lon - delta_lon),
        max(-90.0, lat - delta_lat),
        min(180.0, lon + delta_lon),
        min(90.0, lat + delta_lat),
    )
