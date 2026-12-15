"""Расчёт признаков окружения в PostGIS (этап features).

Уникальные остановки, пары «точка — объект» и признаки в радиусах
300/500/1000 м; отчёты analysis_features_summary.* и словарь признаков.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .analysis_common import load_cell_features
from .db import create_db_engine
from .load_db import split_sql

ROOT = Path(__file__).resolve().parent.parent
FEATURES_SQL = ROOT / "db" / "analysis_features.sql"
PROCESSED_DIR = ROOT / "data" / "processed"
REPORTS_DIR = ROOT / "data" / "reports"

SUMMARY_CSV = REPORTS_DIR / "analysis_features_summary.csv"
SUMMARY_TXT = REPORTS_DIR / "analysis_features_summary.txt"
DICTIONARY_CSV = REPORTS_DIR / "analysis_feature_dictionary.csv"
CELL_FEATURES_GPKG = PROCESSED_DIR / "analysis_cell_features.gpkg"

GROUP_TITLES = {
    "cafe": "кофейни OSM",
    "stop": "остановки наземного транспорта",
    "metro": "метро",
    "shop": "магазины",
    "office": "офисы",
    "education": "вузы и колледжи",
    "housing": "жилые здания",
    "green": "парки и площадки",
}


def apply_features_sql(engine: Engine) -> None:
    statements = split_sql(FEATURES_SQL.read_text(encoding="utf-8"))
    total = len(statements)
    with engine.begin() as conn:
        for index, statement in enumerate(statements, start=1):
            print(f"  [{index}/{total}] {statement[:60].splitlines()[0]}")
            conn.exec_driver_sql(statement)


def _scalar(conn, sql: str) -> int:
    value = conn.execute(text(sql)).scalar_one()
    return int(value) if value is not None else 0


def collect_metrics(engine: Engine) -> tuple[list[dict], list[dict]]:
    with engine.connect() as conn:
        stops_raw = _scalar(conn, "SELECT count(*) FROM osm.infra_stops")
        stops_unique = _scalar(conn, "SELECT count(*) FROM analysis.stops_unique")
        platform_raw = _scalar(
            conn,
            "SELECT count(*) FROM osm.infra_stops "
            "WHERE lower(trim(COALESCE(public_transport, ''))) = 'platform'",
        )
        platform_kept = _scalar(
            conn,
            "SELECT count(*) FROM analysis.stops_unique WHERE origin = 'platform'",
        )
        stop_pos_raw = _scalar(
            conn,
            "SELECT count(*) FROM osm.infra_stops "
            "WHERE lower(trim(COALESCE(public_transport, ''))) = 'stop_position'",
        )
        stop_pos_kept = _scalar(
            conn,
            "SELECT count(*) FROM analysis.stops_unique "
            "WHERE origin = 'stop_position'",
        )
        single_kept = _scalar(
            conn,
            "SELECT count(*) FROM analysis.stops_unique WHERE origin = 'single'",
        )
        merged_sum = _scalar(
            conn, "SELECT COALESCE(sum(merged_from), 0) FROM analysis.stops_unique"
        )
        stop_srids = [
            int(value)
            for value in conn.execute(
                text("SELECT DISTINCT ST_SRID(geom) FROM analysis.stops_unique")
            ).scalars()
        ]
        strong_orgs = _scalar(
            conn,
            "SELECT count(*) FROM analysis.organization_match "
            "WHERE match_level IN ('exact', 'high')",
        )
        anchors_total = _scalar(conn, "SELECT count(*) FROM analysis.point_anchors")
        anchors_osm = _scalar(
            conn,
            "SELECT count(*) FROM analysis.point_anchors WHERE anchor = 'osm'",
        )
        cell_pairs = _scalar(conn, "SELECT count(*) FROM analysis.cell_poi_distances")
        point_pairs = _scalar(
            conn, "SELECT count(*) FROM analysis.point_poi_distances"
        )
        cell_feature_rows = _scalar(
            conn, "SELECT count(*) FROM analysis.cell_features"
        )
        point_feature_rows = _scalar(
            conn, "SELECT count(*) FROM analysis.point_features"
        )
        count_features = _scalar(
            conn,
            "SELECT count(DISTINCT feature) FROM analysis.cell_features "
            "WHERE radius_m IN (300, 500, 1000) "
            "AND NOT starts_with(feature, 'dist_') "
            "AND NOT starts_with(feature, 'housing_area') "
            "AND strpos(feature, 'density') = 0",
        )
        distance_features = _scalar(
            conn,
            "SELECT count(DISTINCT feature) FROM analysis.cell_features "
            "WHERE starts_with(feature, 'dist_')",
        )
        density_features = _scalar(
            conn,
            "SELECT count(DISTINCT feature) FROM analysis.cell_features "
            "WHERE strpos(feature, 'density') > 0",
        )
        cells_total = _scalar(conn, "SELECT count(*) FROM analysis.grid_cells")
        missing_cell_rows = _scalar(
            conn,
            "SELECT count(*) FROM analysis.grid_cells c "
            "CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m) "
            "CROSS JOIN ("
            "  SELECT DISTINCT feature FROM analysis.cell_features "
            "  WHERE radius_m IN (300, 500, 1000) "
            "    AND NOT starts_with(feature, 'dist_') "
            "    AND strpos(feature, 'density') = 0"
            ") AS f "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM analysis.cell_features e "
            "  WHERE e.cell_id = c.cell_id "
            "    AND e.radius_m = r.radius_m "
            "    AND e.feature = f.feature"
            ")",
        )
        missing_point_rows = _scalar(
            conn,
            "SELECT count(*) FROM analysis.point_anchors a "
            "CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m) "
            "CROSS JOIN ("
            "  SELECT DISTINCT feature FROM analysis.point_features "
            "  WHERE radius_m IN (300, 500, 1000) "
            "    AND NOT starts_with(feature, 'dist_') "
            "    AND strpos(feature, 'density') = 0"
            ") AS f "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM analysis.point_features e "
            "  WHERE e.org_key = a.org_key "
            "    AND e.anchor = a.anchor "
            "    AND e.radius_m = r.radius_m "
            "    AND e.feature = f.feature"
            ")",
        )

    merged_pairs = stops_raw - stops_unique
    metrics = [
        ("stops_raw", stops_raw),
        ("stops_unique", stops_unique),
        ("stops_merged_pairs", merged_pairs),
        ("stops_platform_raw", platform_raw),
        ("stops_platform_kept", platform_kept),
        ("stops_stop_position_raw", stop_pos_raw),
        ("stops_stop_position_kept", stop_pos_kept),
        ("stops_single_kept", single_kept),
        ("stops_merged_from_sum", merged_sum),
        ("strong_organizations", strong_orgs),
        ("point_anchors_total", anchors_total),
        ("point_anchors_osm", anchors_osm),
        ("cell_poi_pairs", cell_pairs),
        ("point_poi_pairs", point_pairs),
        ("cells_total", cells_total),
        ("cell_feature_rows", cell_feature_rows),
        ("point_feature_rows", point_feature_rows),
        ("count_features", count_features),
        ("distance_features", distance_features),
        ("density_features", density_features),
    ]

    checks = [
        {
            "name": "остановки: платформы сохранены все",
            "ok": platform_kept == platform_raw,
            "detail": f"{platform_kept} из {platform_raw}",
        },
        {
            "name": "остановки: уникальные = платформы + одиночные + оставшиеся stop_position",
            "ok": stops_unique == platform_kept + single_kept + stop_pos_kept,
            "detail": (
                f"{stops_unique} = {platform_kept} + {single_kept} "
                f"+ {stop_pos_kept}"
            ),
        },
        {
            "name": "остановки: объединено пар = удалено stop_position",
            "ok": merged_pairs == stop_pos_raw - stop_pos_kept,
            "detail": f"пар {merged_pairs}, удалено {stop_pos_raw - stop_pos_kept}",
        },
        {
            "name": "остановки: SRID точек",
            "ok": stop_srids == [4326],
            "detail": str(stop_srids),
        },
        {
            "name": "привязки RQ2: по две на организацию",
            "ok": anchors_total == 2 * strong_orgs,
            "detail": f"{anchors_total} привязок на {strong_orgs} организаций",
        },
        {
            "name": "признаки ячеек: матрица заполнена",
            "ok": missing_cell_rows == 0,
            "detail": f"пропущено {missing_cell_rows}",
        },
        {
            "name": "признаки точек: матрица заполнена",
            "ok": missing_point_rows == 0,
            "detail": f"пропущено {missing_point_rows}",
        },
        {
            "name": "признаки: расстояния и плотности рассчитаны",
            "ok": distance_features > 0 and density_features > 0,
            "detail": (
                f"расстояний {distance_features}, плотностей {density_features}"
            ),
        },
    ]
    return metrics, checks


def describe_feature(feature: str, radius: int) -> tuple[str, str, str, str]:
    """Возвращает (группа, подгруппа, тип, описание) признака."""
    if feature.startswith("dist_"):
        group = feature[len("dist_"):].removesuffix("_m")
        title = GROUP_TITLES.get(group, group)
        return (
            group,
            "",
            "distance",
            f"расстояние от центра до ближайшего объекта ({title}), м; "
            "поиск в пределах 1000 м, пусто — объекта в радиусе нет",
        )
    if feature.endswith("_density_km2"):
        group = feature.removesuffix("_density_km2").split("_")[0]
        title = GROUP_TITLES.get(group, group)
        return (
            group,
            "",
            "density",
            f"плотность объектов ({title}) на км² в круге {radius} м",
        )
    if feature.startswith("housing_area_m2"):
        return (
            "housing",
            "building",
            "area",
            f"суммарная площадь застройки жилых зданий в круге {radius} м, м²",
        )
    if feature == "cafe_cell_count":
        return ("cafe", "", "cell", "число кофеен, чья геометрия пересекает ячейку")

    group, _, subgroup = feature.partition("_")
    subgroup_title = "все объекты" if subgroup == "all" else subgroup
    return (
        group,
        subgroup,
        "count",
        f"число объектов ({GROUP_TITLES.get(group, group)}: {subgroup_title}) "
        f"в круге {radius} м",
    )


def build_dictionary(engine: Engine) -> pd.DataFrame:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT DISTINCT feature, radius_m FROM analysis.cell_features "
                "ORDER BY feature, radius_m"
            )
        ).fetchall()
    records = []
    for feature, radius_m in rows:
        radius = int(radius_m)
        group, subgroup, kind, description = describe_feature(feature, radius)
        records.append({
            "feature": feature,
            "radius_m": radius,
            "kind": kind,
            "group": group,
            "subgroup": subgroup,
            "description": description,
        })
    return pd.DataFrame(records)


def export_cell_features(engine: Engine) -> None:
    wide = load_cell_features(engine)
    with engine.connect() as conn:
        grid = gpd.read_postgis(
            "SELECT cell_id, grid_row, grid_col, area_m2, is_urban, geom "
            "FROM analysis.grid_cells ORDER BY cell_id",
            conn,
            geom_col="geom",
            crs="EPSG:4326",
        )
    merged = gpd.GeoDataFrame(
        grid.merge(wide, on="cell_id", how="left"),
        geometry="geom",
        crs="EPSG:4326",
    )
    merged.to_file(CELL_FEATURES_GPKG, driver="GPKG", index=False)


def write_report(
    metrics: list[dict],
    checks: list[dict],
    dictionary: pd.DataFrame,
) -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(metrics, columns=["metric", "value"]).to_csv(
        SUMMARY_CSV, index=False, encoding="utf-8-sig"
    )
    dictionary.to_csv(DICTIONARY_CSV, index=False, encoding="utf-8-sig")

    lines = [
        "ПРИЗНАКИ ОКРУЖЕНИЯ: РАСЧЁТ В POSTGIS",
        "=" * 70,
        "",
        "МЕТОДИКА",
        "-" * 70,
        "Расстояния и счётчики: EPSG:32637 (UTM 37N), центр ячейки —",
        "ST_PointOnSurface, поиск объектов в пределах 1000 м от центра.",
        "Радиусы признаков: 300, 500, 1000 м; radius_m = 0 — расстояния",
        "до ближайшего объекта и число кофеен внутри ячейки.",
        "Плотность: счётчик в круге 500 м, делённый на площадь круга.",
        "Остановки: platform и stop_position в пределах 30 м с совпадающим",
        "названием (или пустым у одного из пары) считаются одной остановкой;",
        "исходный osm.infra_stops не изменяется, платформы сохраняются все.",
        "Точки RQ2: anchor 'osm' — точка кофейни OSM (сама кофейня исключена",
        "из счётчиков конкурентов), anchor 'org' — адрес организации.",
        "",
        "ИТОГОВАЯ СТАТИСТИКА",
        "-" * 70,
    ]
    for metric, value in metrics:
        lines.append(f"{metric:<44} {value}")
    lines.extend(["", "ПРОВЕРКИ", "-" * 70])
    for check in checks:
        mark = "OK" if check["ok"] else "FAIL"
        lines.append(f"  [{mark}] {check['name']}: {check['detail']}")

    failures = sum(1 for check in checks if not check["ok"])
    lines.extend(["", "ПРИЗНАКИ", "-" * 70])
    kind_counts = dictionary.groupby("kind")["feature"].nunique().to_dict()
    for kind, count in sorted(kind_counts.items()):
        lines.append(f"  {kind:<12} {count} признаков")
    lines.append("")
    lines.append(f"Словарь признаков: {DICTIONARY_CSV.relative_to(ROOT)}")
    lines.append("")
    lines.append("ОГРАНИЧЕНИЯ")
    lines.append("-" * 70)
    lines.append("1. Объекты OSM неполны: отсутствие объекта не означает его")
    lines.append("   отсутствия в городе.")
    lines.append("2. Кофейни категории unknown входят в cafe_all, но не в")
    lines.append("   cafe_coffee и cafe_bakery.")
    lines.append("3. Подкатегории магазинов и офисов заданы правилами по тегу")
    lines.append("   shop/office и покрывают только перечисленные значения.")
    lines.append("4. Жилые здания учтены площадью застройки (прокси населения),")
    lines.append("   а не числом жителей.")

    lines.append("")
    if failures:
        lines.append(f"ИТОГ: обнаружены расхождения ({failures}) — см. FAIL выше")
    else:
        lines.append("ИТОГ: признаки рассчитаны, проверки пройдены")

    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[-2:]))
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Расчёт признаков окружения")
    parser.add_argument("--dsn", default=None, help="строка подключения PostgreSQL")
    args = parser.parse_args(argv)

    engine = create_db_engine(args.dsn)
    try:
        print("Расчёт признаков окружения...")
        apply_features_sql(engine)
        metrics, checks = collect_metrics(engine)
        dictionary = build_dictionary(engine)
        PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
        export_cell_features(engine)
    finally:
        engine.dispose()

    code = write_report(metrics, checks, dictionary)
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_TXT.relative_to(ROOT)}")
    print(f"Отчёт: {DICTIONARY_CSV.relative_to(ROOT)}")
    print(f"Геоданные: {CELL_FEATURES_GPKG.relative_to(ROOT)}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
