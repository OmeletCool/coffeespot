
from pathlib import Path

import geopandas as gpd
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent

INPUT_FILE = ROOT / "data" / "processed" / "cafes.gpkg"
REPORT_DIR = ROOT / "data" / "reports"

REPORT_DIR.mkdir(parents=True, exist_ok=True)


def main():
    print("Загружаем данные...")

    gdf = gpd.read_file(INPUT_FILE)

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
        "missing_percent": missing_percent
    })

    print(missing_report.to_string())

    missing_report.to_csv(
        REPORT_DIR / "missing_values.csv",
        encoding="utf-8-sig"
    )

    print("\n" + "=" * 50)
    print("3. ДУБЛИКАТЫ")
    print("=" * 50)

    duplicate_mask = gdf.duplicated(
        subset=["osm_type", "id"],
        keep=False
    )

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
        named = gdf["name"].notna().sum()
        unnamed = gdf["name"].isna().sum()

        print(f"С названием: {named}")
        print(f"Без названия: {unnamed}")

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
        REPORT_DIR / "summary.csv",
        index=False,
        encoding="utf-8-sig"
    )

    print("Отчёты сохранены в data/reports/")
    print("Проверка завершена.")


if __name__ == "__main__":
    main()
