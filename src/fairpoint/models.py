"""Базовые доменные модели и типы проекта FairPoint."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Coord = tuple[float, float]
"""Неизменяемые географические координаты (lat, lon) в градусах."""

GridCell = tuple[int, int]
"""Хешируемая ячейка сетки (lat_idx, lon_idx) для ключей кеша маршрутов."""

TravelMode = Literal["driving", "foot"]
SelectionMode = Literal["fair", "fast"]
Category = Literal["cafe", "restaurant", "coworking"]

CATEGORY_PRESETS: dict[Category, set[str]] = {
    "cafe": {"amenity:cafe", "shop:coffee", "shop:bakery"},
    "restaurant": {"amenity:restaurant", "amenity:fast_food", "amenity:pub"},
    "coworking": {"amenity:coworking_space", "office:coworking", "amenity:library"},
}


@dataclass(frozen=True, slots=True)
class Participant:
    """Участник встречи с координатами старта и весом приоритета."""

    name: str
    coord: Coord
    weight: float = 1.0
    address: str | None = None

    def __post_init__(self) -> None:
        if self.weight <= 0:
            raise ValueError("weight must be positive")
        lat, lon = self.coord
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError(f"invalid coordinates: {self.coord}")


@dataclass(frozen=True, slots=True)
class Venue:
    """Кандидатное заведение, найденное на карте."""

    osm_id: int
    name: str
    category: Category
    coord: Coord
    tags: frozenset[str] = field(default_factory=frozenset)
    address: str = ""


def match_category(
    tags: set[str] | frozenset[str],
    categories: list[Category],
) -> Category | None:
    """Определяет категорию места через пересечение множеств OSM-тегов."""
    for category in categories:
        if tags & CATEGORY_PRESETS[category]:
            return category
    return None
