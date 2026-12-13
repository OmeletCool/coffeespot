"""Выгрузка инфраструктуры Москвы из OSM PBF.

Извлекаются слои, которые понадобятся для анализа окружения кофеен:
    stops        — остановки наземного транспорта;
    metro        — станции метро и входы в метро;
    offices      — офисы;
    universities — вузы и колледжи;
    housing      — жилые здания;
    shops        — магазины;
    parks        — парки, сады, площадки.

Все объекты фильтруются по полигону Москвы (data/raw/moscow_polygon.geojson),
полученному из OSM. Исходный PBF не изменяется.

Запуск:
    python -m source.extract_infrastructure

Результат:
    data/processed/infra_<layer>.gpkg   — отдельный файл на слой
    data/reports/infrastructure_summary.csv|txt
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd
from pyrosm import OSM


ROOT = Path(__file__).resolve().parent.parent
PBF_PATH = ROOT / "data" / "raw" / "central-fed-district-latest.osm.pbf"
POLYGON_FILE = ROOT / "data" / "raw" / "moscow_polygon.geojson"
OUTPUT_DIR = ROOT / "data" / "processed"
REPORT_DIR = ROOT / "data" / "reports"

SUMMARY_CSV = REPORT_DIR / "infrastructure_summary.csv"
SUMMARY_TXT = REPORT_DIR / "infrastructure_summary.txt"

OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"

# Один проход по PBF: все ключи, нужные для POI-слоёв.
POI_FILTER = {
    "highway": ["bus_stop"],
    "public_transport": ["platform", "stop_position", "station"],
    "railway": ["station", "subway_entrance", "halt", "tram_stop"],
    "amenity": ["university", "college"],
    "shop": True,
    "office": True,
    "leisure": ["park", "garden", "playground"],
}

EXTRA_ATTRIBUTES = [
    "station",
    "subway",
    "network",
    "operator",
    "ref",
    "building",
    "landuse",
]

# Жилые здания: отдельный проход через get_buildings.
HOUSING_FILTER = {
    "building": [
        "residential",
        "apartments",
        "dormitory",
        "house",
        "detached",
        "terrace",
        "semidetached_house",
    ]
}

LAYER_COLUMNS = [
    "name",
    "amenity",
    "shop",
    "office",
    "public_transport",
    "railway",
    "station",
    "subway",
    "highway",
    "leisure",
    "building",
    "operator",
    "network",
    "ref",
    "osm_type",
    "id",
    "geometry",
]


def _text(value: object) -> str:
    """Приводит значение тега к строке без NaN."""
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def load_moscow_polygon():
    """Загружает полигон Москвы и его рамку."""
    if not POLYGON_FILE.exists():
        raise FileNotFoundError(
            f"Нет полигона Москвы: {POLYGON_FILE}. "
            "Получите его через osmnx.geocode_to_gdf('Moscow, Russia')."
        )
    frame = gpd.read_file(POLYGON_FILE)
    if frame.crs is None:
        frame = frame.set_crs("EPSG:4326")
    polygon = frame.geometry.union_all()
    return polygon, list(polygon.bounds)


def filter_moscow(frame: gpd.GeoDataFrame | None, polygon) -> gpd.GeoDataFrame:
    """Оставляет объекты, пересекающие полигон Москвы."""
    if frame is None or frame.empty:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    mask = frame.geometry.notna() & ~frame.geometry.is_empty
    frame = frame[mask]
    return frame[frame.geometry.intersects(polygon)].copy()


def keep_columns(frame: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Оставляет только нужные столбцы."""
    columns = [column for column in LAYER_COLUMNS if column in frame.columns]
    return frame[columns].copy()


def _column(frame: gpd.GeoDataFrame, name: str) -> pd.Series:
    """Возвращает строковый столбец тега или пустую серию."""
    if name not in frame.columns:
        return pd.Series([""] * len(frame), index=frame.index)
    return frame[name].map(_text)


def split_poi_layers(frame: gpd.GeoDataFrame) -> dict[str, gpd.GeoDataFrame]:
    """Делит общий POI-набор на слои инфраструктуры."""
    if frame is None or frame.empty:
        return {}

    amenity = _column(frame, "amenity")
    shop = _column(frame, "shop")
    office = _column(frame, "office")
    transport = _column(frame, "public_transport")
    railway = _column(frame, "railway")
    station = _column(frame, "station")
    highway = _column(frame, "highway")
    leisure = _column(frame, "leisure")

    masks = {
        "universities": amenity.isin(["university", "college"]),
        "offices": office != "",
        "shops": shop != "",
        "parks": leisure.isin(["park", "garden", "playground"]),
        "metro": (
            ((railway == "station") & (station == "subway"))
            | (railway == "subway_entrance")
            | ((railway == "halt") & (station == "subway"))
        ),
        "stops": (
            (highway == "bus_stop")
            | transport.isin(["platform", "stop_position"])
            | railway.isin(["tram_stop", "halt"])
        ),
    }

    layers: dict[str, gpd.GeoDataFrame] = {}
    for name, mask in masks.items():
        subset = frame[mask.fillna(False)]
        layers[name] = keep_columns(subset)
        print(f"  {name:<14} {len(layers[name])}")
    return layers


def extract_pois(polygon, bbox: list[float]) -> dict[str, gpd.GeoDataFrame]:
    """Извлекает POI-слои из PBF одним проходом."""
    print("Открываем PBF и извлекаем POI...")
    osm = OSM(
        str(PBF_PATH),
        bounding_box=bbox,
        engine="out_of_core",
        workers=1,
        keep_metadata=False,
    )

    pois = osm.get_pois(
        custom_filter=POI_FILTER,
        extra_attributes=EXTRA_ATTRIBUTES,
    )
    print(f"POI до фильтра по Москве: {0 if pois is None else len(pois)}")

    pois = filter_moscow(pois, polygon)
    print(f"POI в границах Москвы: {len(pois)}")

    print("Слои POI:")
    layers = split_poi_layers(pois)
    del pois, osm
    return layers


