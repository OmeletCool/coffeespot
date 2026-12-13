"""Проверка принадлежности координат административным границам Москвы.

Реализованы две независимые проверки:

1. Грубая рамка (bounding box) — быстрая отсечка заведомо чужих точек.
2. Проверка по реальной границе субъекта РФ «Москва» из локального
   GeoJSON, если файл границы присутствует в проекте.

Рамка Москвы намеренно шире городской черты: она включает Новую Москву
(ТиНАО), вытянутую на юго-запад до ~37.0° в.д.
"""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

# Границы субъекта РФ «Москва» (включая Новую Москву).
# Значения намеренно с запасом: задача — отсечь другие города,
# а не проверить точное попадание в квартал.
MOSCOW_BBOX = {
    "min_lat": 55.14,
    "max_lat": 56.03,
    "min_lon": 36.80,
    "max_lon": 37.97,
}

# Возможные расположения файла с точной границей.
BOUNDARY_CANDIDATES = (
    ROOT / "data" / "raw" / "moscow_boundary.geojson",
    ROOT / "data" / "reference" / "moscow_boundary.geojson",
    ROOT / "resources" / "moscow_boundary.geojson",
)


def find_boundary_file() -> Path | None:
    """Возвращает путь к файлу границы, если он есть в проекте."""
    for candidate in BOUNDARY_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def in_bbox(lat: float | None, lon: float | None) -> bool:
    """Проверяет попадание точки в грубую рамку Москвы."""
    if lat is None or lon is None:
        return False
    return (
        MOSCOW_BBOX["min_lat"] <= lat <= MOSCOW_BBOX["max_lat"]
        and MOSCOW_BBOX["min_lon"] <= lon <= MOSCOW_BBOX["max_lon"]
    )


def _iter_rings(geometry: dict):
    """Перебирает координатные кольца полигона или мультиполигона."""
    geo_type = geometry.get("type")
    coords = geometry.get("coordinates") or []

    if geo_type == "Polygon":
        for ring in coords:
            yield ring
    elif geo_type == "MultiPolygon":
        for polygon in coords:
            for ring in polygon:
                yield ring


def _point_in_ring(lat: float, lon: float, ring: list) -> bool:
    """Алгоритм трассировки луча (ray casting) для одного кольца."""
    inside = False
    count = len(ring)
    if count < 3:
        return False

    j = count - 1
    for i in range(count):
        # GeoJSON хранит координаты как [долгота, широта].
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]

        crosses = (yi > lat) != (yj > lat)
        if crosses:
            denominator = yj - yi
            if denominator != 0:
                x_intersect = (xj - xi) * (lat - yi) / denominator + xi
                if lon < x_intersect:
                    inside = not inside
        j = i

    return inside


def load_boundary(boundary_path: Path | str | None = None) -> dict | None:
    """Загружает геометрию границы Москвы из GeoJSON."""
    path = Path(boundary_path) if boundary_path else find_boundary_file()
    if path is None or not path.exists():
        return None

    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if payload.get("type") == "FeatureCollection":
        features = payload.get("features") or []
        if not features:
            return None
        return features[0].get("geometry")

    if payload.get("type") == "Feature":
        return payload.get("geometry")

    return payload


def in_moscow_boundary(
    lat: float | None,
    lon: float | None,
    boundary: dict | None = None,
) -> tuple[bool, str]:
    """Проверяет, находится ли точка в границах Москвы.

    Args:
        lat: Широта.
        lon: Долгота.
        boundary: Заранее загруженная геометрия границы. Если None,
            граница ищется в проекте; при отсутствии файла
            используется только рамка.

    Returns:
        Кортеж (в_границах, пояснение).
    """
    if lat is None or lon is None:
        return False, "нет координат"

    if not in_bbox(lat, lon):
        return False, "вне рамки Москвы"

    if boundary is None:
        boundary = load_boundary()

    if boundary is None:
        return True, "внутри рамки (файл границы отсутствует)"

    rings = list(_iter_rings(boundary))
    if not rings:
        return True, "внутри рамки (граница без колец)"

    # Первое кольцо каждого полигона — внешний контур,
    # последующие — дырки. Точка должна быть в контуре и не в дырке.
    if any(_point_in_ring(lat, lon, ring) for ring in rings):
        return True, "внутри границы Москвы"

    return False, "внутри рамки, но вне границы Москвы"
