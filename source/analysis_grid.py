"""Сетка ячеек 500 м по Москве в PostGIS (этап grid).

Запуск: python -m source.analysis_grid [--dsn DSN].
Отчёты — data/reports/analysis_grid.csv|txt, геоданные — analysis_grid.gpkg.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .db import create_db_engine
from .load_db import split_sql

ROOT = Path(__file__).resolve().parent.parent
GRID_SQL = ROOT / "db" / "analysis_grid.sql"
PROCESSED_DIR = ROOT / "data" / "processed"
REPORTS_DIR = ROOT / "data" / "reports"

SUMMARY_CSV = REPORTS_DIR / "analysis_grid.csv"
SUMMARY_TXT = REPORTS_DIR / "analysis_grid.txt"
GRID_GPKG = PROCESSED_DIR / "analysis_grid.gpkg"

GRID_CRS = "EPSG:4326"


def apply_grid_sql(engine: Engine) -> None:
    statements = split_sql(GRID_SQL.read_text(encoding="utf-8"))
    with engine.begin() as conn:
        for statement in statements:
            conn.exec_driver_sql(statement)


def collect_metrics(engine: Engine) -> tuple[list[dict], list[dict], gpd.GeoDataFrame]:
    with engine.connect() as conn:
        cells = gpd.read_postgis(
            "SELECT cell_id, grid_row, grid_col, area_m2, is_urban, geom "
            "FROM analysis.grid_cells ORDER BY cell_id",
            conn,
            geom_col="geom",
            crs=GRID_CRS,
        )
        boundary_area = float(
            conn.execute(
                text(
                    "SELECT ST_Area(ST_Transform(geom, 32637)) "
                    "FROM osm.moscow_boundary"
                )
            ).scalar_one()
        )
        cafes_in_cells = int(
            conn.execute(
                text(
                    "SELECT count(DISTINCT o.osm_id) "
                    "FROM osm.cafes o "
                    "JOIN analysis.grid_cells g "
                    "  ON ST_Intersects("
                    "       ST_Transform(o.geom, 32637), "
                    "       ST_Transform(g.geom, 32637)) "
                    "WHERE o.geom IS NOT NULL"
                )
            ).scalar_one()
        )
        cafe_cells = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM analysis.grid_cells g "
                    "WHERE EXISTS ("
                    "  SELECT 1 FROM osm.cafes o "
                    "  WHERE o.geom IS NOT NULL AND ST_Intersects("
                    "    ST_Transform(o.geom, 32637), "
                    "    ST_Transform(g.geom, 32637)))"
                )
            ).scalar_one()
        )
        srids = [
            int(value)
            for value in conn.execute(
                text(
                    "SELECT DISTINCT ST_SRID(geom) FROM analysis.grid_cells "
                    "WHERE geom IS NOT NULL"
                )
            ).scalars()
        ]

    total = len(cells)
    urban = int(cells["is_urban"].sum())
    covered_area = float(cells["area_m2"].sum())

    metrics = [
        ("cells_total", total),
        ("cells_urban", urban),
        (
            "cells_urban_share_percent",
            round(urban / total * 100, 2) if total else 0.0,
        ),
        ("cells_with_cafe", cafe_cells),
        ("cafes_inside_cells", cafes_in_cells),
        ("boundary_area_km2", round(boundary_area / 1e6, 1)),
        ("cells_area_km2", round(covered_area / 1e6, 1)),
        (
            "area_coverage_percent",
            round(covered_area / boundary_area * 100, 2) if boundary_area else 0.0,
        ),
        ("cell_area_m2_min", round(float(cells["area_m2"].min()), 2) if total else 0),
        (
            "cell_area_m2_median",
            round(float(cells["area_m2"].median()), 0) if total else 0,
        ),
        ("cell_area_m2_max", round(float(cells["area_m2"].max()), 0) if total else 0),
    ]

    checks = [
        {
            "name": "ячейки: SRID геометрии",
            "ok": srids == [4326],
            "detail": str(srids),
        },
        {
            "name": "ячейки: число строк",
            "ok": total > 0,
            "detail": str(total),
        },
        {
            "name": "ячейки: положительная площадь",
            "ok": bool(total and (cells["area_m2"] > 0).all()),
            "detail": f"минимум {metrics[8][1]} м2",
        },
        {
            "name": "покрытие площади Москвы",
            "ok": boundary_area > 0 and covered_area / boundary_area > 0.95,
            "detail": f"{metrics[7][1]} %",
        },
        {
            "name": "кофейни в ячейках",
            "ok": cafes_in_cells > 0 and cafe_cells > 0,
            "detail": f"{cafes_in_cells} объектов в {cafe_cells} ячейках",
        },
    ]
    return metrics, checks, cells


def write_report(metrics: list[dict], checks: list[dict]) -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(metrics, columns=["metric", "value"]).to_csv(
        SUMMARY_CSV, index=False, encoding="utf-8-sig"
    )

    lines = [
        "СЕТКА ЯЧЕЕК 500 М ПО МОСКВЕ",
        "=" * 70,
        "",
        "ПАРАМЕТРЫ",
        "-" * 70,
        "Размер ячейки: 500 м, генерация ST_SquareGrid в EPSG:32637",
        "Обрезка: граница Москвы osm.moscow_boundary (включая Новую Москву)",
        "Хранение геометрий: EPSG:4326",
        "Городская ячейка: есть хотя бы один объект OSM или кофейня",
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
    lines.append("")
    if failures:
        lines.append(f"ИТОГ: обнаружены расхождения ({failures}) — см. FAIL выше")
    else:
        lines.append("ИТОГ: сетка построена, проверки пройдены")

    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[-3:]))
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сетка ячеек 500 м по Москве")
    parser.add_argument("--dsn", default=None, help="строка подключения PostgreSQL")
    args = parser.parse_args(argv)

    engine = create_db_engine(args.dsn)
    try:
        print("Построение сетки ячеек 500 м...")
        apply_grid_sql(engine)
        metrics, checks, cells = collect_metrics(engine)
    finally:
        engine.dispose()

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    cells.to_file(GRID_GPKG, driver="GPKG", index=False)

    code = write_report(metrics, checks)
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_TXT.relative_to(ROOT)}")
    print(f"Геоданные: {GRID_GPKG.relative_to(ROOT)}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
