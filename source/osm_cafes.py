"""OSM-слой: выгрузка кафе Москвы из PBF, чистка, аудит и карта.

Этап работает с локальным снимком OpenStreetMap
(data/raw/central-fed-district-latest.osm.pbf): выгружает POI
amenity=cafe, оставляет объекты внутри полигона Москвы, делит их на
категории coffee / bakery / unknown и строит отчёты качества.

Файлы:
    data/processed/cafes_raw.gpkg  — выгрузка после фильтра по полигону
    data/processed/cafes.gpkg      — очищенные кафе с категориями
    data/reports/clean_summary.csv, missing_values.csv, summary.csv
    data/reports/cafes_map.html    — интерактивная карта Folium

Атрибуция: © OpenStreetMap contributors, ODbL 1.0.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import folium
import geopandas as gpd
import osmnx as ox
import pandas as pd
from pyrosm import OSM


ROOT = Path(__file__).resolve().parent.parent
PBF_PATH = ROOT / "data" / "raw" / "central-fed-district-latest.osm.pbf"
POLYGON_FILE = ROOT / "data" / "raw" / "moscow_polygon.geojson"
PROCESSED_DIR = ROOT / "data" / "processed"
REPORT_DIR = ROOT / "data" / "reports"

RAW_GPKG = PROCESSED_DIR / "cafes_raw.gpkg"
CLEAN_GPKG = PROCESSED_DIR / "cafes.gpkg"
MAP_HTML = REPORT_DIR / "cafes_map.html"

# Явные «не-кофейные» заведения: если в названии нет кофейных сигналов,
# такие организации отбрасываются.
NON_COFFEE_PATTERNS = [
    r"пицц", r"pizza",
    r"шаурм", r"шаверм", r"shaurma",
    r"суши", r"sushi", r"ролл",
    r"бургер", r"burger",
    r"ресторан", r"restaurant",
    r"тандыр", r"хинкал", r"шашлык",
    r"пельмен", r"чебуречн",
    r"донер", r"донэр", r"doner",
    r"хот[\s-]?дог", r"hot[\s-]?dog",
    r"блинн", r"рёбрышк", r"стейк", r"гриль", r"мясо", r"паб", r"пивн",
]

COFFEE_PATTERNS = [
    r"кофе", r"кофейн",
    r"coffee", r"espresso", r"latte", r"cappuccino",
    r"эспрессо", r"латте", r"капучино",
    r"бариста", r"barista",
    r"дринк", r"drink",
]

BAKERY_PATTERNS = [
    r"пекарн", r"хлеб", r"булочн", r"пончик", r"donut",
    r"кондитер", r"bakery", r"bread", r"пирож",
]
def load_moscow_polygon():
    """Возвращает полигон Москвы; при отсутствии файла — через osmnx.

    Полигон сохраняется в data/raw/moscow_polygon.geojson: по нему
    фильтруются и кафе, и инфраструктура (extract_infrastructure),
    поэтому этап самодостаточен при первом запуске.
    """
    if POLYGON_FILE.exists():
        frame = gpd.read_file(POLYGON_FILE)
        if frame.crs is None:
            frame = frame.set_crs("EPSG:4326")
        return frame.geometry.union_all()

    print("Файл полигона не найден, получаем границы через osmnx...")
    city = ox.geocode_to_gdf("Moscow, Russia")
    POLYGON_FILE.parent.mkdir(parents=True, exist_ok=True)
    city.to_file(POLYGON_FILE, driver="GeoJSON")
    return city.geometry.iloc[0]


def extract_cafes() -> None:
    """Выгружает POI amenity=cafe из PBF и фильтрует по полигону."""
    if not PBF_PATH.exists():
        raise FileNotFoundError(f"Не найден PBF-файл: {PBF_PATH}")

    polygon = load_moscow_polygon()

    print("Открываем PBF...")
    osm = OSM(
        str(PBF_PATH),
        bounding_box=list(polygon.bounds),
        engine="out_of_core",
        workers=1,
        keep_metadata=False,
    )

    print("Извлекаем кафе (amenity=cafe)...")
    cafes = osm.get_pois(custom_filter={"amenity": ["cafe"]})

    if cafes is None or cafes.empty:
        print("Кафе не найдены.")
        return

    print(f"Найдено кафе (до фильтра по полигону): {len(cafes)}")

    cafes = cafes[cafes.geometry.intersects(polygon)].copy()

    print(f"Из них в пределах Москвы: {len(cafes)}")

    if "cuisine" in cafes.columns:
        coffee_cuisine = cafes["cuisine"].fillna("").str.contains(
            "coffee", case=False, regex=True
        )
        print(
            "С cuisine=coffee*: "
            f"{coffee_cuisine.sum()} "
            f"({coffee_cuisine.mean() * 100:.1f}%)"
        )

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    cafes.to_file(RAW_GPKG, driver="GPKG", index=False)

    print(f"\nФайл сохранён: {RAW_GPKG}")
    print("\nРазмерность таблицы:")
    print(cafes.shape)
    print("\nСтолбцы:")
    print(cafes.columns.tolist())
    print("\nПервые пять объектов:")
    print(cafes.head())


def _match_any(series: pd.Series, patterns: list[str]) -> pd.Series:
    """Проверяет вхождение любого из шаблонов в строки."""
    regex = "|".join(patterns)
    return series.fillna("").str.contains(regex, case=False, regex=True)


def clean_cafes() -> None:
    """Делит выгрузку на категории и сохраняет очищенный слой."""
    print("Загружаем сырые данные...")
    gdf = gpd.read_file(RAW_GPKG)
    print(f"Всего объектов на входе: {len(gdf)}")

    name = gdf["name"] if "name" in gdf.columns else pd.Series([""] * len(gdf))
    cuisine = gdf["cuisine"] if "cuisine" in gdf.columns else pd.Series([""] * len(gdf))

    is_coffee_cuisine = cuisine.fillna("").str.contains("coffee", case=False, regex=True)
    is_coffee_name = _match_any(name, COFFEE_PATTERNS)
    is_bakery_name = _match_any(name, BAKERY_PATTERNS)
    is_non_coffee = _match_any(name, NON_COFFEE_PATTERNS)

    is_coffee_signal = is_coffee_cuisine | is_coffee_name
    drop_mask = is_non_coffee & ~is_coffee_signal

    result = gdf[~drop_mask].copy()

    def _category(idx: int) -> str:
        if is_coffee_signal.iloc[idx]:
            return "coffee"
        if is_bakery_name.iloc[idx]:
            return "bakery"
        return "unknown"

    result["category"] = [_category(i) for i in result.index]
    result["likely_coffee"] = result["category"] == "coffee"

    print("\n" + "=" * 50)
    print("ИТОГИ ОЧИСТКИ")
    print("=" * 50)
    print(f"Было:                          {len(gdf)}")
    print(f"Исключено (явный 'не-кофе'):   {int(drop_mask.sum())}")
    print(f"Оставлено:                     {len(result)}")
    print("\nПо категориям:")
    print(result["category"].value_counts().to_string())

    if drop_mask.any():
        print("\nПримеры исключённых:")
        for excluded in name[drop_mask].dropna().head(10).tolist():
            print(f"  - {excluded}")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    result.to_file(CLEAN_GPKG, driver="GPKG", index=False)
    print(f"\nСохранено: {CLEAN_GPKG}")

    report = pd.DataFrame([{
        "total_input": len(gdf),
        "dropped_non_coffee": int(drop_mask.sum()),
        "kept_total": len(result),
        "kept_coffee": int((result["category"] == "coffee").sum()),
        "kept_bakery": int((result["category"] == "bakery").sum()),
        "kept_unknown": int((result["category"] == "unknown").sum()),
    }])
    report.to_csv(REPORT_DIR / "clean_summary.csv", index=False, encoding="utf-8-sig")
    print(f"Отчёт: {REPORT_DIR / 'clean_summary.csv'}")
def audit_cafes() -> None:
    """Печатает отчёт о качестве очищенного слоя кафе."""
    print("Загружаем данные...")
    gdf = gpd.read_file(CLEAN_GPKG)

    print("\n" + "=" * 50)
    print("1. ОБЩАЯ ИНФОРМАЦИЯ")
    print("=" * 50)
    print(f"Количество объектов: {len(gdf)}")
    print(f"Количество столбцов: {len(gdf.columns)}")
    print(f"Система координат: {gdf.crs}")
    print(f"Размерность: {gdf.shape}")

    print("\n" + "=" * 50)
    print("2. ПРОПУЩЕННЫЕ ЗНАЧЕНИЯ")
    print("=" * 50)

    missing = gdf.isna().sum()
    missing_percent = (missing / len(gdf) * 100).round(2)
    missing_report = pd.DataFrame({
        "missing_count": missing,
        "missing_percent": missing_percent,
    })
    print(missing_report.to_string())

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    missing_report.to_csv(REPORT_DIR / "missing_values.csv", encoding="utf-8-sig")

    print("\n" + "=" * 50)
    print("3. ДУБЛИКАТЫ")
    print("=" * 50)

    duplicate_mask = gdf.duplicated(subset=["osm_type", "id"], keep=False)
    print(
        "Объектов, участвующих в дубликатах "
        f"(osm_type + id): {duplicate_mask.sum()}"
    )

    geometry_duplicates = gdf.geometry.duplicated(keep=False)
    print(
        "Объектов с полностью совпадающей геометрией: "
        f"{geometry_duplicates.sum()}"
    )

    print("\n" + "=" * 50)
    print("4. ГЕОМЕТРИЯ")
    print("=" * 50)
    print("Типы геометрий:")
    print(gdf.geometry.geom_type.value_counts(dropna=False))
    print(f"\nПустые геометрии: {gdf.geometry.is_empty.sum()}")
    print(f"Отсутствующие геометрии: {gdf.geometry.isna().sum()}")
    print(f"Некорректные геометрии: {(~gdf.geometry.is_valid).sum()}")

    print("\n" + "=" * 50)
    print("5. КООРДИНАТЫ")
    print("=" * 50)

    if gdf.crs is not None:
        geo = gdf.to_crs("EPSG:4326")
        print("Диапазон координат геометрий:")
        print(geo.total_bounds)
        print("\nДиапазон lon:")
        print(geo["lon"].describe())
        print("\nДиапазон lat:")
        print(geo["lat"].describe())

        suspicious = (
            (geo["lon"] < 36.0) |
            (geo["lon"] > 39.0) |
            (geo["lat"] < 54.0) |
            (geo["lat"] > 57.0)
        )
        print(
            "\nОбъектов с подозрительными координатами: "
            f"{suspicious.sum()}"
        )

    print("\n" + "=" * 50)
    print("6. ТИПЫ ЭЛЕМЕНТОВ OSM")
    print("=" * 50)
    print(gdf["osm_type"].value_counts(dropna=False))

    print("\n" + "=" * 50)
    print("7. НАЛИЧИЕ НАЗВАНИЙ")
    print("=" * 50)

    if "name" in gdf.columns:
        print(f"С названием: {gdf['name'].notna().sum()}")
        print(f"Без названия: {gdf['name'].isna().sum()}")

    print("\n" + "=" * 50)
    print("8. СОХРАНЕНИЕ ОТЧЁТА")
    print("=" * 50)

    report = {
        "total_objects": len(gdf),
        "columns": len(gdf.columns),
        "duplicate_osm_objects": int(duplicate_mask.sum()),
        "duplicate_geometries": int(geometry_duplicates.sum()),
        "empty_geometries": int(gdf.geometry.is_empty.sum()),
        "missing_geometries": int(gdf.geometry.isna().sum()),
        "invalid_geometries": int((~gdf.geometry.is_valid).sum()),
    }
    pd.DataFrame([report]).to_csv(
        REPORT_DIR / "summary.csv", index=False, encoding="utf-8-sig"
    )

    print("Отчёты сохранены в data/reports/")
    print("Проверка завершена.")


def build_map() -> None:
    """Строит интерактивную карту очищенных кафе (Folium)."""
    if not CLEAN_GPKG.exists():
        print(f"Файл не найден: {CLEAN_GPKG}")
        return

    gdf = gpd.read_file(CLEAN_GPKG)
    print(f"Загружено объектов: {len(gdf)}")

    if "category" in gdf.columns:
        print(gdf["category"].value_counts())

    center = [
        gdf.geometry.centroid.y.mean(),
        gdf.geometry.centroid.x.mean(),
    ]

    map_object = folium.Map(
        location=center,
        zoom_start=11,
        tiles="Esri.WorldTopoMap",
    )

    groups = {
        "coffee": folium.FeatureGroup(name="Явные кофейни (coffee)"),
        "bakery": folium.FeatureGroup(name="Пекарни (bakery)"),
        "unknown": folium.FeatureGroup(name="Прочие кафе (unknown)"),
    }
    colors = {"coffee": "green", "bakery": "orange", "unknown": "blue"}

    for _, row in gdf.iterrows():
        point = row.geometry.representative_point()
        name = row.get("name")
        name = str(name) if name else "Без названия"

        category = row.get("category", "unknown")
        color = colors.get(category, "gray")

        marker = folium.CircleMarker(
            location=[point.y, point.x],
            radius=3,
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=0.7,
            popup=f"<b>{name}</b><br>Категория: {category}",
        )
        groups.get(category, groups["unknown"]).add_to(map_object)

    for group in groups.values():
        group.add_to(map_object)

    folium.LayerControl().add_to(map_object)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    map_object.save(MAP_HTML)

    print(f"\nКарта сохранена: {MAP_HTML}")


STEPS = ("extract", "clean", "audit", "map")


def main(argv: list[str] | None = None) -> int:
    """CLI: выполняет шаг этапа или все шаги по порядку."""
    parser = argparse.ArgumentParser(description="OSM-слой: кафе Москвы")
    parser.add_argument(
        "--step",
        choices=(*STEPS, "all"),
        default="all",
        help="какой шаг выполнить (по умолчанию все)",
    )
    args = parser.parse_args(argv)

    if args.step in ("extract", "all"):
        extract_cafes()
    if args.step in ("clean", "all"):
        clean_cafes()
    if args.step in ("audit", "all"):
        audit_cafes()
    if args.step in ("map", "all"):
        build_map()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
