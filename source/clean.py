from pathlib import Path

import geopandas as gpd
import pandas as pd
import re


ROOT = Path(__file__).resolve().parent.parent

INPUT_FILE = ROOT / "data" / "processed" / "cafes_raw.gpkg"
OUTPUT_FILE = ROOT / "data" / "processed" / "cafes.gpkg"
REPORT_DIR = ROOT / "data" / "reports"

REPORT_DIR.mkdir(parents=True, exist_ok=True)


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
    r"блинн", r"рёбрышк", r"стейк", r"гриль", r"мясо", r"паб", r"пивн"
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


def _match_any(series: pd.Series, patterns: list[str]) -> pd.Series:
    regex = "|".join(patterns)
    return series.fillna("").str.contains(regex, case=False, regex=True)


def main():
    print("Загружаем сырые данные...")
    gdf = gpd.read_file(INPUT_FILE)
    print(f"Всего объектов на входе: {len(gdf)}")

    name = gdf["name"] if "name" in gdf.columns else pd.Series([""] * len(gdf))
    cuisine = gdf["cuisine"] if "cuisine" in gdf.columns else pd.Series([
                                                                        ""] * len(gdf))

    is_coffee_cuisine = cuisine.fillna("").str.contains(
        "coffee", case=False, regex=True)
    is_coffee_name = _match_any(name, COFFEE_PATTERNS)
    is_bakery_name = _match_any(name, BAKERY_PATTERNS)
    is_non_coffee = _match_any(name, NON_COFFEE_PATTERNS)

    is_coffee_signal = is_coffee_cuisine | is_coffee_name

    drop_mask = is_non_coffee & ~is_coffee_signal

    result = gdf[~drop_mask].copy()

    def _category(idx):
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
        excluded_names = name[drop_mask].dropna().head(10).tolist()
        for n in excluded_names:
            print(f"  - {n}")

    result.to_file(OUTPUT_FILE, driver="GPKG", index=False)
    print(f"\nСохранено: {OUTPUT_FILE}")

    report = pd.DataFrame([{
        "total_input": len(gdf),
        "dropped_non_coffee": int(drop_mask.sum()),
        "kept_total": len(result),
        "kept_coffee": int((result["category"] == "coffee").sum()),
        "kept_bakery": int((result["category"] == "bakery").sum()),
        "kept_unknown": int((result["category"] == "unknown").sum()),
    }])
    report.to_csv(
        REPORT_DIR / "clean_summary.csv",
        index=False,
        encoding="utf-8-sig",
    )
    print("Отчёт: data/reports/clean_summary.csv")


if __name__ == "__main__":
    main()
