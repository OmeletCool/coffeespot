"""Проверка принадлежности координат Москве: рамка и граница из GeoJSON."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

# С запасом: включает Новую Москву.
MOSCOW_BBOX = {
    "min_lat": 55.14,
    "max_lat": 56.03,
    "min_lon": 36.80,
    "max_lon": 37.97,
}

BOUNDARY_CANDIDATES = (
    ROOT / "data" / "raw" / "moscow_boundary.geojson",
    ROOT / "data" / "reference" / "moscow_boundary.geojson",
    ROOT / "resources" / "moscow_boundary.geojson",
)


def find_boundary_file() -> Path | None:
    for candidate in BOUNDARY_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def in_bbox(lat: float | None, lon: float | None) -> bool:
    if lat is None or lon is None:
        return False
    return (
        MOSCOW_BBOX["min_lat"] <= lat <= MOSCOW_BBOX["max_lat"]
        and MOSCOW_BBOX["min_lon"] <= lon <= MOSCOW_BBOX["max_lon"]
    )


def _iter_rings(geometry: dict):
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
    inside = False
    count = len(ring)
    if count < 3:
        return False

    j = count - 1
    for i in range(count):
        # В GeoJSON порядок [lon, lat].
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
    """Возвращает (в границах ли, пояснение)."""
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

    if any(_point_in_ring(lat, lon, ring) for ring in rings):
        return True, "внутри границы Москвы"

    return False, "внутри рамки, но вне границы Москвы"
