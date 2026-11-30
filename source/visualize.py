from pathlib import Path

import geopandas as gpd
import folium

ROOT = Path(__file__).resolve().parent.parent

INPUT = ROOT / "data" / "processed" / "cafes.gpkg"
OUTPUT = ROOT / "data" / "reports" / "cafes_map.html"


def main():
    if not INPUT.exists():
        print(f"Файл не найден: {INPUT}")
        return

    gdf = gpd.read_file(INPUT)
    print(f"Загружено объектов: {len(gdf)}")

    if "category" in gdf.columns:
        print(gdf["category"].value_counts())

    center = [
        gdf.geometry.centroid.y.mean(),
        gdf.geometry.centroid.x.mean()
    ]

    m = folium.Map(
        location=center,
        zoom_start=11,
        tiles="Esri.WorldTopoMap"
    )

    fg_coffee = folium.FeatureGroup(name="🟢 Явные кофейни (coffee)")
    fg_bakery = folium.FeatureGroup(name="🟠 Пекарни (bakery)")
    fg_unknown = folium.FeatureGroup(name="🔵 Прочие кафе (unknown)")

    colors = {
        "coffee": "green",
        "bakery": "orange",
        "unknown": "blue"
    }

    for _, row in gdf.iterrows():
        point = row.geometry.representative_point()
        name = row.get("name")
        name = str(name) if name else "Без названия"

        cat = row.get("category", "unknown")
        color = colors.get(cat, "gray")

        popup_html = f"<b>{name}</b><br>Категория: {cat}"

        marker = folium.CircleMarker(
            location=[point.y, point.x],
            radius=3,
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=0.7,
            popup=popup_html
        )

        if cat == "coffee":
            marker.add_to(fg_coffee)
        elif cat == "bakery":
            marker.add_to(fg_bakery)
        else:
            marker.add_to(fg_unknown)

    fg_coffee.add_to(m)
    fg_bakery.add_to(m)
    fg_unknown.add_to(m)

    folium.LayerControl().add_to(m)

    m.save(OUTPUT)

    print(f"\nКарта сохранена: {OUTPUT}")
    print("Открой файл в браузере. Справа сверху можно включать/отключать слои.")


if __name__ == "__main__":
    main()
