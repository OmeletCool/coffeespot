"""Общие функции этапа анализа: признаки из PostGIS, FDR, бутстрап.

Признаки хранятся в длинном формате (feature, radius_m, value);
здесь они разворачиваются в широкую таблицу с колонками feature_<r>m.
"""

from __future__ import annotations

import re
import warnings

import numpy as np
import pandas as pd
from scipy import stats
from sqlalchemy import text
from sqlalchemy.engine import Engine

RADII = (300, 500, 1000)
PRIMARY_RADIUS = 500
BOOTSTRAP_SEED = 20261215
BOOTSTRAP_SAMPLES = 2000
RADIUS_PATTERN = re.compile(r"_(\d+)m$")
FEATURE_GROUPS = ("cafe", "stop", "metro", "shop", "office", "education", "housing", "green")


def is_feature_column(column: str) -> bool:
    """Отделяет колонки признаков окружения от служебных колонок таблиц."""
    if column.startswith("dist_"):
        return True
    return column.split("_", 1)[0] in FEATURE_GROUPS


def column_name(feature: str, radius_m: int) -> str:
    return feature if radius_m == 0 else f"{feature}_{radius_m}m"


def base_feature(column: str) -> tuple[str, int]:
    """Возвращает (базовое имя признака, радиус) для колонки широкой таблицы."""
    match = RADIUS_PATTERN.search(column)
    if match:
        return column[:match.start()], int(match.group(1))
    return column, 0


