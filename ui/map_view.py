"""Карта Москвы для приложения: подложка, граница, лимиты движения.

Собирает folium.Map без API-ключей: классический рендер OSM сообщества
FOSSGIS (tile.openstreetmap.de), граница Москвы из локального
`data/raw/moscow_polygon.geojson` (MultiPolygon, ~10.4 тыс. вершин,
включая Новую Москву), ограничения панорамирования рамкой Москвы и
ограничения масштаба.

Пин выбранной точки лежит в отдельной FeatureGroup: её нужно передать
в st_folium через ``feature_group_to_add``, тогда компонент добавляет
маркер поверх живой карты, не пересоздавая экземпляр Leaflet (текущий
центр и зум при этом не сбрасываются).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import folium
import streamlit as st

from source import moscow_bounds


ROOT = Path(__file__).resolve().parent.parent
BOUNDARY_PATH = ROOT / "data" / "raw" / "moscow_polygon.geojson"

# Пределы масштаба карты.
MIN_ZOOM = 9
MAX_ZOOM = 18

# Запасной центр (Кремль), если файл границы отсутствует.
DEFAULT_CENTER = (55.7558, 37.6173)

# Запас вокруг рамки Москвы для max_bounds: не даёт «увезти» карту
# далеко за пределы города, но оставляет буфер для перетаскивания.
BOUNDS_MARGIN_DEG = 0.08

# Подложка: классический рендер OSM сообщества FOSSGIS
# (tile.openstreetmap.de), работает без API-ключа. Явный TileLayer
# с URL-шаблоном не зависит от реестра провайдеров folium.
TILE_URL = "https://{s}.tile.openstreetmap.de/{z}/{x}/{y}.png"
TILE_SUBDOMAINS = "abc"
TILE_ATTRIBUTION = (
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> '
    "contributors"
)

# Пин «кнопка с красной шляпкой»: красная круглая шляпка с белой
# окантовкой и треугольный хвост, острие — в выбранной точке.
PIN_HTML = """
<style>
.leaflet-div-icon.cs-pin { background: transparent; border: none; }
.cs-pin-body { position: relative; width: 30px; height: 42px;
               filter: drop-shadow(0 2px 3px rgba(0, 0, 0, 0.35)); }
.cs-pin-cap  { position: absolute; top: 0; left: 3px; box-sizing: border-box;
               width: 24px; height: 24px; background: #e53935;
               border: 3px solid #ffffff; border-radius: 50%; }
.cs-pin-cap::after { content: ""; position: absolute; left: 50%; top: 50%;
               width: 8px; height: 8px; margin: -4px 0 0 -4px;
               background: #ffffff; border-radius: 50%; }
.cs-pin-tail { position: absolute; top: 21px; left: 50%;
               transform: translateX(-50%); width: 0; height: 0;
               border-left: 8px solid transparent;
               border-right: 8px solid transparent;
               border-top: 19px solid #e53935; }
</style>
<div class="cs-pin-body">
  <div class="cs-pin-cap"></div>
  <div class="cs-pin-tail"></div>
</div>
"""


@st.cache_data(show_spinner=False)
def load_boundary() -> dict | None:
    """Загружает границу Москвы как GeoJSON FeatureCollection (кэш).

    Returns:
        Разобранный GeoJSON или None, если файл отсутствует или
        имеет неожиданную структуру (карта тогда работает без границы).
    """
    if not BOUNDARY_PATH.exists():
        return None

    with BOUNDARY_PATH.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    if payload.get("type") != "FeatureCollection" or not payload.get("features"):
        return None
    return payload


def boundary_geometry(boundary: dict | None) -> dict | None:
    """Возвращает геометрию первого объекта FeatureCollection."""
    if not boundary:
        return None

    features = boundary.get("features") or []
    if not features:
        return None
    return features[0].get("geometry")


def _iter_lonlat(geometry: dict | None) -> Iterator[tuple[float, float]]:
    """Перебирает пары (долгота, широта) полигона или мультиполигона."""
    if not geometry:
        return

    coordinates = geometry.get("coordinates") or []
    geo_type = geometry.get("type")
    if geo_type == "Polygon":
        polygons = [coordinates]
    elif geo_type == "MultiPolygon":
        polygons = coordinates
    else:
        return

    for polygon in polygons:
        for ring in polygon:
            for lon, lat in ring:
                yield lon, lat


def _bbox(geometry: dict | None) -> tuple[float, float, float, float]:
    """Рамка геометрии (south, west, north, east) с запасным вариантом."""
    points = list(_iter_lonlat(geometry))
    if not points:
        frame = moscow_bounds.MOSCOW_BBOX
        return (
            frame["min_lat"],
            frame["min_lon"],
            frame["max_lat"],
            frame["max_lon"],
        )

    lons = [point[0] for point in points]
    lats = [point[1] for point in points]
    return min(lats), min(lons), max(lats), max(lons)


def build_map(
    boundary: dict | None,
    point: tuple[float, float] | None = None,
) -> tuple[folium.Map, folium.FeatureGroup]:
    """Собирает карту Москвы и группу слоёв с пином выбранной точки.

    Args:
        boundary: FeatureCollection границы или None (карта без границы).
        point: (широта, долгота) выбранной точки или None.

    Returns:
        Карту и FeatureGroup с пином; группу необходимо передать
        в st_folium параметром ``feature_group_to_add``.
    """
    south, west, north, east = _bbox(boundary_geometry(boundary))

    map_obj = folium.Map(
        location=list(DEFAULT_CENTER),
        zoom_start=10,
        tiles=None,  # подложка добавляется явным TileLayer ниже
        min_zoom=MIN_ZOOM,
        max_zoom=MAX_ZOOM,
        min_lat=south - BOUNDS_MARGIN_DEG,
        max_lat=north + BOUNDS_MARGIN_DEG,
        min_lon=west - BOUNDS_MARGIN_DEG,
        max_lon=east + BOUNDS_MARGIN_DEG,
        max_bounds=True,
        control_scale=True,
    )
    # Атрибуционная полоска на карте скрыта: кредиты OSM вынесены
    # в боковую панель приложения.
    map_obj.options["attributionControl"] = False
    folium.raster_layers.TileLayer(
        tiles=TILE_URL,
        attr=TILE_ATTRIBUTION,
        subdomains=TILE_SUBDOMAINS,
        max_zoom=MAX_ZOOM,
        name="Подложка",
    ).add_to(map_obj)
    # Стартовый вид — вся Москва с выделенной границей.
    map_obj.fit_bounds([[south, west], [north, east]])

    if boundary:
        folium.GeoJson(
            boundary,
            name="Граница Москвы",
            style_function=lambda _feature: {
                "color": "#b71c1c",
                "weight": 2,
                "fillColor": "#e53935",
                "fillOpacity": 0.08,
            },
            tooltip="Москва",
        ).add_to(map_obj)

    feature_group = folium.FeatureGroup(name="Выбранная точка")
    if point is not None:
        lat, lon = point
        folium.Marker(
            location=[lat, lon],
            tooltip=f"Выбранная точка: {lat:.6f}, {lon:.6f}",
            icon=folium.DivIcon(
                icon_size=(30, 42),
                icon_anchor=(15, 40),
                class_name="cs-pin",
                html=PIN_HTML,
            ),
        ).add_to(feature_group)

    return map_obj, feature_group