def extract_housing(polygon) -> gpd.GeoDataFrame:
    """Извлекает жилые здания отдельным проходом."""
    print("Извлекаем жилые здания...")
    osm = OSM(
        str(PBF_PATH),
        bounding_box=list(polygon.bounds),
        engine="out_of_core",
        workers=1,
        keep_metadata=False,
    )
    buildings = osm.get_buildings(
        custom_filter=HOUSING_FILTER,
        extra_attributes=EXTRA_ATTRIBUTES,
    )
    print(f"Жилых зданий до фильтра по Москве: {0 if buildings is None else len(buildings)}")
    buildings = filter_moscow(buildings, polygon)
    print(f"Жилых зданий в границах Москвы: {len(buildings)}")

    keep = [column for column in LAYER_COLUMNS if column in buildings.columns]
    return buildings[keep].copy()


LAYER_ORDER = [
    "stops",
    "metro",
    "offices",
    "universities",
    "housing",
    "shops",
    "parks",
]

LAYER_DEFINITIONS = {
    "stops": "highway=bus_stop; public_transport=platform/stop_position; railway=tram_stop/halt",
    "metro": "railway=station + station=subway; railway=subway_entrance",
    "offices": "office=*",
    "universities": "amenity=university/college",
    "housing": "building=residential/apartments/dormitory/house/detached/terrace/semidetached_house",
    "shops": "shop=*",
    "parks": "leisure=park/garden/playground",
}


def save_layers(layers: dict[str, gpd.GeoDataFrame]) -> list[dict]:
    """Сохраняет каждый слой в отдельный GeoPackage."""
    records: list[dict] = []

    for name in LAYER_ORDER:
        frame = layers.get(name)
        path = OUTPUT_DIR / f"infra_{name}.gpkg"

        if frame is None or frame.empty:
            print(f"  {name:<14} пусто, файл не создан")
            records.append({
                "layer": name,
                "objects": 0,
                "geometry_types": "",
                "file": "",
                "definition": LAYER_DEFINITIONS[name],
            })
            continue

        frame.to_file(path, driver="GPKG", index=False)
        geometry_types = "|".join(
            sorted(frame.geometry.geom_type.dropna().unique().tolist())
        )
        print(f"  {name:<14} {len(frame):>7}  {path.name}  ({geometry_types})")
        records.append({
            "layer": name,
            "objects": int(len(frame)),
            "geometry_types": geometry_types,
            "file": f"data/processed/{path.name}",
            "definition": LAYER_DEFINITIONS[name],
        })

    return records


def write_summary(records: list[dict]) -> None:
    """Сохраняет CSV и текстовый отчёт по слоям инфраструктуры."""
    frame = pd.DataFrame(records)
    frame.to_csv(SUMMARY_CSV, index=False, encoding="utf-8-sig")

    lines: list[str] = []
    lines.append("ИНФРАСТРУКТУРА МОСКВЫ ИЗ OSM")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"Источник: {PBF_PATH.name}")
    lines.append(f"Фильтр территории: {POLYGON_FILE.name} (полигон Москвы)")
    lines.append(f"Атрибуция: {OSM_ATTRIBUTION}")
    lines.append("")
    lines.append("СЛОИ")
    lines.append("-" * 60)
    for record in records:
        lines.append(f"{record['layer']:<14} {record['objects']:>7}  {record['geometry_types']}")
        lines.append(f"  определение: {record['definition']}")
        lines.append(f"  файл: {record['file'] or 'не создан'}")
        lines.append("")
    lines.append("ОГРАНИЧЕНИЯ")
    lines.append("-" * 60)
    lines.append("1. Объекты отбираются по тегам OSM и могут быть неполными:")
    lines.append("   отсутствие объекта в OSM не доказывает его отсутствия в городе.")
    lines.append("2. Полигон Москвы получен из OSM и включает Новую Москву.")
    lines.append("3. Слой metro выделен по station=subway; станции без этого тега")
    lines.append("   могут не попасть в слой, но остаются в railway=station.")
    lines.append("4. Слой shops включает все shop=* без разделения по типам.")
    lines.append("5. Жилые здания — только перечисленные значения building=*;")
    lines.append("   здания без типа building не учитываются.")
    lines.append("")
    lines.append("Исходный PBF не изменялся.")

    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    if not PBF_PATH.exists():
        raise FileNotFoundError(f"Не найден PBF-файл: {PBF_PATH}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    polygon, bbox = load_moscow_polygon()

    print("ВЫГРУЗКА ИНФРАСТРУКТУРЫ МОСКВЫ")
    print("=" * 60)
    print(f"PBF: {PBF_PATH.name}")
    print(f"Рамка Москвы: {bbox}")
    print(f"Атрибуция: {OSM_ATTRIBUTION}")
    print()

    layers = extract_pois(polygon, bbox)
    layers["housing"] = extract_housing(polygon)

    print()
    print("Сохранение слоёв:")
    records = save_layers(layers)
    write_summary(records)

    print()
    print("=" * 60)
    print("ИТОГ ВЫГРУЗКИ ИНФРАСТРУКТУРЫ")
    print("=" * 60)
    for record in records:
        print(f"  {record['layer']:<14} {record['objects']:>7}")
    print()
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_TXT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
