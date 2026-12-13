"""Сопоставление организаций Яндекса с кофейнями OSM.

Организации Яндекса не имеют id и координат: положение берётся из
геокодирования адреса (здание, а не POI), поэтому сопоставление
пространственное. Уровень надёжности определяется комбинацией
совпадения названия и расстояния до кофейни OSM.

Уровни (по убыванию надёжности):
    exact  — название совпадает и объект ближе 80 м;
    high   — название почти совпадает и объект ближе 120 м;
    medium — частичное совпадение названия либо близкая кофейня
             с другим названием (возможно переименование);
    low    — рядом есть кофейня, но название не подтверждено;
    unmatched — кофейни в радиусе поиска нет либо нет координат.

Автоматическому анализу по умолчанию подлежат только exact и high.

Запуск:
    python -m source.match_osm

Вход:
    data/reports/geocode_resolved.csv
    data/processed/cafes.gpkg
Выход:
    data/reports/osm_match.csv
    data/reports/osm_match_summary.csv
    data/reports/osm_match.txt
    data/processed/matched_organizations.gpkg
    data/processed/cafes_with_success.gpkg
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely import STRtree

from .overpass_history import name_similarity
from .yandex_success import (
    MATCH_EXACT,
    MATCH_HIGH,
    MATCH_LOW,
    MATCH_MEDIUM,
    MATCH_UNMATCHED,
    TRUSTED_MATCH_LEVELS,
    YandexReviewsSuccessSource,
)


ROOT = Path(__file__).resolve().parent.parent
RESOLVED_CSV = ROOT / "data" / "reports" / "geocode_resolved.csv"
CAFES_FILE = ROOT / "data" / "processed" / "cafes.gpkg"
MATCH_CSV = ROOT / "data" / "reports" / "osm_match.csv"
SUMMARY_CSV = ROOT / "data" / "reports" / "osm_match_summary.csv"
MATCH_TXT = ROOT / "data" / "reports" / "osm_match.txt"
ORG_GPKG = ROOT / "data" / "processed" / "matched_organizations.gpkg"
CAFES_SUCCESS_GPKG = ROOT / "data" / "processed" / "cafes_with_success.gpkg"

# UTM 37N: Москва, метры. CRS проверяется перед пространственными операциями.
METRIC_CRS = "EPSG:32637"

SEARCH_RADIUS_M = 200.0
EXACT_MIN_SIMILARITY = 0.95
EXACT_MAX_DISTANCE_M = 80.0
HIGH_MIN_SIMILARITY = 0.80
HIGH_MAX_DISTANCE_M = 120.0
MEDIUM_MIN_SIMILARITY = 0.40
MEDIUM_MAX_DISTANCE_M = 180.0
CATEGORY_FALLBACK_DISTANCE_M = 50.0

LEVEL_RANK = {
    MATCH_EXACT: 4,
    MATCH_HIGH: 3,
    MATCH_MEDIUM: 2,
    MATCH_LOW: 1,
    MATCH_UNMATCHED: 0,
}


def classify_match(
    similarity: float,
    distance_m: float,
    cafe_category: str,
) -> tuple[str, str]:
    """Определяет уровень надёжности одного кандидата.

    Args:
        similarity: Совпадение названия 0.0–1.0.
        distance_m: Расстояние от адреса организации до кофейни OSM.
        cafe_category: Категория кофейни в cafes.gpkg.

    Returns:
        Кортеж (уровень, пояснение).
    """
    if similarity >= EXACT_MIN_SIMILARITY and distance_m <= EXACT_MAX_DISTANCE_M:
        return MATCH_EXACT, f"название совпадает, {distance_m:.0f} м"

    if similarity >= HIGH_MIN_SIMILARITY and distance_m <= HIGH_MAX_DISTANCE_M:
        return MATCH_HIGH, f"название почти совпадает, {distance_m:.0f} м"

    if similarity >= MEDIUM_MIN_SIMILARITY and distance_m <= MEDIUM_MAX_DISTANCE_M:
        return MATCH_MEDIUM, f"частичное совпадение названия, {distance_m:.0f} м"

    if (
        similarity < MEDIUM_MIN_SIMILARITY
        and cafe_category in ("coffee", "bakery")
        and distance_m <= CATEGORY_FALLBACK_DISTANCE_M
    ):
        return (
            MATCH_MEDIUM,
            f"кофейня с другим названием в {distance_m:.0f} м",
        )

    if distance_m <= SEARCH_RADIUS_M:
        return MATCH_LOW, f"кофейня рядом, название не подтверждено, {distance_m:.0f} м"

    return MATCH_UNMATCHED, "кофейни в радиусе поиска нет"


def _text(value: object) -> str:
    """Приводит значение поля к строке без NaN."""
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def load_cafes() -> tuple[gpd.GeoDataFrame, gpd.GeoSeries]:
    """Читает cafes.gpkg и строит точки в метрической системе координат.

    Для полигональных объектов используется representative_point():
    у 209 объектов нет полей lon/lat, но геометрия есть.

    Returns:
        Кортеж (таблица кофеен, точки в EPSG:32637).
    """
    cafes = gpd.read_file(CAFES_FILE)
    if cafes.crs is None:
        raise ValueError("У cafes.gpkg не определена система координат")

    valid = cafes.geometry.notna() & ~cafes.geometry.is_empty
    cafes = cafes[valid].reset_index(drop=True)

    if cafes.crs.to_epsg() != 4326:
        cafes = cafes.to_crs("EPSG:4326")

    points = cafes.geometry.representative_point()
    points_metric = gpd.GeoSeries(points, crs=cafes.crs).to_crs(METRIC_CRS)
    return cafes, points_metric


def load_success_metrics(org_keys: set[str] | None = None) -> dict[str, object]:
    """Возвращает показатели популярности по ключу организации."""
    source = YandexReviewsSuccessSource()
    return {metrics.org_key: metrics for metrics in source.load(org_keys)}


def org_points(organizations: pd.DataFrame) -> gpd.GeoSeries:
    """Строит точки организаций, у которых есть координаты."""
    points = gpd.points_from_xy(
        organizations["lon"],
        organizations["lat"],
        crs="EPSG:4326",
    )
    return gpd.GeoSeries(points, crs="EPSG:4326").to_crs(METRIC_CRS)


def match_organizations(
    organizations: pd.DataFrame,
    cafes: gpd.GeoDataFrame,
    cafe_points: gpd.GeoSeries,
    metrics_by_key: dict[str, object],
) -> pd.DataFrame:
    """Сопоставляет организации с кофейнями OSM."""
    tree = STRtree(cafe_points.values)
    cafe_records = cafes.to_dict(orient="records")
    points_by_index = {index: point for index, point in cafe_points.items()}

    orgs = organizations.reset_index(drop=True).copy()
    orgs["lat"] = pd.to_numeric(orgs["lat"], errors="coerce")
    orgs["lon"] = pd.to_numeric(orgs["lon"], errors="coerce")

    searchable = orgs["lat"].notna() & orgs["lon"].notna()
    searchable_orgs = orgs[searchable]
    projected = org_points(searchable_orgs)
    projected.index = searchable_orgs.index

    rows: list[dict] = []

    for index, row in orgs.iterrows():
        metrics = metrics_by_key.get(_text(row.get("org_key")))

        base = {
            "org_key": _text(row.get("org_key")),
            "name": row.get("name"),
            "address": row.get("address"),
            "review_count": row.get("review_count"),
            "mean_rating": row.get("mean_rating"),
            "lat": row.get("lat"),
            "lon": row.get("lon"),
            "coord_source": _text(row.get("coord_source")),
            "final_status": _text(row.get("final_status")),
            "success_review_count": getattr(metrics, "review_count", None),
            "success_mean_rating": getattr(metrics, "mean_rating", None),
            "success_median_rating": getattr(metrics, "median_rating", None),
            "success_share_ge4": getattr(metrics, "share_ge4", None),
            "success_share_le2": getattr(metrics, "share_le2", None),
            "success_trustworthy": (
                metrics.is_trustworthy(min_reviews=3) if metrics else None
            ),
        }

        if not bool(searchable.loc[index]):
            rows.append({
                **base,
                "match_level": MATCH_UNMATCHED,
                "match_note": "координаты организации не определены",
                "osm_type": "",
                "osm_id": None,
                "osm_name": "",
                "osm_category": "",
                "distance_m": None,
                "name_similarity": None,
                "candidates_count": 0,
            })
            continue

        point = projected.loc[index]
        nearby = tree.query(
            point.buffer(SEARCH_RADIUS_M),
            predicate="intersects",
        )

        candidates: list[dict] = []
        org_name = _text(row.get("name"))

        for raw_index in nearby:
            cafe_index = int(raw_index)
            cafe = cafe_records[cafe_index]
            cafe_name = _text(cafe.get("name"))
            similarity, similarity_note = name_similarity(org_name, cafe_name)
            category = _text(cafe.get("category"))
            distance = float(point.distance(points_by_index[cafe_index]))
            level, level_note = classify_match(similarity, distance, category)

            # Точный уровень требует надёжного геокодирования: при статусе
            # ambiguous координаты указывают на улицу или сомнительный дом.
            geocode_status = _text(row.get("final_status"))
            if level == MATCH_EXACT and geocode_status != "ok":
                level = MATCH_HIGH
                level_note = (
                    f"{level_note}; геокодирование {geocode_status}, "
                    "уровень понижен до high"
                )

            candidates.append({
                "osm_type": _text(cafe.get("osm_type")),
                "osm_id": cafe.get("id"),
                "osm_name": cafe_name,
                "osm_category": category,
                "amenity": _text(cafe.get("amenity")),
                "distance_m": round(distance, 1),
                "name_similarity": round(float(similarity), 4),
                "match_level": level,
                "match_note": (
                    f"{level_note}; совпадение названия {similarity:.2f} "
                    f"({similarity_note})"
                ),
            })

        if not candidates:
            rows.append({
                **base,
                "match_level": MATCH_UNMATCHED,
                "match_note": "кофейни в радиусе поиска нет",
                "osm_type": "",
                "osm_id": None,
                "osm_name": "",
                "osm_category": "",
                "distance_m": None,
                "name_similarity": None,
                "candidates_count": 0,
            })
            continue

        best = max(
            candidates,
            key=lambda item: (
                LEVEL_RANK.get(item["match_level"], 0),
                item["name_similarity"] or 0.0,
                -(item["distance_m"] or 0.0),
            ),
        )

        rows.append({
            **base,
            "match_level": best["match_level"],
            "match_note": best["match_note"],
            "osm_type": best["osm_type"],
            "osm_id": best["osm_id"],
            "osm_name": best["osm_name"],
            "osm_category": best["osm_category"],
            "distance_m": best["distance_m"],
            "name_similarity": best["name_similarity"],
            "candidates_count": len(candidates),
        })

    return pd.DataFrame(rows)


def _cafe_key(osm_type: object, osm_id: object) -> tuple[str, int] | None:
    """Ключ объекта OSM для объединения таблиц."""
    if osm_id is None or pd.isna(osm_id):
        return None
    return str(osm_type), int(osm_id)


def summarize(match: pd.DataFrame, cafes: gpd.GeoDataFrame) -> pd.DataFrame:
    """Считает статистику сопоставления и покрытие cafes.gpkg."""
    total = len(match)
    with_coords = int(match["lat"].notna().sum())
    without_coords = total - with_coords

    level_counts = match["match_level"].value_counts().to_dict()
    unmatched_no_coords = int(
        (match["match_note"] == "координаты организации не определены").sum()
    )
    unmatched_total = int(level_counts.get(MATCH_UNMATCHED, 0))
    unmatched_no_cafe = unmatched_total - unmatched_no_coords

    strong = match[match["match_level"].isin(TRUSTED_MATCH_LEVELS)].copy()
    strong_with_id = strong[strong["osm_id"].notna()]
    strong_keys = {
        key
        for key in (
            _cafe_key(row["osm_type"], row["osm_id"])
            for _, row in strong_with_id.iterrows()
        )
        if key is not None
    }

    cafe_keys = [
        key
        for key in (
            _cafe_key(row.get("osm_type"), row.get("id"))
            for _, row in cafes.iterrows()
        )
        if key is not None
    ]
    cafe_key_set = set(cafe_keys)

    cafes_strong = strong_keys & cafe_key_set
    key_counts: dict[tuple[str, int], int] = {}
    for _, row in strong_with_id.iterrows():
        key = _cafe_key(row["osm_type"], row["osm_id"])
        if key is not None:
            key_counts[key] = key_counts.get(key, 0) + 1

    cafe_category = {
        _cafe_key(row.get("osm_type"), row.get("id")): _text(row.get("category"))
        for _, row in cafes.iterrows()
    }
    strong_by_category: dict[str, int] = {}
    for key in cafes_strong:
        category = cafe_category.get(key, "")
        strong_by_category[category] = strong_by_category.get(category, 0) + 1

    rows = [
        ("total_organizations", total),
        ("organizations_with_coordinates", with_coords),
        ("coordinates_from_first_pass", int((match["coord_source"] == "base").sum())),
        ("coordinates_from_retry", int((match["coord_source"] == "retry").sum())),
        ("organizations_without_coordinates", without_coords),
        ("matched_exact", int(level_counts.get(MATCH_EXACT, 0))),
        ("matched_high", int(level_counts.get(MATCH_HIGH, 0))),
        ("matched_medium", int(level_counts.get(MATCH_MEDIUM, 0))),
        ("matched_low", int(level_counts.get(MATCH_LOW, 0))),
        ("unmatched_total", unmatched_total),
        ("unmatched_no_coordinates", unmatched_no_coords),
        ("unmatched_no_cafe_in_radius", unmatched_no_cafe),
        (
            "unmatched_share_of_all_percent",
            round(unmatched_total / total * 100, 2) if total else 0.0,
        ),
        (
            "unmatched_share_of_searchable_percent",
            round(unmatched_no_cafe / with_coords * 100, 2) if with_coords else 0.0,
        ),
        (
            "strong_match_share_of_searchable_percent",
            round(len(strong_with_id) / with_coords * 100, 2) if with_coords else 0.0,
        ),
        ("cafes_total", len(cafes)),
        ("cafes_with_strong_match", len(cafes_strong)),
        (
            "cafes_coverage_percent",
            round(len(cafes_strong) / len(cafes) * 100, 2) if len(cafes) else 0.0,
        ),
        (
            "cafes_with_multiple_strong_orgs",
            sum(1 for count in key_counts.values() if count > 1),
        ),
    ]

    for category in ("coffee", "bakery", "unknown"):
        rows.append((
            f"cafes_strong_match_category_{category}",
            int(strong_by_category.get(category, 0)),
        ))

    rows.append((
        "strong_matched_orgs_with_3plus_reviews",
        int(
            (
                strong["success_trustworthy"].fillna(False).astype(bool)
            ).sum()
        ),
    ))

    return pd.DataFrame(rows, columns=["metric", "value"])


def build_cafes_with_success(
    cafes: gpd.GeoDataFrame,
    match: pd.DataFrame,
) -> gpd.GeoDataFrame:
    """Добавляет к кофейням метрики популярности сильных совпадений.

    Учитываются только exact и high. Если к одной кофейне привязано
    несколько организаций, средняя оценка взвешивается по числу отзывов.
    """
    result = cafes.copy()
    result["_key"] = [
        _cafe_key(row.get("osm_type"), row.get("id"))
        for _, row in result.iterrows()
    ]

    strong = match[match["match_level"].isin(TRUSTED_MATCH_LEVELS)].copy()
    strong = strong[strong["osm_id"].notna()].copy()
    strong["_key"] = [
        _cafe_key(row.get("osm_type"), row.get("osm_id"))
        for _, row in strong.iterrows()
    ]

    strong["_w"] = pd.to_numeric(
        strong["success_review_count"], errors="coerce"
    ).fillna(0).clip(lower=0)
    for column in ("success_mean_rating", "success_share_ge4", "success_share_le2"):
        strong[column] = pd.to_numeric(strong[column], errors="coerce")

    strong["_rating_x_w"] = strong["success_mean_rating"] * strong["_w"]
    strong["_ge4_x_w"] = strong["success_share_ge4"] * strong["_w"]
    strong["_le2_x_w"] = strong["success_share_le2"] * strong["_w"]

    grouped = strong.groupby("_key", dropna=True).agg(
        matched_orgs=("org_key", "nunique"),
        matched_org_names=(
            "name",
            lambda values: " | ".join(
                sorted({_text(value) for value in values if _text(value)})
            ),
        ),
        strong_review_count=("success_review_count", "sum"),
        _sum_w=("_w", "sum"),
        _rating_x_w=("_rating_x_w", "sum"),
        _ge4_x_w=("_ge4_x_w", "sum"),
        _le2_x_w=("_le2_x_w", "sum"),
        best_match_level=(
            "match_level",
            lambda values: (
                MATCH_EXACT if (values == MATCH_EXACT).any() else MATCH_HIGH
            ),
        ),
    ).reset_index()

    nonzero = grouped["_sum_w"] > 0
    grouped["strong_mean_rating"] = None
    grouped.loc[nonzero, "strong_mean_rating"] = (
        grouped.loc[nonzero, "_rating_x_w"] / grouped.loc[nonzero, "_sum_w"]
    )
    grouped["strong_share_ge4"] = None
    grouped.loc[nonzero, "strong_share_ge4"] = (
        grouped.loc[nonzero, "_ge4_x_w"] / grouped.loc[nonzero, "_sum_w"]
    )
    grouped["strong_share_le2"] = None
    grouped.loc[nonzero, "strong_share_le2"] = (
        grouped.loc[nonzero, "_le2_x_w"] / grouped.loc[nonzero, "_sum_w"]
    )

    grouped = grouped.drop(
        columns=["_sum_w", "_rating_x_w", "_ge4_x_w", "_le2_x_w"]
    )
    for column in ("strong_mean_rating", "strong_share_ge4", "strong_share_le2"):
        grouped[column] = pd.to_numeric(grouped[column], errors="coerce")

    result = result.merge(grouped, on="_key", how="left")
    result["has_strong_success"] = result["matched_orgs"].notna()
    result["matched_orgs"] = result["matched_orgs"].fillna(0).astype(int)
    result = result.drop(columns=["_key"])
    return gpd.GeoDataFrame(result, geometry="geometry", crs=cafes.crs)


def write_text_report(
    match: pd.DataFrame,
    summary: pd.DataFrame,
    cafes_success: gpd.GeoDataFrame,
) -> None:
    """Сохраняет текстовый отчёт сопоставления."""
    lines: list[str] = []
    lines.append("СОПОСТАВЛЕНИЕ ОРГАНИЗАЦИЙ ЯНДЕКСА С КОФЕЙНЯМИ OSM")
    lines.append("=" * 70)
    lines.append("")
    lines.append("ПРАВИЛА СОПОСТАВЛЕНИЯ")
    lines.append("-" * 70)
    lines.append(f"Радиус поиска: {SEARCH_RADIUS_M:.0f} м (EPSG:32637, метры)")
    lines.append(
        f"exact:  совпадение названия >= {EXACT_MIN_SIMILARITY:.2f}, "
        f"расстояние <= {EXACT_MAX_DISTANCE_M:.0f} м и геокодирование ok"
    )
    lines.append(
        f"high:   совпадение названия >= {HIGH_MIN_SIMILARITY:.2f} "
        f"и расстояние <= {HIGH_MAX_DISTANCE_M:.0f} м"
    )
    lines.append(
        f"medium: совпадение названия >= {MEDIUM_MIN_SIMILARITY:.2f} "
        f"и расстояние <= {MEDIUM_MAX_DISTANCE_M:.0f} м"
    )
    lines.append(
        "medium: кофейня (coffee/bakery) с другим названием "
        f"в {CATEGORY_FALLBACK_DISTANCE_M:.0f} м"
    )
    lines.append("low:    кофейня в радиусе 200 м, название не подтверждено")
    lines.append("unmatched: кофейни в радиусе нет либо нет координат")
    lines.append("Автоматический анализ: только exact и high.")
    lines.append("")
    lines.append("ИТОГОВАЯ СТАТИСТИКА")
    lines.append("-" * 70)
    for _, row in summary.iterrows():
        value = row["value"]
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        lines.append(f"{row['metric']:<44} {value}")
    lines.append("")
    lines.append("ПРИМЕРЫ СИЛЬНЫХ СОВПАДЕНИЙ (exact / high)")
    lines.append("-" * 70)

    strong = match[match["match_level"].isin(TRUSTED_MATCH_LEVELS)].head(15)
    for _, row in strong.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(
            f"  уровень: {row['match_level']}; OSM: {row['osm_type']}/"
            f"{row['osm_id']} «{row['osm_name']}» ({row['osm_category']})"
        )
        lines.append(
            f"  расстояние: {row['distance_m']} м; "
            f"совпадение названия: {row['name_similarity']}"
        )
        lines.append(f"  отзывы: {row['success_review_count']}")
        lines.append("")
    if strong.empty:
        lines.append("нет")
        lines.append("")

    lines.append("ОГРАНИЧЕНИЯ МЕТОДА")
    lines.append("-" * 70)
    for limitation in (
        "1. Координаты организации — это адрес дома из Nominatim, а не POI.",
        "   Поэтому расстояние измеряется до здания, а не до входа в кофейню.",
        "2. Названия сравниваются по словам: переименования, латиница,",
        "   опечатки и разные варианты записи снижают точность.",
        "3. Совпадение категории без названия даёт только medium: это может",
        "   быть соседняя кофейня, а не та же организация.",
        "4. cafes.gpkg содержит 83% категории unknown, поэтому категория",
        "   используется как вспомогательный признак, а не основной.",
        "5. Отсутствие пары не доказывает отсутствия кофейни: её могло не быть",
        "   в OSM либо она находится за пределами радиуса поиска.",
        "6. Если геокодирование адреса дало статус ambiguous, уровень exact",
        "   понижается до high: координаты дома в этом случае менее надёжны.",
    ):
        lines.append(limitation)

    lines.append("")
    lines.append(f"Кофеен с сильными совпадениями: {int((cafes_success['has_strong_success']).sum())}")
    lines.append(f"Всего кофеен: {len(cafes_success)}")

    MATCH_TXT.write_text("\n".join(lines), encoding="utf-8")


def save_outputs(match: pd.DataFrame, cafes_success: gpd.GeoDataFrame) -> None:
    """Сохраняет геоданные сопоставления."""
    located = match[match["lat"].notna() & match["lon"].notna()].copy()
    geometry = gpd.points_from_xy(located["lon"], located["lat"], crs="EPSG:4326")
    organizations = gpd.GeoDataFrame(
        located,
        geometry=geometry,
        crs="EPSG:4326",
    )
    organizations.to_file(ORG_GPKG, driver="GPKG", index=False)
    cafes_success.to_file(CAFES_SUCCESS_GPKG, driver="GPKG", index=False)


def main() -> int:
    if not RESOLVED_CSV.exists():
        raise FileNotFoundError(
            f"Нет итоговых координат: {RESOLVED_CSV}. "
            "Сначала выполните: python -m source.geocode --retry-only"
        )

    organizations = pd.read_csv(RESOLVED_CSV, encoding="utf-8-sig")
    cafes, cafe_points = load_cafes()

    print("СОПОСТАВЛЕНИЕ ОРГАНИЗАЦИЙ С OSM")
    print("=" * 60)
    print(f"Организаций: {len(organizations)}")
    print(f"Кофеен OSM: {len(cafes)}")
    print(f"Метрическая СК: {METRIC_CRS}")
    print()

    org_keys = set(organizations["org_key"].fillna("").astype(str))
    metrics_by_key = load_success_metrics(org_keys)
    print(f"Показателей популярности: {len(metrics_by_key)}")

    match = match_organizations(organizations, cafes, cafe_points, metrics_by_key)
    match["osm_id"] = pd.to_numeric(match["osm_id"], errors="coerce").astype("Int64")
    match.to_csv(MATCH_CSV, index=False, encoding="utf-8-sig")

    summary = summarize(match, cafes)
    summary.to_csv(SUMMARY_CSV, index=False, encoding="utf-8-sig")

    cafes_success = build_cafes_with_success(cafes, match)
    write_text_report(match, summary, cafes_success)
    save_outputs(match, cafes_success)

    print()
    print("=" * 60)
    print("ИТОГ СОПОСТАВЛЕНИЯ")
    print("=" * 60)
    for _, row in summary.iterrows():
        print(f"{row['metric']:<44} {row['value']}")
    print()
    print(f"Отчёт: {MATCH_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {MATCH_TXT.relative_to(ROOT)}")
    print(f"Геоданные: {ORG_GPKG.relative_to(ROOT)}")
    print(f"Геоданные: {CAFES_SUCCESS_GPKG.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
