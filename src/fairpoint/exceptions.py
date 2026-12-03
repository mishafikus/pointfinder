"""Собственные исключения проекта FairPoint."""

from __future__ import annotations


class FairPointError(Exception):
    """Базовое доменное исключение сервиса FairPoint."""


class AddressNotFoundError(FairPointError):
    """Nominatim не смог геокодировать переданный адрес (HTTP 422)."""

    def __init__(self, address: str) -> None:
        self.address = address
        super().__init__(f"Адрес не найден: {address!r}")


class NoVenuesFoundError(FairPointError):
    """В заданных кольцах поиска не найдено подходящих заведений (HTTP 404)."""

    def __init__(self, categories: list[str], max_radius_m: float) -> None:
        self.categories = categories
        self.max_radius_m = max_radius_m
        cats = ", ".join(categories)
        super().__init__(
            f"Заведения категорий [{cats}] не найдены в радиусе {int(max_radius_m)} м"
        )


class RoutingUnavailableError(FairPointError):
    """OSRM недоступен или вернул ошибку — нужен fallback на гаверсинус."""
