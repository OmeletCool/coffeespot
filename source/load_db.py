"""Загрузка подготовленных данных coffeespot в PostgreSQL + PostGIS.

Артефакты Этапа 1 читаются из data/ и загружаются по DDL db/schema.sql.
DSN — из --dsn, COFFEESPOT_DSN или .env; отчёт — data/reports/db_load_summary.*
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .yandex_success import INPUT_FILE as PARQUET_FILE
from .yandex_success import _is_moscow, _rubric_group


ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = ROOT / "db" / "schema.sql"
PROCESSED_DIR = ROOT / "data" / "processed"
REPORTS_DIR = ROOT / "data" / "reports"
GEOCODE_DB = PROCESSED_DIR / "geocoding.sqlite"
BOUNDARY_FILE = ROOT / "data" / "raw" / "moscow_polygon.geojson"
SUMMARY_CSV = REPORTS_DIR / "db_load_summary.csv"
SUMMARY_TXT = REPORTS_DIR / "db_load_summary.txt"

STORAGE_CRS = "EPSG:4326"

SCHEMA_ORDER = ("osm", "yandex", "geocoding", "analysis", "meta")

INFRA_LAYERS = (
    "infra_stops",
    "infra_metro",
    "infra_offices",
    "infra_universities",
    "infra_housing",
    "infra_shops",
    "infra_parks",
)

CAFE_RENAMES = {
    "id": "osm_id",
    "addr:city": "addr_city",
    "addr:country": "addr_country",
    "addr:housenumber": "addr_housenumber",
    "addr:postcode": "addr_postcode",
    "addr:place": "addr_place",
    "addr:street": "addr_street",
    "building:levels": "building_levels",
}

INFRA_RENAMES = {"id": "osm_id"}

DATA_TABLES = (
    "osm.moscow_boundary",
    "osm.cafes",
    *(f"osm.{layer}" for layer in INFRA_LAYERS),
    "yandex.organizations",
    "yandex.reviews",
    "geocoding.cache",
    "geocoding.resolved",
    "analysis.organization_match",
    "analysis.cafe_success",
)

GEOMETRY_TABLES = frozenset({
    "osm.moscow_boundary",
    "osm.cafes",
    *(f"osm.{layer}" for layer in INFRA_LAYERS),
    "geocoding.cache",
    "geocoding.resolved",
    "analysis.organization_match",
})

EXPECTED_INDEXES = (
    "osm.moscow_boundary_geom_gix",
    "osm.cafes_geom_gix",
    "osm.cafes_category_idx",
    *(f"osm.{layer}_geom_gix" for layer in INFRA_LAYERS),
    "osm.cafes_geom_utm_gix",
    *(f"osm.{layer}_geom_utm_gix" for layer in INFRA_LAYERS),
    "yandex.reviews_org_key_idx",
    "geocoding.cache_geom_gix",
    "geocoding.resolved_geom_gix",
    "analysis.organization_match_geom_gix",
    "analysis.organization_match_level_idx",
    "analysis.cafe_success_level_idx",
    "analysis.stops_unique_geom_utm_gix",
    "analysis.grid_cells_geom_gix",
    "analysis.cell_poi_distances_cell_idx",
    "analysis.cell_features_feature_idx",
    "analysis.point_anchors_geom_utm_gix",
    "analysis.point_poi_distances_key_idx",
)


def normalize_dsn(dsn: str) -> str:
    """Подставляет диалект psycopg для SQLAlchemy."""
    for prefix in ("postgresql://", "postgres://"):
        if dsn.startswith(prefix):
            return "postgresql+psycopg://" + dsn[len(prefix):]
    return dsn


def _read_dotenv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def resolve_dsn(cli_dsn: str | None) -> str:
    dsn = cli_dsn or os.environ.get("COFFEESPOT_DSN", "")
    if not dsn:
        dsn = _read_dotenv(ROOT / ".env").get("COFFEESPOT_DSN", "")
    if not dsn:
        raise SystemExit(
            "Не задан DSN: укажите --dsn, задайте COFFEESPOT_DSN "
            "или создайте .env по образцу .env.example"
        )
    return normalize_dsn(dsn)


def split_sql(sql_text: str) -> list[str]:
    """Делит SQL-файл на операторы, убирая -- комментарии."""
    without_comments = re.sub(r"--[^\n]*", "", sql_text)
    return [part.strip() for part in without_comments.split(";") if part.strip()]


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def record(table: str, path: Path, rows: int) -> dict:
    print(f"  {table:<30} {rows:>7} строк  <- {relative(path)}")
    return {
        "table": table,
        "source": relative(path),
        "source_rows": int(rows),
    }


def normalize_org_keys(frame: pd.DataFrame) -> pd.DataFrame:
    # У организаций с пустым названием ключ в отчётах отличается ведущим
    # пробелом (« | адрес» против «| адрес»).
    result = frame.copy()
    result["org_key"] = result["org_key"].astype(str).str.strip()
    return result


def ensure_wgs84(gdf: gpd.GeoDataFrame, name: str) -> gpd.GeoDataFrame:
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        raise ValueError(f"{name}: ожидается CRS EPSG:4326, получено {gdf.crs}")
    return gdf.rename_geometry("geom")


def with_point_geometry(frame: pd.DataFrame, name: str) -> gpd.GeoDataFrame:
    """Строит geom из lon/lat; при пропуске координат геометрия None."""
    geometry = [
        Point(lon, lat) if pd.notna(lon) and pd.notna(lat) else None
        for lon, lat in zip(frame["lon"], frame["lat"])
    ]
    gdf = gpd.GeoDataFrame(
        frame, geometry=gpd.GeoSeries(geometry, crs=STORAGE_CRS), crs=STORAGE_CRS
    )
    return ensure_wgs84(gdf, name)


def load_moscow_boundary(conn) -> dict:
    gdf = gpd.read_file(BOUNDARY_FILE)
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        raise ValueError(
            f"{BOUNDARY_FILE.name}: ожидается CRS EPSG:4326, получено {gdf.crs}"
        )
    gdf = gdf.rename_geometry("geom").reset_index(drop=True)
    frame = gpd.GeoDataFrame(
        {
            "boundary_id": range(1, len(gdf) + 1),
            "name": gdf["name"],
            "osm_type": gdf["osm_type"],
            "osm_id": pd.to_numeric(gdf["osm_id"], errors="coerce").astype("Int64"),
            "source": relative(BOUNDARY_FILE),
        },
        geometry=gdf.geometry,
        crs=STORAGE_CRS,
    ).rename_geometry("geom")
    frame.to_postgis(
        "moscow_boundary", conn, schema="osm", if_exists="append", index=False
    )
    return record("osm.moscow_boundary", BOUNDARY_FILE, len(frame))


def load_cafes(conn) -> dict:
    path = PROCESSED_DIR / "cafes.gpkg"
    gdf = ensure_wgs84(gpd.read_file(path), path.name).rename(columns=CAFE_RENAMES)
    gdf.to_postgis("cafes", conn, schema="osm", if_exists="append", index=False)
    return record("osm.cafes", path, len(gdf))


def load_infra(conn) -> list[dict]:
    records: list[dict] = []
    for layer in INFRA_LAYERS:
        path = PROCESSED_DIR / f"{layer}.gpkg"
        gdf = ensure_wgs84(gpd.read_file(path), path.name).rename(
            columns=INFRA_RENAMES
        )
        gdf.to_postgis(layer, conn, schema="osm", if_exists="append", index=False)
        records.append(record(f"osm.{layer}", path, len(gdf)))
    return records


def load_yandex_organizations(conn) -> dict:
    path = REPORTS_DIR / "yandex_coffee_moscow_orgs.csv"
    frame = normalize_org_keys(pd.read_csv(path, encoding="utf-8-sig"))
    frame.to_sql(
        "organizations", conn, schema="yandex", if_exists="append", index=False
    )
    return record("yandex.organizations", path, len(frame))


def load_yandex_reviews(conn) -> dict:
    path = PARQUET_FILE
    if not path.exists():
        raise FileNotFoundError(f"Нет файла датасета: {path}")

    frame = pd.read_parquet(
        path,
        columns=["address", "name_ru", "rating", "rubrics", "text"],
        engine="pyarrow",
    )
    moscow = frame[_is_moscow(frame["address"])].copy()
    moscow["rubric_group"] = moscow["rubrics"].map(_rubric_group)
    coffee = moscow[moscow["rubric_group"] == "coffee"].copy()

    # Ключ организации — та же нормализация, что в source/yandex_success.py.
    coffee["org_key"] = (
        coffee["name_ru"].fillna("").str.lower().str.replace("ё", "е", regex=False)
        + " | "
        + coffee["address"].fillna("").str.lower().str.replace("ё", "е", regex=False)
    )

    reviews = coffee.rename(columns={"text": "review_text"})[
        ["org_key", "name_ru", "address", "rubrics", "rating", "review_text"]
    ]
    reviews = normalize_org_keys(reviews)
    reviews.to_sql("reviews", conn, schema="yandex", if_exists="append", index=False)
    return record("yandex.reviews", path, len(reviews))


def load_geocoding_cache(conn) -> dict:
    path = GEOCODE_DB
    source = sqlite3.connect(path)
    try:
        frame = pd.read_sql_query(
            "SELECT query, geocoder, status, lat, lon, display_name, osm_type, "
            "osm_id, place_class, place_type, importance, candidates_count, "
            "quality_score, quality_note, queried_at, source_license, raw "
            "FROM geocode_cache",
            source,
        )
    finally:
        source.close()

    for column in ("osm_id", "candidates_count"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Int64")
    frame["queried_at"] = pd.to_datetime(
        frame["queried_at"], utc=True, errors="coerce"
    )
    gdf = with_point_geometry(frame, "geocoding.cache")
    gdf.to_postgis("cache", conn, schema="geocoding", if_exists="append", index=False)
    return record("geocoding.cache", path, len(gdf))


def load_geocoding_resolved(conn) -> dict:
    path = REPORTS_DIR / "geocode_resolved.csv"
    frame = normalize_org_keys(pd.read_csv(path, encoding="utf-8-sig"))
    for column in ("osm_id", "candidates_count"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Int64")
    gdf = with_point_geometry(frame, "geocoding.resolved")
    gdf.to_postgis("resolved", conn, schema="geocoding", if_exists="append", index=False)
    return record("geocoding.resolved", path, len(gdf))


def load_organization_match(conn) -> dict:
    path = REPORTS_DIR / "osm_match.csv"
    frame = normalize_org_keys(pd.read_csv(path, encoding="utf-8-sig"))
    for column in ("osm_id", "success_review_count", "candidates_count"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Int64")
    gdf = with_point_geometry(frame, "analysis.organization_match")
    gdf.to_postgis(
        "organization_match", conn, schema="analysis", if_exists="append", index=False
    )
    return record("analysis.organization_match", path, len(gdf))


def load_cafe_success(conn) -> dict:
    path = PROCESSED_DIR / "cafes_with_success.gpkg"
    columns = [
        "osm_type",
        "id",
        "matched_orgs",
        "matched_org_names",
        "strong_review_count",
        "best_match_level",
        "strong_mean_rating",
        "strong_share_ge4",
        "strong_share_le2",
        "has_strong_success",
    ]
    gdf = gpd.read_file(path)
    frame = pd.DataFrame(gdf[columns]).rename(columns={"id": "osm_id"})
    for column in ("matched_orgs", "strong_review_count"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("Int64")
    frame.to_sql(
        "cafe_success", conn, schema="analysis", if_exists="append", index=False
    )
    return record("analysis.cafe_success", path, len(frame))


def apply_schema(conn, recreate: bool) -> None:
    if recreate:
        for schema in SCHEMA_ORDER:
            conn.exec_driver_sql(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    for statement in split_sql(SCHEMA_SQL.read_text(encoding="utf-8")):
        conn.exec_driver_sql(statement)
    print(f"Схемы и таблицы готовы: {', '.join(SCHEMA_ORDER)}")


def clear_tables(conn) -> None:
    # Производные таблицы этапа анализа ссылаются на данные этапа 1 по FK
    # и без CASCADE блокируют TRUNCATE; после перезагрузки данных они
    # всё равно недействительны и пересчитываются этапами analysis.
    conn.exec_driver_sql(
        f"TRUNCATE TABLE {', '.join(DATA_TABLES)} RESTART IDENTITY CASCADE"
    )


def load_all(conn) -> list[dict]:
    records: list[dict] = []
    records.append(load_moscow_boundary(conn))
    records.append(load_cafes(conn))
    records.extend(load_infra(conn))
    records.append(load_yandex_organizations(conn))
    records.append(load_yandex_reviews(conn))
    records.append(load_geocoding_cache(conn))
    records.append(load_geocoding_resolved(conn))
    records.append(load_organization_match(conn))
    records.append(load_cafe_success(conn))
    return records


def write_load_runs(conn, records: list[dict]) -> None:
    statement = text(
        "INSERT INTO meta.load_runs (table_name, source_file, rows_loaded) "
        "VALUES (:table_name, :source_file, :rows_loaded)"
    )
    conn.execute(
        statement,
        [
            {
                "table_name": item["table"],
                "source_file": item["source"],
                "rows_loaded": item["source_rows"],
            }
            for item in records
        ],
    )


def verify(engine: Engine, records: list[dict]) -> tuple[list[dict], list[dict]]:
    summary_rows: list[dict] = []
    checks: list[dict] = []

    with engine.connect() as conn:
        for item in records:
            table = item["table"]
            db_rows = int(
                conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            )
            srids: list[int] | None = None
            if table in GEOMETRY_TABLES:
                srids = [
                    int(value)
                    for value in conn.execute(
                        text(
                            f"SELECT DISTINCT ST_SRID(geom) FROM {table} "
                            "WHERE geom IS NOT NULL"
                        )
                    ).scalars()
                ]

            problems: list[str] = []
            if db_rows != item["source_rows"]:
                problems.append(
                    f"строк в БД {db_rows} != в источнике {item['source_rows']}"
                )
            if srids is not None and srids != [4326]:
                problems.append(f"SRID {srids} != [4326]")

            summary_rows.append({
                "table": table,
                "source": item["source"],
                "source_rows": item["source_rows"],
                "db_rows": db_rows,
                "srid": (
                    ",".join(str(value) for value in srids)
                    if srids is not None
                    else ""
                ),
                "status": "fail" if problems else "ok",
                "note": "; ".join(problems),
            })
            checks.append({
                "name": f"{table}: число строк",
                "ok": db_rows == item["source_rows"],
                "detail": f"БД {db_rows} = источник {item['source_rows']}",
            })
            if srids is not None:
                checks.append({
                    "name": f"{table}: SRID геометрии",
                    "ok": srids == [4326],
                    "detail": str(srids),
                })

        for index_name in EXPECTED_INDEXES:
            exists = conn.execute(
                text("SELECT to_regclass(:name)"), {"name": index_name}
            ).scalar()
            checks.append({
                "name": f"индекс {index_name}",
                "ok": exists is not None,
                "detail": "есть" if exists is not None else "не найден",
            })

    return summary_rows, checks


def write_report(
    summary_rows: list[dict],
    checks: list[dict],
    meta: dict,
) -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(summary_rows).to_csv(SUMMARY_CSV, index=False, encoding="utf-8-sig")

    lines = [
        "ЗАГРУЗКА ДАННЫХ COFFEESPOT В POSTGRESQL + POSTGIS",
        "=" * 70,
        f"PostgreSQL: {meta['pg_version']}",
        f"PostGIS: {meta['postgis_version']}",
        f"Режим: {meta['mode']}",
        "",
        "ТАБЛИЦЫ",
        "-" * 70,
        f"{'таблица':<30} {'источник':>8} {'БД':>8} {'srid':>6}  статус",
    ]
    for row in summary_rows:
        lines.append(
            f"{row['table']:<30} {row['source_rows']:>8} {row['db_rows']:>8} "
            f"{row['srid'] or '-':>6}  {row['status']}"
        )
        if row["note"]:
            lines.append(f"    {row['note']}")

    lines.extend(["", "ПРОВЕРКИ", "-" * 70])
    for check in checks:
        mark = "OK" if check["ok"] else "FAIL"
        lines.append(f"  [{mark}] {check['name']}: {check['detail']}")

    failures = sum(1 for check in checks if not check["ok"])
    lines.append("")
    if failures:
        lines.append(f"ИТОГ: обнаружены расхождения ({failures}) — см. FAIL выше")
    else:
        lines.append("ИТОГ: данные загружены, проверки пройдены")

    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")

    print()
    print("ИТОГ ЗАГРУЗКИ")
    print("=" * 60)
    for row in summary_rows:
        print(
            f"  {row['table']:<30} {row['db_rows']:>7} строк  "
            f"{row['srid'] or '-':>6}  {row['status']}"
        )
    print()
    print(f"Отчёт: {relative(SUMMARY_CSV)}")
    print(f"Отчёт: {relative(SUMMARY_TXT)}")
    print(lines[-1])
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Загрузка подготовленных данных coffeespot в PostgreSQL + PostGIS"
    )
    parser.add_argument(
        "--dsn",
        default=None,
        help="строка подключения PostgreSQL (по умолчанию COFFEESPOT_DSN)",
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="удалить схемы проекта и создать их заново",
    )
    args = parser.parse_args(argv)

    engine = create_engine(resolve_dsn(args.dsn))
    try:
        with engine.begin() as conn:
            pg_version = str(
                conn.exec_driver_sql("SELECT version()").scalar() or ""
            ).split(",")[0]
            postgis_version = str(
                conn.exec_driver_sql("SELECT postgis_version()").scalar() or ""
            ).strip()
            print(f"PostgreSQL: {pg_version}")
            print(f"PostGIS: {postgis_version}")

            apply_schema(conn, args.recreate)
            if not args.recreate:
                clear_tables(conn)

            print("Загрузка таблиц:")
            records = load_all(conn)
            write_load_runs(conn, records)
        print("Транзакция зафиксирована.")
    except Exception as exc:
        print(f"ОШИБКА загрузки: {exc}")
        engine.dispose()
        return 1

    summary_rows, checks = verify(engine, records)
    meta = {
        "pg_version": pg_version,
        "postgis_version": postgis_version,
        "mode": "пересоздание схем" if args.recreate else "замена данных таблиц",
    }
    code = write_report(summary_rows, checks, meta)
    engine.dispose()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
