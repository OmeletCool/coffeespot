from pathlib import Path

import geopandas as gpd
from pyrosm import OSM
import osmnx as ox


# Пути
ROOT = Path(__file__).resolve().parent.parent

PBF_PATH = ROOT / "data" / "raw" / "central-fed-district-latest.osm.pbf"
OUTPUT_DIR = ROOT / "data" / "processed"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def main():
    if not PBF_PATH.exists():
        raise FileNotFoundError(
            f"Не найден PBF-файл: {PBF_PATH}"
        )

    print("Получаем границы Москвы...")

    city = ox.geocode_to_gdf("Moscow, Russia")
    moscow_polygon = city.geometry.iloc[0]

    minx, miny, maxx, maxy = moscow_polygon.bounds
    bbox = [minx, miny, maxx, maxy]

    print("Открываем PBF...")

    osm = OSM(
        str(PBF_PATH),
        bounding_box=bbox,
        engine="out_of_core",
        workers=1,
        keep_metadata=False
    )

    print("Извлекаем кафе (amenity=cafe)...")

    cafes = osm.get_pois(
        custom_filter={
            "amenity": ["cafe"]
        }
    )

    if cafes is None or cafes.empty:
        print("Кафе не найдены.")
        return

    print(f"Найдено кафе (до фильтра по полигону): {len(cafes)}")

    cafes = cafes[
        cafes.geometry.intersects(moscow_polygon)
    ].copy()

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

    output_path = OUTPUT_DIR / "cafes_raw.gpkg"

    cafes.to_file(
        output_path,
        driver="GPKG",
        index=False
    )

    print(f"\nФайл сохранён: {output_path}")

    print("\nРазмерность таблицы:")
    print(cafes.shape)

    print("\nСтолбцы:")
    print(cafes.columns.tolist())

    print("\nПервые пять объектов:")
    print(cafes.head())


if __name__ == "__main__":
    main()
