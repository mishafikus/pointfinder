"""Веб-сервис FastAPI для FairPoint: REST API, CSV-экспорт и раздача статики."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from fairpoint import __version__
from fairpoint.exceptions import (
    AddressNotFoundError,
    FairPointError,
    NoVenuesFoundError,
)
from fairpoint.models import Category, SelectionMode, TravelMode
from fairpoint.service import (
    DEFAULT_CACHE_PATH,
    ParticipantInput,
    SearchResult,
    find_meeting_points,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ParticipantPayload(BaseModel):
    """Схема одного участника в HTTP-запросе."""

    name: str = Field(min_length=1, max_length=60)
    weight: float = Field(default=1.0, gt=0.0, le=10.0)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    address: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _check_location(self) -> ParticipantPayload:
        has_coords = self.lat is not None and self.lon is not None
        has_address = bool(self.address and self.address.strip())
        if not has_coords and not has_address:
            raise ValueError("Нужно указать координаты (lat, lon) либо адрес")
        return self

    def to_input(self) -> ParticipantInput:
        coord = (
            (self.lat, self.lon)
            if self.lat is not None and self.lon is not None
            else None
        )
        return ParticipantInput(
            name=self.name,
            weight=self.weight,
            coord=coord,
            address=self.address,
        )


def _default_categories() -> list[Category]:
    return ["cafe", "restaurant"]


class SearchRequest(BaseModel):
    """Запрос на подбор справедливой точки встречи."""

    participants: list[ParticipantPayload] = Field(min_length=2, max_length=8)
    categories: list[Category] = Field(
        default_factory=_default_categories,
        min_length=1,
    )
    travel_mode: TravelMode = "driving"
    selection_mode: SelectionMode = "fair"
    top_n: int = Field(default=8, ge=1, le=20)


def _serialize_result(result: SearchResult) -> dict[str, Any]:
    data = asdict(result)
    for item in data["rankings"]:
        item["venue"]["tags"] = sorted(item["venue"]["tags"])
    return data


def create_app(
    cache_path: Path | None = DEFAULT_CACHE_PATH,
    transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    """Создаёт и настраивает экземпляр FastAPI-приложения FairPoint."""
    application = FastAPI(title="FairPoint", version=__version__)

    @application.exception_handler(AddressNotFoundError)
    async def handle_address_error(
        request: Request,
        exc: AddressNotFoundError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": "address_not_found",
                "detail": str(exc),
                "address": exc.address,
            },
        )

    @application.exception_handler(NoVenuesFoundError)
    async def handle_no_venues_error(
        request: Request,
        exc: NoVenuesFoundError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={
                "error": "no_venues_found",
                "detail": str(exc),
                "categories": exc.categories,
                "max_radius_m": exc.max_radius_m,
            },
        )

    @application.exception_handler(FairPointError)
    async def handle_fairpoint_error(
        request: Request,
        exc: FairPointError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=502,
            content={"error": "upstream_error", "detail": str(exc)},
        )

    @application.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @application.post("/api/search")
    def search(payload: SearchRequest) -> dict[str, Any]:
        result = find_meeting_points(
            inputs=[p.to_input() for p in payload.participants],
            categories=payload.categories,
            travel_mode=payload.travel_mode,
            selection_mode=payload.selection_mode,
            top_n=payload.top_n,
            cache_path=cache_path,
            transport=transport,
        )
        return _serialize_result(result)

    @application.post("/api/search/csv")
    def search_csv(payload: SearchRequest) -> PlainTextResponse:
        result = find_meeting_points(
            inputs=[p.to_input() for p in payload.participants],
            categories=payload.categories,
            travel_mode=payload.travel_mode,
            selection_mode=payload.selection_mode,
            top_n=payload.top_n,
            cache_path=cache_path,
            transport=transport,
        )
        return PlainTextResponse(
            content=result.summary_csv,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="fairpoint_summary.csv"'},
        )

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @application.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    return application


app = create_app()
