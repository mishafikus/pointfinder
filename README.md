# FairPoint

Веб-сервис на **FastAPI** с лёгкой интерактивной страницей на **Leaflet** (без npm-сборки и БД) для подбора справедливой точки встречи в городе для компании из **2–8 человек**.

Пользователь добавляет участников по текстовому адресу или кликом на карте (по умолчанию — Екатеринбург), задаёт способ передвижения (`driving` / `foot`), категории мест (`cafe`, `restaurant`, `coworking`), веса приоритета и режим подбора:
- **`fair`** — минимум максимального времени в пути (критерий минимакса) и разброса между участниками: $\text{score} = \max + 0.25 \cdot \text{std}$;
- **`fast`** — минимум среднего (и суммарного) времени в пути: $\text{score} = \text{mean}$.

Сервис ищет реальные заведения рядом со взвешенным центроидом, считает матрицу длительностей маршрутов, строит аналитику в **`pandas`** и отдаёт топ мест, сводную статистику по категориям и экспорт в CSV.

---

## Быстрый старт

### 1. Установка (Python 3.10+)
```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

### 2. Запуск веб-сервиса
```powershell
.venv\Scripts\uvicorn.exe fairpoint.api:app --reload
```
После запуска:
- интерактивная карта: http://127.0.0.1:8000/
- Swagger UI (документация API): http://127.0.0.1:8000/docs

### 3. Тесты и проверка типов (без походов в сеть)
```powershell
.venv\Scripts\pytest.exe -v
.venv\Scripts\mypy.exe src tests
```

---

## Внешние API (без ключей и VPN)

| Сервис | Эндпоинт | Назначение | Особенности |
|---|---|---|---|
| **Nominatim** | `https://nominatim.openstreetmap.org/search` | Геокодирование адресов | Обязательный `User-Agent` и пауза ≥ `1.05` сек между запросами |
| **Photon** | `https://photon.komoot.io/reverse` | Поиск реальных POI вокруг координат | Фильтрация по `osm_tag` и радиусу в км (`overpass-api.de` не используется) |
| **OSRM Table API** | `https://router.project-osrm.org/table/v1/{profile}/...` | Матрица длительностей маршрутов одним запросом | При недоступности срабатывает автоматический fallback на гаверсинус × `1.35` |

---

## Архитектура и чеклист курса

### 1. Обоснование выбора всех 4 базовых коллекций

| Коллекция | Где используется | Почему именно эта коллекция |
|---|---|---|
| **`tuple`** | `Coord = tuple[float, float]` (`models.py`), `GridCell = tuple[int, int]` (`geo.py`), `RouteKey = tuple[TravelMode, GridCell, GridCell]` (`session.py`), `DEFAULT_RING_RADII_M: tuple[float, ...]` (`search.py`) | Неизменяемость защищает координаты и радиусы от случайной мутации, а хешируемость позволяет использовать `RouteKey` напрямую как ключ словаря кеша `route_cache` (`list` нехешируем и вызвал бы `TypeError`). |
| **`set`** | `seen_ids: set[int]` (`search.py`), `CATEGORY_PRESETS: dict[Category, set[str]]` и `match_category` (`models.py`), сбор уникальных `osm_tag` (`clients.py`) | Проверка `venue.osm_id in seen_ids` работает за `O(1)` при расширении колец поиска; пересечение множеств `tags & CATEGORY_PRESETS[category]` лаконично и быстро классифицирует OSM-теги. |
| **`dict`** | `geocode_cache: dict[str, Coord]` и `route_cache: dict[RouteKey, float]` (`session.py`), `CATEGORY_PRESETS` (`models.py`), `AVG_SPEED_MPS` (`geo.py`), `DEFAULT_HOST_DELAYS` (`session.py`) | `O(1)`-доступ к кешу адресов/маршрутов по ключу и к конфигурационным пресетам категорий, скоростей и задержек rate-limit. |
| **`list`** | `participants: list[Participant]` и `venues: list[Venue]` (`search.py`, `clients.py`), `participant_minutes: list[float]` и `rankings: list[VenueRanking]` (`analytics.py`) | Сохраняет строгий позиционный порядок: индекс участника `i` и заведения `j` напрямую соответствует элементу матрицы OSRM `durations[i][j]`, а `rankings` хранит отсортированный рейтинг мест. |

### 2. Ленивый генератор `iter_candidate_rings(...)`
Реализован в `src/fairpoint/search.py`:
- Пошагово расширяет радиус поиска кольцами (`800 → 1600 → 3000 → 5000 м`) вокруг взвешенного центроида и отдаёт через `yield` только новые уникальные заведения (`seen_ids: set[int]`).
- Потребитель `collect_candidates(...)` делает `break` сразу, как только набрано `target_count` кандидатов — внешние кольца при этом **не запрашиваются у Photon**.

