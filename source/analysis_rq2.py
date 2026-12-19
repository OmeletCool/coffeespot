"""RQ2 (успешность): окружение успешных и неуспешных кофеен.

Выборка — сильные пары exact/high, основной срез — с >= 3 отзывами.
Запуск: python -m source.analysis_rq2 [--dsn DSN].
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .analysis_common import (
    PRIMARY_RADIUS,
    RADII,
    base_feature,
    benjamini_hochberg,
    bootstrap_spearman_many,
    feature_kind,
    is_feature_column,
    load_point_features,
    load_strong_matches,
    spearman,
)
from .db import create_db_engine

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "reports"

SUMMARY_CSV = REPORTS_DIR / "analysis_rq2.csv"
SUMMARY_TXT = REPORTS_DIR / "analysis_rq2.txt"
SPEARMAN_PNG = REPORTS_DIR / "analysis_rq2_spearman.png"
RADIUS_PNG = REPORTS_DIR / "analysis_rq2_radius.png"

ANCHORS = ("osm", "org")
PRIMARY_ANCHOR = "osm"
MIN_REVIEWS_MAIN = 3

TARGETS = {
    "review_count": "success_review_count",
    "mean_rating": "success_mean_rating",
    "share_ge4": "success_share_ge4",
}
PRIMARY_TARGET = "review_count"

ANCHOR_TITLES = {
    "osm": "точка кофейни OSM",
    "org": "адрес организации (геокодирование)",
}
SAMPLE_TITLES = {
    "main": f"кофейни с >= {MIN_REVIEWS_MAIN} отзывами",
    "all": "все сильные пары exact/high",
}


def split_samples(strong: pd.DataFrame) -> dict[str, pd.DataFrame]:
    main = strong[
        pd.to_numeric(strong["success_review_count"], errors="coerce")
        >= MIN_REVIEWS_MAIN
    ].copy()
    return {"main": main, "all": strong.copy()}


def feature_columns(frame: pd.DataFrame) -> list[str]:
    return [
        column
        for column in frame.columns
        if is_feature_column(column)
        and feature_kind(column) in ("count", "distance", "area")
    ]


def correlation_rows(
    frame: pd.DataFrame,
    anchor: str,
    sample_name: str,
) -> list[dict]:
    rows: list[dict] = []
    columns = feature_columns(frame)
    for target_name, target_column in TARGETS.items():
        target = pd.to_numeric(frame[target_column], errors="coerce")
        for column in columns:
            feature, radius = base_feature(column)
            values = pd.to_numeric(frame[column], errors="coerce")
            mask = values.notna() & target.notna()
            size = int(mask.sum())
            if size < 3:
                continue
            rho, pvalue = spearman(values[mask], target[mask])
            if not np.isfinite(rho) or not np.isfinite(pvalue):
                continue
            rows.append({
                "anchor": anchor,
                "sample": sample_name,
                "target": target_name,
                "feature": feature,
                "radius_m": radius,
                "n": size,
                "rho": round(rho, 4),
                "p_value": float(pvalue),
                "p_fdr": float("nan"),
                "ci_low": float("nan"),
                "ci_high": float("nan"),
            })
    return rows


def attach_fdr(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    result["p_fdr"] = np.nan
    for _keys, group in result.groupby(["anchor", "sample", "target", "radius_m"]):
        result.loc[group.index, "p_fdr"] = benjamini_hochberg(
            group["p_value"].to_numpy()
        )
    return result


def attach_bootstrap(
    rows: pd.DataFrame,
    frames: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """Бутстрап-ДИ для основной привязки: радиус 500 м и расстояния."""
    result = rows.copy()
    lookup = {
        (row["anchor"], row["sample"], row["target"], row["feature"]): index
        for index, row in result.iterrows()
    }
    for sample_name, frame in frames.items():
        targets = {
            name: pd.to_numeric(frame[column], errors="coerce").to_numpy()
            for name, column in TARGETS.items()
        }
        columns = [
            column
            for column in frame.columns
            if base_feature(column)[1] == PRIMARY_RADIUS
            and feature_kind(column) in ("count", "area")
        ]
        columns += [
            column for column in frame.columns if feature_kind(column) == "distance"
        ]
        for column in columns:
            feature, _radius = base_feature(column)
            values = pd.to_numeric(frame[column], errors="coerce").to_numpy()
            mask = np.isfinite(values)
            subset_targets = {
                name: array[mask] for name, array in targets.items()
            }
            intervals = bootstrap_spearman_many(values[mask], subset_targets)
            for target_name, (low, high) in intervals.items():
                key = (PRIMARY_ANCHOR, sample_name, target_name, feature)
                index = lookup.get(key)
                if index is None:
                    continue
                result.at[index, "ci_low"] = round(low, 4)
                result.at[index, "ci_high"] = round(high, 4)
    return result


def plot_spearman(results: pd.DataFrame) -> None:
    subset = results[
        (results["anchor"] == PRIMARY_ANCHOR)
        & (results["sample"] == "main")
        & (results["target"] == PRIMARY_TARGET)
        & (results["radius_m"] == PRIMARY_RADIUS)
    ].copy()
    subset = subset.reindex(
        subset["rho"].abs().sort_values(ascending=False).index
    ).head(20)
    subset = subset.iloc[::-1]

    figure, axis = plt.subplots(figsize=(10, 8))
    colors = ["#4c72b0" if value >= 0 else "#c44e52" for value in subset["rho"]]
    axis.barh(subset["feature"], subset["rho"], color=colors)
    axis.axvline(0, color="#444444", linewidth=1)
    for threshold in (-0.2, 0.2):
        axis.axvline(threshold, color="#888888", linestyle="--", linewidth=1)
    axis.set_xlabel("Spearman rho с числом отзывов")
    axis.set_title(
        f"RQ2: связь признаков с числом отзывов (радиус {PRIMARY_RADIUS} м, "
        f"{SAMPLE_TITLES['main']})"
    )
    figure.tight_layout()
    figure.savefig(SPEARMAN_PNG, dpi=150)
    plt.close(figure)


def plot_radius(results: pd.DataFrame) -> None:
    subset = results[
        (results["anchor"] == PRIMARY_ANCHOR)
        & (results["sample"] == "main")
        & (results["target"] == PRIMARY_TARGET)
        & (results["radius_m"].isin(RADII))
    ].copy()
    top = (
        subset[subset["radius_m"] == PRIMARY_RADIUS]
        .reindex(subset[subset["radius_m"] == PRIMARY_RADIUS]["rho"].abs()
                 .sort_values(ascending=False).index)
        .head(5)["feature"]
        .tolist()
    )

    figure, axis = plt.subplots(figsize=(9, 6))
    for feature in top:
        line = subset[subset["feature"] == feature].sort_values("radius_m")
        axis.plot(line["radius_m"], line["rho"], marker="o", label=feature)
    axis.axhline(0, color="#444444", linewidth=1)
    axis.axhline(0.2, color="#888888", linestyle="--", linewidth=1)
    axis.axhline(-0.2, color="#888888", linestyle="--", linewidth=1)
    axis.set_xticks(list(RADII))
    axis.set_xlabel("Радиус, м")
    axis.set_ylabel("Spearman rho с числом отзывов")
    axis.set_title("RQ2: устойчивость связи к выбору радиуса")
    axis.legend()
    figure.tight_layout()
    figure.savefig(RADIUS_PNG, dpi=150)
    plt.close(figure)


def write_text_report(results: pd.DataFrame, sample_sizes: dict[str, int]) -> None:
    primary = results[
        (results["anchor"] == PRIMARY_ANCHOR)
        & (results["sample"] == "main")
        & (results["target"] == PRIMARY_TARGET)
    ].copy()
    primary["abs_rho"] = primary["rho"].abs()

    lines = [
        "RQ2: УСПЕШНОСТЬ КОФЕЙНИ И ОКРУЖЕНИЕ",
        "=" * 70,
        "",
        "ВЫБОРКА И МЕТРИКИ",
        "-" * 70,
        "Сильные пары exact/high; основной срез — организации с >= "
        f"{MIN_REVIEWS_MAIN} отзывами.",
        f"Основная точка привязки: {ANCHOR_TITLES[PRIMARY_ANCHOR]}.",
        f"Проверка: {ANCHOR_TITLES['org']}.",
        "Размер выборки: "
        + "; ".join(
            f"{SAMPLE_TITLES[name]}: {size}"
            for name, size in sample_sizes.items()
        ),
        "Целевые переменные: число отзывов (основная), средний рейтинг,",
        "доля оценок >= 4. Метод: Spearman rho, FDR Бенджамини–Хохберга",
        "внутри семейства (привязка, выборка, цель, радиус); бутстрап-ДИ",
        f"95 % ({PRIMARY_RADIUS} м и расстояния, привязка {PRIMARY_ANCHOR}).",
        "",
        "ИТОГИ: число отзывов, основной срез, радиус 500 м",
        "-" * 70,
        f"  {'признак':<26} {'n':>4} {'rho':>7} {'p_fdr':>9} "
        f"{'CI низ':>7} {'CI верх':>7}",
    ]
    subset = primary[primary["radius_m"] == PRIMARY_RADIUS]
    for _, row in subset.sort_values("abs_rho", ascending=False).head(15).iterrows():
        lines.append(
            f"  {row['feature']:<26} {row['n']:>4} {row['rho']:>7.3f} "
            f"{row['p_fdr']:>9.3g} {row['ci_low']:>7.3f} {row['ci_high']:>7.3f}"
        )
    lines.extend(["", "Расстояния (radius_m = 0), основной срез", "-" * 70])
    distance_subset = primary[primary["feature"].str.startswith("dist_")]
    for _, row in distance_subset.sort_values("abs_rho", ascending=False).iterrows():
        lines.append(
            f"  {row['feature']:<26} {row['n']:>4} {row['rho']:>7.3f} "
            f"{row['p_fdr']:>9.3g} {row['ci_low']:>7.3f} {row['ci_high']:>7.3f}"
        )
    all_pairs = results[
        (results["anchor"] == PRIMARY_ANCHOR)
        & (results["sample"] == "all")
        & (results["target"] == PRIMARY_TARGET)
        & (results["radius_m"] == PRIMARY_RADIUS)
    ].copy()
    pair_count = int(all_pairs["n"].max()) if not all_pairs.empty else 0
    lines.extend(["", f"Все сильные пары ({pair_count} пар), число отзывов, "
                  "радиус 500 м", "-" * 70])
    all_pairs["abs_rho"] = all_pairs["rho"].abs()
    for _, row in all_pairs.sort_values("abs_rho", ascending=False).head(10).iterrows():
        lines.append(
            f"  {row['feature']:<26} {row['n']:>4} {row['rho']:>7.3f} "
            f"{row['p_fdr']:>9.3g}"
        )
    lines.extend(["", "Устойчивость к радиусу (основной срез, |rho| >= 0.2 при 500 м)",
                  "-" * 70])
    top_features = subset[subset["rho"].abs() >= 0.2]["feature"].tolist()
    wide = primary[primary["feature"].isin(top_features)].pivot_table(
        index="feature", columns="radius_m", values="rho"
    )
    if wide.empty:
        lines.append("  признаков с |rho| >= 0.2 при радиусе 500 м нет")
    else:
        for feature, row in wide.iterrows():
            values = " ".join(
                f"{radius}м={row.get(radius, float('nan')):+.3f}"
                for radius in RADII
            )
            lines.append(f"  {feature:<26} {values}")
    lines.extend(["", "Проверка на адресе организации (anchor org), радиус 500 м",
                  "-" * 70])
    org_primary = results[
        (results["anchor"] == "org")
        & (results["sample"] == "main")
        & (results["target"] == PRIMARY_TARGET)
        & (results["radius_m"] == PRIMARY_RADIUS)
    ].copy()
    org_primary["abs_rho"] = org_primary["rho"].abs()
    for _, row in org_primary.sort_values("abs_rho", ascending=False).head(8).iterrows():
        lines.append(
            f"  {row['feature']:<26} {row['n']:>4} {row['rho']:>7.3f} "
            f"{row['p_fdr']:>9.3g}"
        )

    lines.extend([
        "",
        "ОГРАНИЧЕНИЯ",
        "-" * 70,
        "1. Выборка успешности мала (основной срез — пары с >= 3 отзывами),",
        "   поэтому оценки неустойчивы и приведены ДИ бутстрапа.",
        "2. Число отзывов — прокси пользовательского внимания, а не прибыль.",
        "3. Отзывы за 2023 год, снимок OSM — на 01.01.2024: часть кофеен",
        "   могла открыться или закрыться внутри 2023 года.",
        "4. Связь не причинная: окружение лишь сопутствует успешности.",
        "5. Координаты привязки — точка кофейни OSM или адрес дома, а не вход;",
        "   для проверки приведена вторая привязка.",
        "6. Сама кофейня исключена из счётчиков конкурентов, но соседние",
        "   заведения той же сети не различаются.",
    ])
    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RQ2: успешность и окружение")
    parser.add_argument("--dsn", default=None, help="строка подключения PostgreSQL")
    args = parser.parse_args(argv)

    engine = create_db_engine(args.dsn)
    try:
        print("RQ2: чтение сильных пар и признаков точек...")
        strong = load_strong_matches(engine)
        point_features = {
            anchor: load_point_features(engine, anchor) for anchor in ANCHORS
        }
    finally:
        engine.dispose()

    samples = split_samples(strong)
    sample_sizes = {name: len(frame) for name, frame in samples.items()}
    rows: list[dict] = []
    primary_frames: dict[str, pd.DataFrame] = {}
    for anchor in ANCHORS:
        for sample_name, sample in samples.items():
            frame = sample.merge(point_features[anchor], on="org_key", how="inner")
            print(f"  {anchor}/{sample_name}: {len(frame)} пар")
            rows.extend(correlation_rows(frame, anchor, sample_name))
            if anchor == PRIMARY_ANCHOR:
                primary_frames[sample_name] = frame

    results = attach_fdr(pd.DataFrame(rows))
    print("  бутстрап-ДИ для основной привязки...")
    results = attach_bootstrap(results, primary_frames)

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    results.to_csv(SUMMARY_CSV, index=False, encoding="utf-8-sig")

    plot_spearman(results)
    plot_radius(results)
    write_text_report(results, sample_sizes)

    print()
    print(f"Строк результатов: {len(results)}")
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_TXT.relative_to(ROOT)}")
    print(f"График: {SPEARMAN_PNG.relative_to(ROOT)}")
    print(f"График: {RADIUS_PNG.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
