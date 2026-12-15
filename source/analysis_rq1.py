"""RQ1 (наличие): окружение ячеек с кофейней и без неё.

Основная выборка — городские ячейки, проверки — все ячейки и жилые.
Запуск: python -m source.analysis_rq1 [--dsn DSN].
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

from .analysis_common import (
    PRIMARY_RADIUS,
    RADII,
    base_feature,
    benjamini_hochberg,
    count_columns,
    feature_kind,
    is_feature_column,
    load_cell_features,
    load_grid_cells,
    mann_whitney,
    spearman,
)
from .db import create_db_engine

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "reports"

SUMMARY_CSV = REPORTS_DIR / "analysis_rq1.csv"
SUMMARY_TXT = REPORTS_DIR / "analysis_rq1.txt"
EFFECTS_PNG = REPORTS_DIR / "analysis_rq1_effects.png"
CHI2_PNG = REPORTS_DIR / "analysis_rq1_chi2.png"

PRESENCE_COLUMN = "cafe_cell_count"
PRESENCE_GROUPS = (
    "stop_all",
    "metro_all",
    "metro_entrance",
    "shop_all",
    "shop_grocery",
    "office_all",
    "education_all",
    "housing_building",
    "green_all",
    "green_playground",
)


def build_samples(features: pd.DataFrame, grid: pd.DataFrame) -> dict[str, pd.DataFrame]:
    merged = grid.merge(features, on="cell_id", how="inner")
    merged["has_cafe"] = merged[PRESENCE_COLUMN].fillna(0) > 0
    samples = {
        "urban": merged[merged["is_urban"]].copy(),
        "all": merged.copy(),
        "housing": merged[
            merged["is_urban"]
            & (merged.get("housing_building_500m", 0).fillna(0) > 0)
        ].copy(),
    }
    return samples


def mann_whitney_rows(sample: pd.DataFrame, sample_name: str) -> list[dict]:
    feature_columns = [
        column
        for column in sample.columns
        if is_feature_column(column)
        and feature_kind(column) in ("count", "density", "distance", "area")
        and column != PRESENCE_COLUMN
    ]
    rows: list[dict] = []
    for column in feature_columns:
        feature, radius = base_feature(column)
        values = pd.to_numeric(sample[column], errors="coerce")
        with_values = values[sample["has_cafe"]].dropna()
        without_values = values[~sample["has_cafe"]].dropna()
        if with_values.size < 2 or without_values.size < 2:
            continue
        statistic, pvalue, effect = mann_whitney(with_values, without_values)
        rows.append({
            "sample": sample_name,
            "test": "mann_whitney",
            "feature": feature,
            "radius_m": radius,
            "n_with": int(with_values.size),
            "n_without": int(without_values.size),
            "mean_with": round(float(with_values.mean()), 4),
            "mean_without": round(float(without_values.mean()), 4),
            "median_with": round(float(with_values.median()), 4),
            "median_without": round(float(without_values.median()), 4),
            "statistic": round(statistic, 4),
            "p_value": pvalue,
            "effect_type": "rank_biserial",
            "effect_size": round(effect, 4),
        })
    return rows


def chi2_rows(sample: pd.DataFrame, sample_name: str) -> list[dict]:
    rows: list[dict] = []
    has_cafe = sample["has_cafe"].to_numpy()
    for group in PRESENCE_GROUPS:
        column = f"{group}_{PRIMARY_RADIUS}m"
        if column not in sample.columns:
            continue
        present = (sample[column].fillna(0) > 0).to_numpy()
        table = np.array(
            [
                [(present & has_cafe).sum(), (present & ~has_cafe).sum()],
                [(~present & has_cafe).sum(), (~present & ~has_cafe).sum()],
            ]
        )
        if (table.sum(axis=1) == 0).any() or (table.sum(axis=0) == 0).any():
            continue
        chi2, pvalue, _dof, _expected = stats.chi2_contingency(
            table, correction=False
        )
        total = int(table.sum())
        cramers_v = float(np.sqrt(chi2 / total)) if total else float("nan")
        rows.append({
            "sample": sample_name,
            "test": "chi2",
            "feature": group,
            "radius_m": PRIMARY_RADIUS,
            "n_with": int(has_cafe.sum()),
            "n_without": int((~has_cafe).sum()),
            "mean_with": float("nan"),
            "mean_without": float("nan"),
            "median_with": float("nan"),
            "median_without": float("nan"),
            "statistic": round(float(chi2), 4),
            "p_value": float(pvalue),
            "effect_type": "cramers_v",
            "effect_size": round(cramers_v, 4),
        })
    return rows


def spearman_columns(sample: pd.DataFrame) -> list[str]:
    columns = [
        column
        for column in count_columns(sample, PRIMARY_RADIUS)
        if is_feature_column(column)
    ]
    columns += [
        column
        for column in sample.columns
        if is_feature_column(column)
        and feature_kind(column) in ("density", "distance")
    ]
    return columns


def spearman_rows(sample: pd.DataFrame, sample_name: str) -> list[dict]:
    target = pd.to_numeric(sample[PRESENCE_COLUMN], errors="coerce")
    rows: list[dict] = []
    for column in spearman_columns(sample):
        feature, radius = base_feature(column)
        values = pd.to_numeric(sample[column], errors="coerce")
        mask = values.notna() & target.notna()
        if int(mask.sum()) < 3:
            continue
        rho, pvalue = spearman(values[mask], target[mask])
        rows.append({
            "sample": sample_name,
            "test": "spearman",
            "feature": feature,
            "radius_m": radius,
            "n_with": int(target[mask].gt(0).sum()),
            "n_without": int(target[mask].eq(0).sum()),
            "mean_with": float("nan"),
            "mean_without": float("nan"),
            "median_with": float("nan"),
            "median_without": float("nan"),
            "statistic": round(rho, 4),
            "p_value": float(pvalue),
            "effect_type": "spearman_rho",
            "effect_size": round(rho, 4),
        })
    return rows


def attach_fdr(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    result["p_fdr"] = np.nan
    for _keys, group in result.groupby(["sample", "test", "radius_m"]):
        result.loc[group.index, "p_fdr"] = benjamini_hochberg(
            group["p_value"].to_numpy()
        )
    return result


def plot_effects(results: pd.DataFrame) -> None:
    subset = results[
        (results["sample"] == "urban")
        & (results["test"] == "mann_whitney")
        & (results["radius_m"] == PRIMARY_RADIUS)
    ].copy()
    subset = subset.reindex(
        subset["effect_size"].abs().sort_values(ascending=False).index
    ).head(20)
    subset = subset.iloc[::-1]

    figure, axis = plt.subplots(figsize=(10, 8))
    colors = [
        "#4c72b0" if value >= 0 else "#c44e52" for value in subset["effect_size"]
    ]
    axis.barh(subset["feature"], subset["effect_size"], color=colors)
    axis.axvline(0, color="#444444", linewidth=1)
    axis.set_xlabel("rank-biserial: ячейки с кофейней против ячеек без кофейни")
    axis.set_title(
        f"RQ1: размер эффекта признаков (радиус {PRIMARY_RADIUS} м, "
        "городские ячейки)"
    )
    figure.tight_layout()
    figure.savefig(EFFECTS_PNG, dpi=150)
    plt.close(figure)


def plot_associations(results: pd.DataFrame) -> None:
    subset = results[
        (results["sample"] == "urban") & (results["test"] == "chi2")
    ].copy()
    subset = subset.sort_values("effect_size")

    figure, axis = plt.subplots(figsize=(10, 6))
    axis.barh(subset["feature"], subset["effect_size"], color="#55a868")
    axis.set_xlabel("Cramér's V: наличие объектов категории в круге 500 м")
    axis.set_title("RQ1: связь наличия окружения с наличием кофейни в ячейке")
    figure.tight_layout()
    figure.savefig(CHI2_PNG, dpi=150)
    plt.close(figure)


def write_text_report(results: pd.DataFrame, samples: dict[str, pd.DataFrame]) -> None:
    lines = [
        "RQ1: НАЛИЧИЕ КОФЕЙНИ И ОКРУЖЕНИЕ ЯЧЕЙКИ",
        "=" * 70,
        "",
        "ВЫБОРКА",
        "-" * 70,
    ]
    for name, frame in samples.items():
        with_cafe = int(frame["has_cafe"].sum())
        lines.append(
            f"  {name:<10} ячеек {len(frame):>6}; с кофейней {with_cafe:>5}; "
            f"без кофейни {len(frame) - with_cafe:>6}"
        )
    lines.extend([
        "",
        "МЕТОДЫ",
        "-" * 70,
        "Наличие кофейни: cafe_cell_count > 0 (пересечение геометрии кофейни",
        "с ячейкой). Сравниваются признаки окружения в радиусах 300/500/1000 м",
        "и расстояния до ближайшего объекта в пределах 1000 м.",
        "Mann–Whitney U (двусторонний) + rank-biserial; chi2 (2x2, без",
        "поправки) + Cramér's V для бинарного наличия категорий; Spearman",
        "между числом кофеен в ячейке и признаками; FDR Бенджамини–Хохберга",
        "внутри семейства (выборка, тест, радиус).",
        "",
        "Mann–Whitney: крупнейшие эффекты (городские ячейки, радиус 500 м)",
        "-" * 70,
    ])
    subset = results[
        (results["sample"] == "urban")
        & (results["test"] == "mann_whitney")
        & (results["radius_m"] == PRIMARY_RADIUS)
    ].copy()
    subset["abs_effect"] = subset["effect_size"].abs()
    for _, row in subset.sort_values("abs_effect", ascending=False).head(15).iterrows():
        lines.append(
            f"  {row['feature']:<26} r={row['effect_size']:>7.3f} "
            f"p_fdr={row['p_fdr']:.3g} медиана {row['median_with']:g} "
            f"против {row['median_without']:g}"
        )
    lines.extend(["", "Chi2: наличие категорий в круге 500 м", "-" * 70])
    chi2_subset = results[
        (results["sample"] == "urban") & (results["test"] == "chi2")
    ].sort_values("effect_size", ascending=False)
    for _, row in chi2_subset.iterrows():
        lines.append(
            f"  {row['feature']:<26} V={row['effect_size']:>6.3f} "
            f"p_fdr={row['p_fdr']:.3g}"
        )
    lines.extend(["", "Spearman с числом кофеен в ячейке", "-" * 70])
    spearman_subset = results[
        (results["sample"] == "urban") & (results["test"] == "spearman")
    ].copy()
    spearman_subset["abs_effect"] = spearman_subset["effect_size"].abs()
    top_spearman = spearman_subset.sort_values("abs_effect", ascending=False).head(12)
    for _, row in top_spearman.iterrows():
        lines.append(
            f"  {row['feature']:<26} rho={row['effect_size']:>7.3f} "
            f"p_fdr={row['p_fdr']:.3g}"
        )

    lines.extend([
        "",
        "ОГРАНИЧЕНИЯ",
        "-" * 70,
        "1. Связь не причинная: показано различие окружения, а не влияние",
        "   инфраструктуры на появление кофеен.",
        "2. Основная выборка — городские ячейки; все ячейки и жилые ячейки",
        "   даны для проверки устойчивости вывода.",
        "3. Наличие признано по геометрии кофейни OSM; неполнота OSM смещает",
        "   счётчики вниз и по наличию, и по окружению.",
        "4. Часть кофеен имеет категорию unknown, поэтому cafe_coffee и",
        "   cafe_bakery не покрывают все кофейни.",
        "5. FDR применена внутри семейства (выборка, тест, радиус); при",
        "   сравнении разных выборок и радиусов значимость не переносится.",
        "6. Признаки конкурентов в радиусах 500/1000 м частично определяются",
        "   самим наличием кофейни в ячейке и потому не являются независимыми.",
    ])
    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RQ1: наличие кофейни и окружение")
    parser.add_argument("--dsn", default=None, help="строка подключения PostgreSQL")
    args = parser.parse_args(argv)

    engine = create_db_engine(args.dsn)
    try:
        print("RQ1: чтение признаков ячеек...")
        features = load_cell_features(engine)
        grid = load_grid_cells(engine)
    finally:
        engine.dispose()

    samples = build_samples(features, grid)
    rows: list[dict] = []
    for name, sample in samples.items():
        print(f"  выборка {name}: {len(sample)} ячеек")
        rows.extend(mann_whitney_rows(sample, name))
        rows.extend(chi2_rows(sample, name))
        rows.extend(spearman_rows(sample, name))

    results = attach_fdr(pd.DataFrame(rows))
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    results.to_csv(SUMMARY_CSV, index=False, encoding="utf-8-sig")

    plot_effects(results)
    plot_associations(results)
    write_text_report(results, samples)

    print()
    print(f"Строк результатов: {len(results)}")
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_TXT.relative_to(ROOT)}")
    print(f"График: {EFFECTS_PNG.relative_to(ROOT)}")
    print(f"График: {CHI2_PNG.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