### 3. Собственные исключения и fallback-логика
Иерархия в `src/fairpoint/exceptions.py` наследуется от `FairPointError`:
- `AddressNotFoundError` → перехватывается в `api.py` и возвращает клиенту понятный HTTP **`422`** (`error: "address_not_found"`).
- `NoVenuesFoundError` → возвращает HTTP **`404`** (`error: "no_venues_found"`).
- `RoutingUnavailableError` → перехватывается в `search.py` (`compute_duration_matrix`) и автоматически переключает расчёт на `geo.estimate_travel_seconds` (формула гаверсинуса с коэффициентом извилистости `DETOUR_FACTOR = 1.35`, 30 км/ч авто / 5 км/ч пешком), возвращая в ответе `routing_source: "haversine_fallback"`.

### 4. Собственный контекстный менеджер `GeoSession`
Реализован в `src/fairpoint/session.py` (`with GeoSession(...) as session:`):
- В `__enter__` загружает локальный кеш `.fairpoint_cache.json` и открывает `httpx.Client` с корректным `User-Agent`.
- В `get_json(...)` соблюдает per-host rate-limit (`nominatim.openstreetmap.org`: пауза ≥ `1.05` сек) и ведёт телеметрию (`api_calls`, `cache_hits`, `elapsed_ms`).
- Квантует координаты маршрутов до ячеек сетки `GridCell` (~111 м) для повышения попаданий в кеш.
- В `__exit__` в блоке `try...finally` **атомарно** сохраняет обновлённый кеш на диск (запись во временный `.tmp` + `os.replace`) **даже при исключении внутри блока `with`**, закрывает `httpx.Client` и возвращает `None` (исключение не подавляется).

### 5. Аналитика в `pandas`
Реализована в `src/fairpoint/analytics.py` (`build_analytics_report`):
- Строит `DataFrame` матрицы времён в минутах (`заведения × участники`) и вычисляет `max_min`, `mean_min`, `std_min`, `sum_min`.
- Нормализует веса приоритета участников (`weights / weights.mean()`) и считает итоговый `score` для режимов `fair` и `fast`.
- Выполняет групповую агрегацию `summary_df.groupby("category", as_index=False).agg(...)` (`venues_count`, `best_score`, `avg_max_min`, `avg_mean_min`, `avg_std_min`).
- Экспортирует итоговую таблицу в CSV (`summary_df[...].to_csv(index=False)`), доступный как в ответе `/api/search`, так и отдельным эндпоинтом `POST /api/search/csv` (кнопка **CSV** в интерфейсе).

---

## Структура проекта

```text
src/fairpoint/
├── __init__.py      # версия пакета
├── models.py        # Coord, GridCell, CATEGORY_PRESETS, Participant, Venue, match_category
├── geo.py           # гаверсинус, взвешенный центроид, to_grid_cell, fallback-время (×1.35)
├── exceptions.py    # FairPointError, AddressNotFoundError, NoVenuesFoundError, RoutingUnavailableError
├── session.py       # контекстный менеджер GeoSession (httpx, rate-limit, телеметрия, атомарный кеш)
├── clients.py       # клиенты Nominatim, Photon (/reverse) и OSRM Table API
├── search.py        # ленивый генератор iter_candidate_rings, collect_candidates, fallback OSRM
├── analytics.py     # DataFrame матрицы времён, режимы fair/fast, groupby("category").agg, CSV
├── service.py       # оркестрация find_meeting_points
├── api.py           # FastAPI-приложение, обработчики 422/404/502, /api/search, /api/search/csv
└── static/
    ├── index.html   # лёгкая страница на Leaflet (без npm)
    ├── style.css
    └── app.js
tests/
├── test_geo.py
├── test_clients.py
├── test_search_analytics.py
└── test_api.py
```

---

## Пример HTTP-запроса

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/search `
  -ContentType "application/json" `
  -Body '{
    "participants": [
      {"name": "Аня", "address": "Екатеринбург, проспект Ленина 51", "weight": 1.0},
      {"name": "Борис", "lat": 56.8380, "lon": 60.5975, "weight": 1.0},
      {"name": "Вика", "lat": 56.8295, "lon": 60.6000, "weight": 1.5}
    ],
    "categories": ["cafe", "restaurant"],
    "travel_mode": "driving",
    "selection_mode": "fair"
  }'
```