def pivot_features(long: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    frame = long.copy()
    frame["column"] = [
        column_name(feature, radius)
        for feature, radius in zip(frame["feature"], frame["radius_m"])
    ]
    wide = frame.pivot(index=keys, columns="column", values="value")
    wide.columns.name = None
    return wide.reset_index()


def load_cell_features(engine: Engine) -> pd.DataFrame:
    """Читает analysis.cell_features в широкую таблицу по ячейкам."""
    with engine.connect() as conn:
        long = pd.read_sql_query(
            text(
                "SELECT cell_id, radius_m, feature, value "
                "FROM analysis.cell_features"
            ),
            conn,
        )
    return pivot_features(long, ["cell_id"])


def load_grid_cells(engine: Engine) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql_query(
            text(
                "SELECT cell_id, grid_row, grid_col, area_m2, is_urban "
                "FROM analysis.grid_cells ORDER BY cell_id"
            ),
            conn,
        )


def load_point_features(engine: Engine, anchor: str) -> pd.DataFrame:
    """Читает analysis.point_features одной точки привязки (osm или org)."""
    with engine.connect() as conn:
        long = pd.read_sql_query(
            text(
                "SELECT org_key, radius_m, feature, value "
                "FROM analysis.point_features WHERE anchor = :anchor"
            ),
            conn,
            params={"anchor": anchor},
        )
    return pivot_features(long, ["org_key"])


def load_strong_matches(engine: Engine) -> pd.DataFrame:
    """Сильные сопоставления exact/high — выборка RQ2."""
    with engine.connect() as conn:
        return pd.read_sql_query(
            text(
                "SELECT org_key, review_count, success_review_count, "
                "success_mean_rating, success_median_rating, "
                "success_share_ge4, success_share_le2, success_trustworthy, "
                "match_level, osm_type, osm_id, osm_name, osm_category, "
                "distance_m, name_similarity "
                "FROM analysis.organization_match "
                "WHERE match_level IN ('exact', 'high')"
            ),
            conn,
        )


def feature_kind(column: str) -> str:
    """Тип признака по имени колонки широкой таблицы."""
    if column.startswith("dist_"):
        return "distance"
    if column.endswith("_density_km2"):
        return "density"
    if column.startswith("housing_area_m2"):
        return "area"
    if column == "cafe_cell_count":
        return "cell"
    return "count"


def count_columns(frame: pd.DataFrame, radius_m: int) -> list[str]:
    """Колонки счётчиков для радиуса (без расстояний, плотностей и площади)."""
    suffix = f"_{radius_m}m"
    return [
        column
        for column in frame.columns
        if column.endswith(suffix) and feature_kind(column) == "count"
    ]


def benjamini_hochberg(pvalues: object) -> np.ndarray:
    """Поправка Бенджамини–Хохберга; NaN-значения остаются NaN."""
    values = np.asarray(pvalues, dtype=float)
    result = np.full(values.shape, np.nan, dtype=float)
    mask = np.isfinite(values)
    selected = values[mask]
    size = selected.size
    if size == 0:
        return result

    order = np.argsort(selected)
    ranked = selected[order] * size / np.arange(1, size + 1)
    adjusted = np.minimum.accumulate(ranked[::-1])[::-1]
    restored = np.empty(size, dtype=float)
    restored[order] = np.clip(adjusted, 0.0, 1.0)
    result[mask] = restored
    return result


def mann_whitney(x: object, y: object) -> tuple[float, float, float]:
    """Возвращает (U, p, rank-biserial) для двух независимых выборок."""
    left = np.asarray(x, dtype=float)
    right = np.asarray(y, dtype=float)
    if left.size == 0 or right.size == 0:
        return float("nan"), float("nan"), float("nan")
    test = stats.mannwhitneyu(left, right, alternative="two-sided")
    rank_biserial = 2.0 * test.statistic / (left.size * right.size) - 1.0
    return float(test.statistic), float(test.pvalue), float(rank_biserial)


def spearman(x: object, y: object) -> tuple[float, float]:
    left = np.asarray(x, dtype=float)
    right = np.asarray(y, dtype=float)
    # Константный признак даёт NaN и предупреждение scipy; результат тот же.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = stats.spearmanr(left, right)
    return float(result.statistic), float(result.pvalue)


def bootstrap_spearman_ci(
    x: object,
    y: object,
    samples: int = BOOTSTRAP_SAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float]:
    """Перцентильный бутстрап-ДИ 95 % для коэффициента Спирмена."""
    left = np.asarray(x, dtype=float)
    right = np.asarray(y, dtype=float)
    if left.size < 3:
        return float("nan"), float("nan")

    rng = np.random.default_rng(seed)
    values: list[float] = []
    for _ in range(samples):
        index = rng.integers(0, left.size, left.size)
        rho, _ = spearman(left[index], right[index])
        if np.isfinite(rho):
            values.append(rho)
    if not values:
        return float("nan"), float("nan")
    low, high = np.percentile(values, [2.5, 97.5])
    return float(low), float(high)


def bootstrap_spearman_many(
    x: np.ndarray,
    targets: dict[str, np.ndarray],
    samples: int = BOOTSTRAP_SAMPLES,
    seed: int = BOOTSTRAP_SEED,
    indices: np.ndarray | None = None,
) -> dict[str, tuple[float, float]]:
    """ДИ для нескольких целевых переменных на одних и тех же ресемплах."""
    size = x.size
    if indices is None:
        rng = np.random.default_rng(seed)
        indices = rng.integers(0, size, (samples, size))

    ranks_x = stats.rankdata(x[indices], method="average", axis=1)
    centered_x = ranks_x - ranks_x.mean(axis=1, keepdims=True)
    squared_x = (centered_x * centered_x).sum(axis=1)

    result: dict[str, tuple[float, float]] = {}
    for name, target in targets.items():
        ranks_y = stats.rankdata(target[indices], method="average", axis=1)
        centered_y = ranks_y - ranks_y.mean(axis=1, keepdims=True)
        squared_y = (centered_y * centered_y).sum(axis=1)
        denominator = np.sqrt(squared_x * squared_y)
        with np.errstate(invalid="ignore", divide="ignore"):
            rhos = (centered_x * centered_y).sum(axis=1) / denominator
        rhos = rhos[np.isfinite(rhos)]
        if rhos.size:
            low, high = np.percentile(rhos, [2.5, 97.5])
            result[name] = (float(low), float(high))
        else:
            result[name] = (float("nan"), float("nan"))
    return result
