"""Контекстный менеджер GeoSession: HTTP-клиент, rate-limit, телеметрия и кеш."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

import httpx

from fairpoint.geo import to_grid_cell
from fairpoint.models import Coord, GridCell, TravelMode

RouteKey = tuple[TravelMode, GridCell, GridCell]
DEFAULT_USER_AGENT = "FairPoint/0.1 (masters-project; contact: fairpoint@local)"
DEFAULT_HOST_DELAYS: dict[str, float] = {"nominatim.openstreetmap.org": 1.05}


@dataclass(frozen=True, slots=True)
class SessionTelemetry:
    """Телеметрия одной сессии запросов к внешним гео-API."""

    api_calls: int
    cache_hits: int
    elapsed_ms: float


class GeoSession:
    """Управляет httpx.Client, rate-limit, телеметрией и атомарным сохранением кеша."""

    def __init__(
        self,
        cache_path: Path | None = None,
        timeout: float = 10.0,
        host_delays: dict[str, float] | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cache_path = cache_path
        self._timeout = timeout
        self._host_delays = dict(DEFAULT_HOST_DELAYS if host_delays is None else host_delays)
        self._transport = transport
        self._clock = clock
        self._sleep = sleep
        self.geocode_cache: dict[str, Coord] = {}
        self.route_cache: dict[RouteKey, float] = {}
        self.api_calls = 0
        self.cache_hits = 0
        self.elapsed_ms = 0.0
        self._dirty = False
        self._started_at = 0.0
        self._last_call: dict[str, float] = {}
        self._client: httpx.Client | None = None

    def __enter__(self) -> GeoSession:
        self._started_at = self._clock()
        self._load_cache()
        self._client = httpx.Client(
            timeout=self._timeout,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            transport=self._transport,
        )
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if self._dirty and self.cache_path is not None:
                self._save_cache()
        finally:
            if self._client is not None:
                self._client.close()
                self._client = None
            self.elapsed_ms = round((self._clock() - self._started_at) * 1000.0, 2)

    @property
    def telemetry(self) -> SessionTelemetry:
        elapsed = (
            self.elapsed_ms
            if self._client is None
            else round((self._clock() - self._started_at) * 1000.0, 2)
        )
        return SessionTelemetry(self.api_calls, self.cache_hits, elapsed)

    def get_json(
        self,
        url: str,
        params: list[tuple[str, str]] | dict[str, str] | None = None,
    ) -> object:
        """Выполняет GET-запрос с учётом rate-limit по хосту и возвращает JSON."""
        if self._client is None:
            raise RuntimeError("GeoSession must be used inside a 'with' block")
        host = httpx.URL(url).host
        delay = self._host_delays.get(host, 0.0)
        if delay > 0.0 and host in self._last_call:
            wait = delay - (self._clock() - self._last_call[host])
            if wait > 0.0:
                self._sleep(wait)
        self._last_call[host] = self._clock()
        self.api_calls += 1
        query = tuple(params) if isinstance(params, list) else params
        response = self._client.get(url, params=query)
        response.raise_for_status()
        result: object = response.json()
        return result

    def get_geocode(self, address: str) -> Coord | None:
        coord = self.geocode_cache.get(address.strip().lower())
        if coord is not None:
            self.cache_hits += 1
        return coord

    def put_geocode(self, address: str, coord: Coord) -> None:
        self.geocode_cache[address.strip().lower()] = coord
        self._dirty = True

    def get_route(self, mode: TravelMode, origin: Coord, dest: Coord) -> float | None:
        key: RouteKey = (mode, to_grid_cell(origin), to_grid_cell(dest))
        duration = self.route_cache.get(key)
        if duration is not None:
            self.cache_hits += 1
        return duration

    def put_route(self, mode: TravelMode, origin: Coord, dest: Coord, seconds: float) -> None:
        key: RouteKey = (mode, to_grid_cell(origin), to_grid_cell(dest))
        self.route_cache[key] = seconds
        self._dirty = True

    def _load_cache(self) -> None:
        if self.cache_path is None or not self.cache_path.exists():
            return
        try:
            raw: object = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        geo = raw.get("geocode")
        if isinstance(geo, dict):
            for addr, pair in geo.items():
                if isinstance(addr, str) and isinstance(pair, list) and len(pair) == 2:
                    self.geocode_cache[addr] = (float(pair[0]), float(pair[1]))
        routes = raw.get("routes")
        if isinstance(routes, dict):
            for key_str, sec in routes.items():
                if not isinstance(key_str, str) or not isinstance(sec, (int, float)):
                    continue
                parts = key_str.split("|")
                if len(parts) != 3 or parts[0] not in ("driving", "foot"):
                    continue
                mode: TravelMode = "driving" if parts[0] == "driving" else "foot"
                try:
                    a_lat, a_lon = (int(v) for v in parts[1].split(","))
                    b_lat, b_lon = (int(v) for v in parts[2].split(","))
                except ValueError:
                    continue
                self.route_cache[(mode, (a_lat, a_lon), (b_lat, b_lon))] = float(sec)

    def _save_cache(self) -> None:
        assert self.cache_path is not None
        payload = {
            "geocode": {k: [v[0], v[1]] for k, v in self.geocode_cache.items()},
            "routes": {
                f"{m}|{a[0]},{a[1]}|{b[0]},{b[1]}": sec
                for (m, a, b), sec in self.route_cache.items()
            },
        }
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.cache_path)
        self._dirty = False
