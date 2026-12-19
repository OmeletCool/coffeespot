"""Презентационные диаграммы по готовым отчётам coffeespot.

Читает data/reports/*.csv, *.txt и data/processed/*.gpkg, пишет PNG
в data/reports/presentation/. Запуск: python -m source.presentation_figures.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "data" / "reports"
PROCESSED = ROOT / "data" / "processed"
OUT = REPORTS / "presentation"

BLUE = "#4c72b0"
RED = "#c44e52"
GREEN = "#55a868"
GREY = "#8c8c8c"


def _read_csv(name: str) -> pd.DataFrame:
    return pd.read_csv(REPORTS / name, encoding="utf-8-sig")


def _fmt(value: float) -> str:
    return f"{int(round(float(value))):,}".replace(",", " ")


def _save(figure: plt.Figure, name: str) -> None:
    figure.tight_layout()
    figure.savefig(OUT / name, dpi=150)
    plt.close(figure)


def plot_yandex_funnel() -> None:
    row = _read_csv("yandex_summary.csv").iloc[0]
    stages = [
        ("Все отзывы датасета", row["total_reviews"]),
        ("Москва (по address)", row["moscow_reviews"]),
        ("Отзывы с кофейными рубриками", row["moscow_coffee_reviews"]),
        ("Организации (name + address)", row["moscow_coffee_orgs"]),
    ]

    figure, axis = plt.subplots(figsize=(11, 5))
    labels = [stage[0] for stage in stages][::-1]
    values = [float(stage[1]) for stage in stages][::-1]
    axis.barh(labels, values, color=BLUE)
    axis.set_xscale("log")
    axis.set_xlim(min(values) * 0.5, max(values) * 3)
    for index, value in enumerate(values):
        axis.text(
            value * 1.15,
            index,
            _fmt(value),
            va="center",
            fontsize=10,
        )
    axis.set_xlabel("число записей (логарифмическая шкала)")
    axis.set_title("Yandex Geo Reviews 2023: отбор данных по Москве")
    _save(figure, "pres_01_yandex_funnel.png")


def plot_yandex_quality() -> None:
    ratings = _read_csv("yandex_rating_distribution.csv")
    orgs = _read_csv("yandex_coffee_moscow_orgs.csv")
    counts = orgs["review_count"].astype(int)
    bins = [
        ("1", int((counts == 1).sum())),
        ("2", int((counts == 2).sum())),
        ("3", int((counts == 3).sum())),
        ("4", int((counts == 4).sum())),
        ("5", int((counts == 5).sum())),
        ("6–7", int(counts.between(6, 7).sum())),
        ("8+", int((counts >= 8).sum())),
    ]
    single_share = (counts == 1).mean() * 100

    figure, (axis_a, axis_b) = plt.subplots(1, 2, figsize=(13, 5))
    axis_a.bar(ratings["rating"].astype(str), ratings["count"], color=BLUE)
    axis_a.set_yscale("log")
    axis_a.set_xlabel("оценка")
    axis_a.set_ylabel("число отзывов (логарифмическая шкала)")
    axis_a.set_title("Распределение оценок во всём датасете")
    for index, value in enumerate(ratings["count"]):
        axis_a.text(index, value * 1.2, _fmt(value), ha="center", fontsize=8)

    axis_b.bar([label for label, _ in bins], [value for _, value in bins], color=GREEN)
    axis_b.set_xlabel("отзывов на организацию")
    axis_b.set_ylabel("число организаций")
    axis_b.set_title(
        f"Отзывы на организацию: {single_share:.1f} % с одним отзывом", fontsize=11
    )
    for index, (_, value) in enumerate(bins):
        axis_b.text(index, value * 1.02, _fmt(value), ha="center", fontsize=8)
    _save(figure, "pres_02_yandex_quality.png")


def plot_osm_cleaning() -> None:
    row = _read_csv("clean_summary.csv").iloc[0]
    total = int(row["total_input"])
    kept = int(row["kept_total"])
    dropped = int(row["dropped_non_coffee"])
    parts = [
        ("Исключено «не-кофе»", dropped, RED),
        ("coffee", int(row["kept_coffee"]), GREEN),
        ("bakery", int(row["kept_bakery"]), BLUE),
        ("unknown", int(row["kept_unknown"]), GREY),
    ]

    figure, axis = plt.subplots(figsize=(10, 4))
    labels = [part[0] for part in parts][::-1]
    values = [part[1] for part in parts][::-1]
    colors = [part[2] for part in parts][::-1]
    axis.barh(labels, values, color=colors)
    axis.set_xlim(0, max(values) * 1.2)
    for index, value in enumerate(values):
        axis.text(value + max(values) * 0.01, index, _fmt(value), va="center", fontsize=10)
    axis.set_xlabel("число объектов OSM amenity=cafe")
    axis.set_title(
        f"Очистка кофеен OSM: {_fmt(total)} на входе, {_fmt(kept)} оставлено (исключено {_fmt(dropped)})"
    )
    _save(figure, "pres_03_osm_cleaning.png")


def plot_infrastructure() -> None:
    infra = _read_csv("infrastructure_summary.csv")
    features = _read_csv("analysis_features_summary.csv")
    metrics = dict(zip(features["metric"], features["value"]))
    titles = {
        "stops": "Остановки транспорта",
        "metro": "Метро и входы",
        "offices": "Офисы",
        "universities": "Вузы и колледжи",
        "housing": "Жилые здания",
        "shops": "Магазины",
        "parks": "Парки и площадки",
    }

    subset = infra.sort_values("objects")
    labels = [titles.get(layer, layer) for layer in subset["layer"]]
    values = [float(value) for value in subset["objects"]]

    figure, axis = plt.subplots(figsize=(10, 5))
    axis.barh(labels, values, color=BLUE)
    axis.set_xscale("log")
    axis.set_xlim(min(values) * 0.5, max(values) * 3)
    for index, value in enumerate(values):
        axis.text(value * 1.15, index, _fmt(value), va="center", fontsize=9)
    axis.set_xlabel(
        "объектов в Москве (логарифмическая шкала); "
        f"уникальных остановок после объединения дублей: {_fmt(metrics['stops_unique'])}"
    )
    axis.set_title("Инфраструктура OSM, извлечённая для анализа окружения")
    _save(figure, "pres_04_infrastructure.png")


def plot_geocoding() -> None:
    summary = _read_csv("osm_match_summary.csv")
    metrics = dict(zip(summary["metric"], summary["value"]))
    with_coords = float(metrics["organizations_with_coordinates"])
    without_coords = float(metrics["organizations_without_coordinates"])
    total = with_coords + without_coords
    full = _read_csv("geocode_full.csv")["status"].value_counts()
    retry = _read_csv("geocode_retry.csv")["status"].value_counts()
    colors = {
        "ok": GREEN,
        "ambiguous": BLUE,
        "not_found": RED,
        "skipped": GREY,
        "out_of_bounds": "#dd8452",
    }
    order = ["ok", "ambiguous", "not_found", "skipped", "out_of_bounds"]

    figure, (axis_a, axis_b) = plt.subplots(1, 2, figsize=(14, 5))
    axis_a.barh(["Организации"], [with_coords], color=GREEN, label="есть координаты")
    axis_a.barh(
        ["Организации"],
        [without_coords],
        left=[with_coords],
        color=RED,
        label="без координат",
    )
    axis_a.text(
        with_coords / 2,
        0,
        f"{_fmt(with_coords)} ({with_coords / total * 100:.1f} %)",
        ha="center",
        va="center",
        color="white",
        fontsize=10,
    )
    axis_a.text(
        with_coords + without_coords / 2,
        0,
        _fmt(without_coords),
        ha="center",
        va="center",
        color="white",
        fontsize=9,
    )
    axis_a.set_xlim(0, total)
    axis_a.set_xlabel(f"организаций Яндекса: {_fmt(total)}")
    axis_a.set_title("Покрытие координатами после двух проходов")
    axis_a.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=2, frameon=False)

    for row_index, (label, counts) in enumerate(
        [("Первый проход", full), ("Повторный проход", retry)]
    ):
        left = 0.0
        for status in order:
            value = float(counts.get(status, 0))
            if value <= 0:
                continue
            axis_b.barh([label], [value], left=[left], color=colors[status])
            # Подписи только у широких сегментов: мелкие статусы читаются по легенде.
            if value / counts.sum() >= 0.12:
                axis_b.text(
                    left + value / 2,
                    row_index,
                    _fmt(value),
                    ha="center",
                    va="center",
                    color="white",
                    fontsize=8,
                )
            left += value
    axis_b.set_title("Статусы геокодирования Nominatim")
    axis_b.set_xlabel("число организаций")
    axis_b.legend(
        [plt.Rectangle((0, 0), 1, 1, color=colors[status]) for status in order],
        order,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.18),
        ncol=5,
        frameon=False,
        fontsize=8,
    )
    _save(figure, "pres_05_geocoding.png")


def plot_matching() -> None:
    summary = _read_csv("osm_match_summary.csv")
    metrics = dict(zip(summary["metric"], summary["value"]))
    levels = [
        ("exact", metrics["matched_exact"], GREEN),
        ("high", metrics["matched_high"], GREEN),
        ("medium", metrics["matched_medium"], BLUE),
        ("low", metrics["matched_low"], GREY),
        ("unmatched", metrics["unmatched_total"], RED),
    ]
    strong = float(metrics["matched_exact"]) + float(metrics["matched_high"])
    searchable = float(metrics["organizations_with_coordinates"])

    figure, axis = plt.subplots(figsize=(10, 4.5))
    labels = [level[0] for level in levels][::-1]
    values = [float(level[1]) for level in levels][::-1]
    colors = [level[2] for level in levels][::-1]
    axis.barh(labels, values, color=colors)
    axis.set_xlim(0, max(values) * 1.2)
    for index, value in enumerate(values):
        axis.text(value + max(values) * 0.01, index, _fmt(value), va="center", fontsize=10)
    axis.set_xlabel(
        f"организаций Яндекса (сильных совпадений: {_fmt(strong)} из {_fmt(searchable)})"
    )
    axis.set_title(
        "Сопоставление организаций с кофейнями OSM: "
        f"покрыто {_fmt(metrics['cafes_with_strong_match'])} из "
        f"{_fmt(metrics['cafes_total'])} кофеен ({metrics['cafes_coverage_percent']:.2f} %)"
    )
    _save(figure, "pres_06_matching.png")


def plot_moscow_map() -> None:
    import geopandas as gpd

    cells = gpd.read_file(PROCESSED / "analysis_cell_features.gpkg")
    cafes = gpd.read_file(PROCESSED / "cafes.gpkg")
    # CRS проверяется перед отрисовкой: слой мог быть сохранён в другом CRS.
    if cells.crs is None or cells.crs.to_epsg() != 4326:
        cells = cells.to_crs(4326)
    if cafes.crs is None or cafes.crs.to_epsg() != 4326:
        cafes = cafes.to_crs(4326)
    urban = cells[cells["is_urban"] == 1]

    figure, axis = plt.subplots(figsize=(10, 10))
    cells[cells["is_urban"] == 0].plot(
        ax=axis, color="#f2f2f2", edgecolor="#dddddd", linewidth=0.05
    )
    urban.plot(
        ax=axis,
        column="cafe_all_500m",
        cmap="YlOrRd",
        linewidth=0,
        legend=True,
        legend_kwds={"shrink": 0.65, "label": "кофеен в радиусе 500 м, шт."},
    )
    cafe_points = cafes.geometry.representative_point()
    axis.scatter(
        cafe_points.x,
        cafe_points.y,
        s=1.5,
        color="#1a1a1a",
        alpha=0.45,
        linewidths=0,
    )
    min_x, min_y, max_x, max_y = cells.total_bounds
    axis.set_xlim(min_x, max_x)
    axis.set_ylim(min_y, max_y)
    axis.set_aspect("equal")
    axis.set_axis_off()
    axis.set_title(
        f"Москва: {_fmt(len(urban))} городских ячеек 500 м и {_fmt(len(cafes))} кофеен OSM"
    )
    _save(figure, "pres_07_moscow_map.png")


def plot_rq2_ci() -> None:
    data = _read_csv("analysis_rq2.csv")
    subset = data[
        (data["anchor"] == "osm")
        & (data["sample"] == "main")
        & (data["target"] == "review_count")
        & (data["radius_m"] == 500)
        & data["ci_low"].notna()
    ].sort_values("rho")
    positions = np.arange(len(subset))

    figure, axis = plt.subplots(figsize=(10, 11))
    axis.hlines(positions, subset["ci_low"], subset["ci_high"], color=GREY, linewidth=2)
    axis.scatter(subset["rho"], positions, color=BLUE, zorder=3, s=28)
    axis.axvline(0, color="black", linewidth=1)
    axis.set_yticks(positions, subset["feature"], fontsize=8)
    axis.set_xlabel("Spearman ρ и 95 % бутстрап-ДИ")
    axis.set_title(
        f"RQ2: признаки и 95 % ДИ (число отзывов, n = {int(subset['n'].iloc[0])}, "
        f"радиус 500 м); минимальный p_fdr = {subset['p_fdr'].min():.3f}"
    )
    _save(figure, "pres_08_rq2_ci.png")


def plot_gate() -> None:
    gate = _read_csv("analysis_gate.csv")
    x_values = gate["rho_500"].abs()
    y_values = -np.log10(gate["p_fdr_500"].clip(lower=1e-300))
    passed = int(gate["primary_pass"].astype(str).str.lower().eq("true").sum())
    stable = int(gate["radius_stable_pass"].astype(str).str.lower().eq("true").sum())
    threshold_y = -np.log10(0.05)
    y_top = max(y_values.max(), threshold_y) * 1.18

    figure, axis = plt.subplots(figsize=(10, 7))
    axis.fill_between(
        [0.2, x_values.max() * 1.05],
        threshold_y,
        y_top,
        color=GREEN,
        alpha=0.12,
    )
    axis.scatter(x_values, y_values, color=BLUE, s=36)
    axis.axvline(0.2, color=RED, linestyle="--", linewidth=1.2)
    axis.axhline(threshold_y, color=RED, linestyle="--", linewidth=1.2)
    axis.set_xlim(0, x_values.max() * 1.05)
    axis.set_ylim(0, y_top)
    axis.text(
        x_values.max() * 0.99,
        y_top * 0.98,
        "зона подтверждения:\n|ρ| ≥ 0.2 и p_fdr < 0.05",
        ha="right",
        va="top",
        fontsize=9,
        color="#2f6b3f",
    )
    top = gate.reindex(gate["rho_500"].abs().sort_values(ascending=False).index).head(2)
    for _, row in top.iterrows():
        axis.annotate(
            row["feature"],
            (abs(row["rho_500"]), -np.log10(max(row["p_fdr_500"], 1e-300))),
            textcoords="offset points",
            xytext=(-6, 8),
            ha="right",
            fontsize=9,
        )
    axis.set_xlabel("|Spearman ρ| на радиусе 500 м")
    axis.set_ylabel("−log10(p_fdr) на радиусе 500 м")
    axis.set_title(
        f"Гейт RQ2: прошли порог {passed} из {len(gate)} признаков, "
        f"устойчивых к радиусу: {stable}"
    )
    _save(figure, "pres_09_gate.png")


def plot_checks() -> None:
    rows: list[tuple[str, int]] = []
    fails = 0
    for path in sorted(REPORTS.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        fails += text.count("[FAIL]")
        ok_count = text.count("[OK]")
        if ok_count:
            rows.append((path.stem, ok_count))
    rows.sort(key=lambda item: item[1])
    total = sum(item[1] for item in rows)

    figure, axis = plt.subplots(figsize=(10, 5))
    axis.barh([row[0] for row in rows], [row[1] for row in rows], color=GREEN)
    scale = max(row[1] for row in rows)
    axis.set_xlim(0, scale * 1.15)
    for index, (_, value) in enumerate(rows):
        axis.text(value + scale * 0.01, index, str(value), va="center", fontsize=10)
    axis.set_xlabel("число строк «[OK]» в текстовом отчёте")
    axis.set_title(
        f"Самопроверки этапов в отчётах data/reports: {total} проверок [OK], [FAIL] = {fails}"
    )
    _save(figure, "pres_10_checks.png")


def plot_pipeline() -> None:
    from main import STAGE_ORDER

    db_tables = len(_read_csv("db_load_summary.csv"))
    grid = _read_csv("analysis_grid.csv")
    grid_metrics = dict(zip(grid["metric"], grid["value"]))
    stages = [
        ("Данные", "OSM PBF + Yandex Geo Reviews\nочистка, геокодирование,\nсопоставление, инфраструктура", BLUE),
        ("Хранение", f"PostgreSQL + PostGIS\n{db_tables} таблиц данных\nвоспроизводимая загрузка", BLUE),
        ("Анализ", f"Сетка 500 м: {_fmt(grid_metrics['cells_total'])} ячеек\nпризнаки окружения,\nRQ1, RQ2, гейт", BLUE),
        ("Модель", "Сходство с кофейнями 0–100\nвеса по RQ1, калибровка,\nобъяснение факторов", BLUE),
        ("Приложение", "Streamlit + Folium\nкарта, слои, конкуренты,\nостановка, факторы", GREEN),
    ]

    figure, axis = plt.subplots(figsize=(16, 4.5))
    axis.set_xlim(0, 1)
    axis.set_ylim(0, 1)
    axis.set_axis_off()
    width = 0.175
    for index, (title, text, color) in enumerate(stages):
        x = index * 0.2 + 0.0125
        axis.text(
            x + width / 2,
            0.66,
            title,
            ha="center",
            va="center",
            fontsize=13,
            weight="bold",
            color="white",
            bbox=dict(boxstyle="round,pad=0.5", fc=color, ec=color),
        )
        axis.text(x + width / 2, 0.3, text, ha="center", va="center", fontsize=9)
        if index < len(stages) - 1:
            axis.annotate(
                "",
                xy=(x + width + 0.022, 0.66),
                xytext=(x + width + 0.003, 0.66),
                arrowprops=dict(arrowstyle="->", lw=1.6),
            )
    axis.set_title(
        f"Пайплайн coffeespot: {len(STAGE_ORDER)} этапов main.py → артефакты data/"
    )
    _save(figure, "pres_11_pipeline.png")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    figures = (
        plot_yandex_funnel,
        plot_yandex_quality,
        plot_osm_cleaning,
        plot_infrastructure,
        plot_geocoding,
        plot_matching,
        plot_moscow_map,
        plot_rq2_ci,
        plot_gate,
        plot_checks,
        plot_pipeline,
    )
    for plot in figures:
        plot()
        print(f"[OK] {plot.__name__}")
    print(f"Диаграммы: {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
