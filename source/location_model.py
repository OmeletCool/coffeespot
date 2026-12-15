"""Модель оценки локации 0–100 как сходства с окружением существующих кофеен.

Строит референс в PostGIS (этап model) и считает оценку с объяснением факторов.
Запуск: python -m source.location_model [--dsn DSN].
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from .analysis_common import PRIMARY_RADIUS, column_name, pivot_features
from .db import create_db_engine
from .load_db import split_sql

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "reports"
MODEL_SQL = ROOT / "db" / "analysis_model.sql"
CONTEXT_SQL = ROOT / "db" / "point_context.sql"
SQL_FILES = (MODEL_SQL, CONTEXT_SQL)

SUMMARY_CSV = REPORTS_DIR / "analysis_model.csv"
SUMMARY_TXT = REPORTS_DIR / "analysis_model.txt"
SCORES_PNG = REPORTS_DIR / "analysis_model_scores.png"
RQ1_CSV = REPORTS_DIR / "analysis_rq1.csv"

DISTANCE_CAP_M = 1000.0
NEUTRAL_CONTRIBUTION = 0.05
REFERENCE_SAMPLE = "urban"
REFERENCE_TEST = "mann_whitney"


@dataclass(frozen=True)
class ModelFeature:
    column: str
    base: str
    radius_m: int
    kind: str
    title: str
    unit: str


MODEL_FEATURES = (
    ModelFeature(
        "cafe_all_500m", "cafe_all", PRIMARY_RADIUS, "count",
        "Кофейни-конкуренты в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "stop_all_500m", "stop_all", PRIMARY_RADIUS, "count",
        "Остановки транспорта в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "metro_all_500m", "metro_all", PRIMARY_RADIUS, "count",
        "Объекты метро в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "shop_all_500m", "shop_all", PRIMARY_RADIUS, "count",
        "Магазины в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "office_all_500m", "office_all", PRIMARY_RADIUS, "count",
        "Офисы в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "education_all_500m", "education_all", PRIMARY_RADIUS, "count",
        "Вузы и колледжи в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "green_all_500m", "green_all", PRIMARY_RADIUS, "count",
        "Парки, сады и площадки в радиусе 500 м", "шт.",
    ),
    ModelFeature(
        "housing_area_m2_500m", "housing_area_m2", PRIMARY_RADIUS, "area",
        "Площадь жилой застройки в радиусе 500 м", "м²",
    ),
    ModelFeature(
        "dist_cafe_m", "dist_cafe_m", 0, "distance",
        "Расстояние до ближайшей кофейни", "м",
    ),
    ModelFeature(
        "dist_stop_m", "dist_stop_m", 0, "distance",
        "Расстояние до ближайшей остановки", "м",
    ),
    ModelFeature(
        "dist_metro_m", "dist_metro_m", 0, "distance",
        "Расстояние до ближайшего объекта метро", "м",
    ),
    ModelFeature(
        "dist_shop_m", "dist_shop_m", 0, "distance",
        "Расстояние до ближайшего магазина", "м",
    ),
    ModelFeature(
        "dist_office_m", "dist_office_m", 0, "distance",
        "Расстояние до ближайшего офиса", "м",
    ),
    ModelFeature(
        "dist_education_m", "dist_education_m", 0, "distance",
        "Расстояние до ближайшего вуза или колледжа", "м",
    ),
    ModelFeature(
        "dist_green_m", "dist_green_m", 0, "distance",
        "Расстояние до ближайшего парка или площадки", "м",
    ),
    ModelFeature(
        "dist_housing_m", "dist_housing_m", 0, "distance",
        "Расстояние до ближайшего жилого здания", "м",
    ),
)

FEATURE_COLUMNS = tuple(spec.column for spec in MODEL_FEATURES)
BASE_FEATURES = tuple(sorted({spec.base for spec in MODEL_FEATURES}))


@dataclass
class LocationScore:
    score: float
    raw_similarity: float
    factors: pd.DataFrame
    features: dict[str, float]


def _prepare_series(values: pd.Series, spec: ModelFeature) -> pd.Series:
    series = pd.to_numeric(values, errors="coerce")
    if spec.kind == "distance":
        return series.fillna(DISTANCE_CAP_M).clip(0.0, DISTANCE_CAP_M)
    return series.fillna(0.0).clip(lower=0.0)


def _prepare_value(value: float | None, spec: ModelFeature) -> float:
    try:
        prepared = float(value) if value is not None else float("nan")
    except (TypeError, ValueError):
        prepared = float("nan")
    if not np.isfinite(prepared):
        prepared = DISTANCE_CAP_M if spec.kind == "distance" else 0.0
    if spec.kind == "distance":
        return float(np.clip(prepared, 0.0, DISTANCE_CAP_M))
    return float(max(prepared, 0.0))


def _empirical_cdf(
    sorted_reference: np.ndarray,
    values: np.ndarray | float,
) -> np.ndarray | float:
    left = np.searchsorted(sorted_reference, values, side="left")
    right = np.searchsorted(sorted_reference, values, side="right")
    result = (left + right) / (2.0 * sorted_reference.size)
    if np.isscalar(values):
        return float(result)
    return result


def load_feature_weights() -> pd.DataFrame:
    """Веса признаков по |rank-biserial| из RQ1 (городские ячейки)."""
    if not RQ1_CSV.exists():
        raise FileNotFoundError(
            f"Нет результатов RQ1: {RQ1_CSV}. Сначала выполните: "
            "python -m source.analysis_rq1"
        )
    results = pd.read_csv(RQ1_CSV, encoding="utf-8-sig")
    subset = results[
        (results["sample"] == REFERENCE_SAMPLE)
        & (results["test"] == REFERENCE_TEST)
    ]
    records: list[dict] = []
    for spec in MODEL_FEATURES:
        row = subset[
            (subset["feature"] == spec.base)
            & (subset["radius_m"] == spec.radius_m)
        ]
        if row.empty:
            raise ValueError(
                f"В RQ1 нет эффекта для признака {spec.base} "
                f"(радиус {spec.radius_m} м)"
            )
        effect = float(row["effect_size"].iloc[0])
        if not np.isfinite(effect) or effect == 0.0:
            raise ValueError(
                f"Некорректный эффект RQ1 для признака {spec.base}: {effect}"
            )
        records.append({
            "feature": spec.column,
            "rq1_effect": effect,
            "abs_effect": abs(effect),
        })
    frame = pd.DataFrame(records).set_index("feature")
    frame["weight"] = frame["abs_effect"] / float(frame["abs_effect"].sum())
    return frame[["rq1_effect", "weight"]]


@dataclass
class LocationModel:
    weights: pd.Series
    rq1_effects: pd.Series
    reference_medians: pd.Series
    reference_sorted: dict[str, np.ndarray]
    reference_values: pd.DataFrame
    calibration_scores: np.ndarray
    weight_vector: np.ndarray
    directions: np.ndarray

    @classmethod
    def from_reference(
        cls,
        reference_wide: pd.DataFrame,
        weight_table: pd.DataFrame,
        calibration_scores: np.ndarray | None = None,
    ) -> "LocationModel":
        missing = [
            column for column in FEATURE_COLUMNS
            if column not in reference_wide.columns
        ]
        if missing:
            raise ValueError(f"В референсе нет колонок: {', '.join(missing)}")

        raw = pd.DataFrame(index=reference_wide.index)
        sorted_map: dict[str, np.ndarray] = {}
        for spec in MODEL_FEATURES:
            values = _prepare_series(reference_wide[spec.column], spec)
            raw[spec.column] = values.to_numpy(dtype=float)
            sorted_map[spec.column] = np.sort(raw[spec.column].to_numpy(dtype=float))

        weights = weight_table.reindex(FEATURE_COLUMNS)["weight"].astype(float)
        rq1_effects = weight_table.reindex(FEATURE_COLUMNS)[
            "rq1_effect"
        ].astype(float)
        if weights.isna().any() or rq1_effects.isna().any():
            raise ValueError("В таблице весов нет всех признаков модели")
        calibration = (
            np.asarray(calibration_scores, dtype=float)
            if calibration_scores is not None
            else np.empty(0, dtype=float)
        )
        calibration = np.sort(calibration[np.isfinite(calibration)])
        directions = np.where(
            rq1_effects.to_numpy(dtype=float) >= 0.0, 1.0, -1.0
        )

        return cls(
            weights=weights,
            rq1_effects=rq1_effects,
            reference_medians=raw.median(),
            reference_sorted=sorted_map,
            reference_values=raw,
            calibration_scores=calibration,
            weight_vector=weights.to_numpy(dtype=float),
            directions=directions,
        )

    def encode(self, features: dict[str, float]) -> np.ndarray:
        """Переводит значения признаков точки в квартили распределения кофеен."""
        quantiles = np.empty(len(MODEL_FEATURES), dtype=float)
        for index, spec in enumerate(MODEL_FEATURES):
            value = _prepare_value(features.get(spec.column), spec)
            quantiles[index] = _empirical_cdf(
                self.reference_sorted[spec.column], value
            )
        return quantiles

    def encode_frame(self, frame: pd.DataFrame) -> np.ndarray:
        quantiles = np.empty((len(frame), len(MODEL_FEATURES)), dtype=float)
        for index, spec in enumerate(MODEL_FEATURES):
            if spec.column not in frame.columns:
                values = np.full(len(frame), np.nan)
            else:
                values = _prepare_series(
                    frame[spec.column], spec
                ).to_numpy(dtype=float)
            quantiles[:, index] = _empirical_cdf(
                self.reference_sorted[spec.column], values
            )
        return quantiles

    def _orient(self, quantiles: np.ndarray) -> np.ndarray:
        # Направление «как у кофеен» задаёт знак эффекта RQ1: расстояния
        # уменьшаются с ростом счётчиков и наоборот.
        return np.where(self.directions > 0, quantiles, 1.0 - quantiles)

    def raw_similarity(self, features: dict[str, float]) -> float:
        quantiles = self.encode(features)
        return float(np.dot(self._orient(quantiles), self.weight_vector))

    def raw_similarity_frame(self, frame: pd.DataFrame) -> np.ndarray:
        quantiles = self.encode_frame(frame)
        oriented = self._orient(quantiles)
        return oriented @ self.weight_vector

    def score_from_raw(self, raw_score: float) -> float:
        if self.calibration_scores.size == 0:
            raise ValueError("Модель не откалибрована: нет оценок фона")
        count = int(
            np.searchsorted(self.calibration_scores, raw_score, side="right")
        )
        return float(np.clip(100.0 * count / self.calibration_scores.size, 0.0, 100.0))

    def scores_from_raw(self, raw_scores: np.ndarray) -> np.ndarray:
        if self.calibration_scores.size == 0:
            raise ValueError("Модель не откалибрована: нет оценок фона")
        values = np.asarray(raw_scores, dtype=float)
        count = np.searchsorted(self.calibration_scores, values, side="right")
        return np.clip(
            100.0 * count / self.calibration_scores.size, 0.0, 100.0
        )


def score_point(
    model: LocationModel,
    features: dict[str, float],
    explain: bool = True,
) -> LocationScore:
    """Считает оценку точки и вклад каждого признака в пунктах шкалы."""
    prepared = {
        spec.column: _prepare_value(features.get(spec.column), spec)
        for spec in MODEL_FEATURES
    }
    quantiles = model.encode(prepared)
    likeness = model._orient(quantiles)
    raw_score = float(np.dot(likeness, model.weight_vector))
    score = model.score_from_raw(raw_score)

    if not explain:
        return LocationScore(
            score=score,
            raw_similarity=raw_score,
            factors=pd.DataFrame(),
            features=prepared,
        )

    rows: list[dict] = []
    for index, spec in enumerate(MODEL_FEATURES):
        value = prepared[spec.column]
        typical_value = float(model.reference_medians[spec.column])
        typical_quantile = _empirical_cdf(
            model.reference_sorted[spec.column], typical_value
        )
        typical_likeness = (
            typical_quantile
            if model.directions[index] > 0.0
            else 1.0 - typical_quantile
        )
        raw_without = raw_score + model.weight_vector[index] * (
            typical_likeness - likeness[index]
        )
        score_without = model.score_from_raw(raw_without)
        contribution = score - score_without
        if contribution > NEUTRAL_CONTRIBUTION:
            direction = "повысил"
        elif contribution < -NEUTRAL_CONTRIBUTION:
            direction = "понизил"
        else:
            direction = "нейтрально"
        rows.append({
            "feature": spec.column,
            "title": spec.title,
            "value": round(value, 3),
            "unit": spec.unit,
            "typical_value": round(typical_value, 3),
            "percentile": round(float(quantiles[index]) * 100.0, 1),
            "cafe_likeness": round(float(likeness[index]) * 100.0, 1),
            "weight": round(float(model.weight_vector[index]), 4),
            "contribution": round(float(contribution), 2),
            "direction": direction,
        })

    factors = pd.DataFrame(rows)
    factors["abs_contribution"] = factors["contribution"].abs()
    factors = factors.sort_values("abs_contribution", ascending=False).drop(
        columns=["abs_contribution"]
    )
    return LocationScore(
        score=score,
        raw_similarity=raw_score,
        factors=factors,
        features=prepared,
    )


def apply_model_sql(engine: Engine) -> None:
    with engine.begin() as conn:
        for path in SQL_FILES:
            statements = split_sql(path.read_text(encoding="utf-8"))
            total = len(statements)
            for index, statement in enumerate(statements, start=1):
                print(f"  {path.name} [{index}/{total}] "
                      f"{statement[:60].splitlines()[0]}")
                conn.exec_driver_sql(statement)


def load_reference_wide(engine: Engine) -> pd.DataFrame:
    with engine.connect() as conn:
        long = pd.read_sql_query(
            text(
                "SELECT osm_type, osm_id, radius_m, feature, value "
                "FROM analysis.model_reference_features"
            ),
            conn,
        )
    if long.empty:
        raise ValueError(
            "Таблица analysis.model_reference_features пуста: сначала "
            "выполните SQL этапа model"
        )
    return pivot_features(long, ["osm_type", "osm_id"])


def load_background_wide(engine: Engine) -> pd.DataFrame:
    query = text(
        "SELECT g.cell_id, f.radius_m, f.feature, f.value "
        "FROM analysis.grid_cells g "
        "JOIN analysis.cell_features f ON f.cell_id = g.cell_id "
        "WHERE g.is_urban "
        "  AND f.radius_m IN (0, 500) "
        "  AND f.feature IN :features"
    ).bindparams(bindparam("features", expanding=True))
    with engine.connect() as conn:
        long = pd.read_sql_query(
            query,
            conn,
            params={"features": list(BASE_FEATURES)},
        )
    if long.empty:
        raise ValueError("Нет признаков городских ячеек для калибровки")
    return pivot_features(long, ["cell_id"])


def load_calibration_scores(engine: Engine) -> np.ndarray:
    with engine.connect() as conn:
        frame = pd.read_sql_query(
            text("SELECT raw_score FROM analysis.model_calibration"),
            conn,
        )
    return np.sort(frame["raw_score"].to_numpy(dtype=float))


def store_calibration_scores(engine: Engine, raw_scores: np.ndarray) -> None:
    rows = [{"raw_score": float(value)} for value in raw_scores]
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM analysis.model_calibration"))
        if rows:
            conn.execute(
                text(
                    "INSERT INTO analysis.model_calibration (raw_score) "
                    "VALUES (:raw_score)"
                ),
                rows,
            )


def load_model(engine: Engine) -> LocationModel:
    reference = load_reference_wide(engine)
    weights = load_feature_weights()
    calibration = load_calibration_scores(engine)
    return LocationModel.from_reference(reference, weights, calibration)


def compute_point_features(
    engine: Engine,
    lat: float,
    lon: float,
) -> dict[str, float]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT feature, radius_m, value "
                "FROM analysis.model_point_features(:lat, :lon)"
            ),
            {"lat": float(lat), "lon": float(lon)},
        ).mappings().all()
    return {
        column_name(row["feature"], int(row["radius_m"])): float(row["value"])
        for row in rows
    }


def score_location(
    engine: Engine,
    lat: float,
    lon: float,
    model: LocationModel | None = None,
) -> LocationScore:
    """Оценка произвольной точки Москвы по данным PostGIS."""
    if model is None:
        model = load_model(engine)
    features = compute_point_features(engine, lat, lon)
    return score_point(model, features)


def collect_checks(
    engine: Engine,
    model: LocationModel,
    reference: pd.DataFrame,
    background_size: int,
    reference_scores: np.ndarray,
    background_scores: np.ndarray,
) -> tuple[list[tuple[str, int | float]], list[dict]]:
    with engine.connect() as conn:
        cafes = int(
            conn.execute(
                text("SELECT count(*) FROM osm.cafes WHERE geom IS NOT NULL")
            ).scalar_one()
        )
        reference_rows = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM analysis.model_reference_features"
                )
            ).scalar_one()
        )
        missing_features = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM ("
                    "  SELECT osm_type, osm_id "
                    "  FROM analysis.model_reference_features "
                    "  GROUP BY osm_type, osm_id "
                    f"  HAVING count(*) <> {len(MODEL_FEATURES)}"
                    ") AS incomplete"
                )
            ).scalar_one()
        )
        null_values = int(
            conn.execute(
                text(
                    "SELECT count(*) FROM analysis.model_reference_features "
                    "WHERE value IS NULL"
                )
            ).scalar_one()
        )

    calibration_size = int(model.calibration_scores.size)
    all_scores = np.concatenate([reference_scores, background_scores])
    finite_scores = bool(np.all(np.isfinite(all_scores)))
    metrics: list[tuple[str, int | float]] = [
        ("reference_cafes", int(len(reference))),
        ("reference_feature_rows", reference_rows),
        ("reference_expected_rows", cafes * len(MODEL_FEATURES)),
        ("calibration_cells", calibration_size),
        ("background_cells", int(background_size)),
        ("reference_score_mean", round(float(reference_scores.mean()), 2)),
        ("reference_score_median", round(float(np.median(reference_scores)), 2)),
        ("reference_score_p10", round(float(np.percentile(reference_scores, 10)), 2)),
        ("reference_score_p90", round(float(np.percentile(reference_scores, 90)), 2)),
        ("background_score_mean", round(float(background_scores.mean()), 2)),
        ("background_score_median", round(float(np.median(background_scores)), 2)),
        ("background_score_p10", round(float(np.percentile(background_scores, 10)), 2)),
        ("background_score_p90", round(float(np.percentile(background_scores, 90)), 2)),
    ]
    checks = [
        {
            "name": "референс: все кофейни с геометрией",
            "ok": len(reference) == cafes,
            "detail": f"{len(reference)} из {cafes}",
        },
        {
            "name": "референс: у каждой кофейни полный набор признаков",
            "ok": (
                missing_features == 0
                and reference_rows == cafes * len(MODEL_FEATURES)
            ),
            "detail": (
                f"строк {reference_rows}, ожидается "
                f"{cafes * len(MODEL_FEATURES)}; неполных {missing_features}"
            ),
        },
        {
            "name": "референс: пропусков значений нет",
            "ok": null_values == 0,
            "detail": f"NULL {null_values}",
        },
        {
            "name": "калибровка: городские ячейки использованы",
            "ok": calibration_size > 0 and calibration_size == background_size,
            "detail": f"оценок {calibration_size}, ячеек {background_size}",
        },
        {
            "name": "веса: все признаки получили положительный вес",
            "ok": bool((model.weight_vector > 0).all()),
            "detail": f"минимум {model.weight_vector.min():.4f}",
        },
        {
            "name": "оценки: конечны и лежат в 0–100",
            "ok": (
                finite_scores
                and bool(all_scores.min() >= 0)
                and bool(all_scores.max() <= 100)
            ),
            "detail": f"диапазон {all_scores.min():.2f}–{all_scores.max():.2f}",
        },
        {
            "name": "модель: медианная оценка кофеен выше фона",
            "ok": float(np.median(reference_scores))
            > float(np.median(background_scores)),
            "detail": (
                f"кофейни {np.median(reference_scores):.1f}, "
                f"фон {np.median(background_scores):.1f}"
            ),
        },
    ]
    return metrics, checks


def plot_scores(
    model: LocationModel,
    reference_scores: np.ndarray,
    background_scores: np.ndarray,
) -> None:
    figure, (axis_scores, axis_weights) = plt.subplots(1, 2, figsize=(13, 5))
    bins = np.linspace(0, 100, 21)
    axis_scores.hist(
        background_scores, bins=bins, color="#4c72b0", alpha=0.6,
        label="городские ячейки",
    )
    axis_scores.hist(
        reference_scores, bins=bins, color="#c44e52", alpha=0.6,
        label="кофейни OSM",
    )
    axis_scores.set_xlabel("Оценка, 0–100")
    axis_scores.set_ylabel("Число объектов")
    axis_scores.set_title("Распределение оценок модели")
    axis_scores.legend()

    weights = model.weights.sort_values()
    axis_weights.barh(weights.index, weights.values, color="#55a868")
    axis_weights.set_xlabel("Нормированный вес признака")
    axis_weights.set_title("Веса признаков по RQ1")
    figure.tight_layout()
    figure.savefig(SCORES_PNG, dpi=150)
    plt.close(figure)


def write_report(
    model: LocationModel,
    metrics: list[tuple[str, int | float]],
    checks: list[dict],
    reference_scores: np.ndarray,
    background_scores: np.ndarray,
) -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    feature_rows: list[dict] = []
    for spec in MODEL_FEATURES:
        values = model.reference_values[spec.column].to_numpy(dtype=float)
        feature_rows.append({
            "feature": spec.column,
            "source_feature": spec.base,
            "radius_m": spec.radius_m,
            "kind": spec.kind,
            "title": spec.title,
            "unit": spec.unit,
            "rq1_effect": round(float(model.rq1_effects[spec.column]), 4),
            "weight": round(float(model.weights[spec.column]), 4),
            "reference_median": round(float(np.median(values)), 4),
            "reference_p25": round(float(np.percentile(values, 25)), 4),
            "reference_p75": round(float(np.percentile(values, 75)), 4),
        })
    pd.DataFrame(feature_rows).to_csv(
        SUMMARY_CSV, index=False, encoding="utf-8-sig"
    )

    lines = [
        "МОДЕЛЬ ОЦЕНКИ ЛОКАЦИИ 0–100: СХОДСТВО С КОФЕЙНЯМИ",
        "=" * 70,
        "",
        "СЕМАНТИКА",
        "-" * 70,
        "Гейт RQ2 не подтвердил сигнал успешности: модель измеряет сходство",
        "окружения точки с окружением всех существующих кофеен (код решения",
        "similarity_with_any_cafes). Оценка не является вероятностью прибыли.",
        "",
        "МЕТОД",
        "-" * 70,
        "Референс: все кофейни OSM с геометрией (для полигонов — точка на",
        "поверхности); сама кофейня исключена из счётчиков конкурентов и",
        "расстояния до ближайшей кофейни.",
        f"Признаки: счётчики в круге {PRIMARY_RADIUS} м и расстояния до ближайшего",
        f"объекта (поиск до {DISTANCE_CAP_M:g} м, отсутствие объекта даёт "
        f"{DISTANCE_CAP_M:g} м);",
        "площадь жилой застройки — прокси населения.",
        "Каждый признак переведён в квартиль распределения кофеен.",
        "Направление «как у кофеен» задаёт знак эффекта RQ1: счётчики и",
        "площадь растут, расстояния сокращаются.",
        "Веса — нормированные |rank-biserial| RQ1 (городские ячейки, 500 м).",
        "Сходство — взвешенная сумма ориентированных квартилей (0–1).",
        "Калибровка 0–100: процентиль сходства среди городских ячеек Москвы",
        "(analysis.cell_features, is_urban).",
        "Объяснение фактора: изменение оценки при замене значения признака",
        "на медиану референса; положительный вклад повышает оценку.",
        "",
        "ИТОГОВАЯ СТАТИСТИКА",
        "-" * 70,
    ]
    for metric, value in metrics:
        lines.append(f"{metric:<32} {value}")
    lines.extend(["", "ПРОВЕРКИ", "-" * 70])
    for check in checks:
        mark = "OK" if check["ok"] else "FAIL"
        lines.append(f"  [{mark}] {check['name']}: {check['detail']}")

    failures = sum(1 for check in checks if not check["ok"])
    lines.extend(["", "ВЕСА И ТИПИЧНЫЕ ЗНАЧЕНИЯ", "-" * 70])
    for row in sorted(
        feature_rows, key=lambda item: item["weight"], reverse=True
    ):
        lines.append(
            f"  {row['feature']:<22} вес {row['weight']:.3f} "
            f"медиана {row['reference_median']:g} {row['unit']}"
        )
    lines.extend([
        "",
        "ОГРАНИЧЕНИЯ",
        "-" * 70,
        "1. Сходство с кофейнями — описательная мера, не прогноз прибыли.",
        "2. Признаки конкурентов и расстояния частично определяются самим",
        "   наличием кофеен и потому не независимы.",
        "3. Неполнота OSM смещает счётчики вниз; отсутствие объекта в OSM",
        "   не означает его отсутствия в городе.",
        "4. Оценка калибрована по городским ячейкам Москвы и не переносится",
        "   на другие города без пересборки модели.",
        "",
    ])
    if failures:
        lines.append(
            f"ИТОГ: обнаружены расхождения ({failures}) — см. FAIL выше"
        )
    else:
        lines.append("ИТОГ: модель построена, проверки пройдены")
    SUMMARY_TXT.write_text("\n".join(lines), encoding="utf-8")
    plot_scores(model, reference_scores, background_scores)
    print("\n".join(lines[-2:]))
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Модель оценки локации")
    parser.add_argument("--dsn", default=None, help="строка подключения PostgreSQL")
    args = parser.parse_args(argv)

    engine = create_db_engine(args.dsn)
    try:
        print("Модель: применение SQL и заполнение референса...")
        apply_model_sql(engine)
        reference = load_reference_wide(engine)
        weights = load_feature_weights()
        model = LocationModel.from_reference(reference, weights)
        print(f"  кофеен в референсе: {len(reference)}")

        print("Модель: калибровка по городским ячейкам...")
        background = load_background_wide(engine)
        background_raw = model.raw_similarity_frame(background)
        calibration_scores = np.sort(background_raw)
        store_calibration_scores(engine, calibration_scores)
        model.calibration_scores = calibration_scores
        print(f"  городских ячеек: {len(background)}")

        reference_raw = model.raw_similarity_frame(model.reference_values)
        reference_scores = model.scores_from_raw(reference_raw)
        background_scores = model.scores_from_raw(background_raw)
        metrics, checks = collect_checks(
            engine,
            model,
            reference,
            len(background),
            reference_scores,
            background_scores,
        )
    finally:
        engine.dispose()

    code = write_report(
        model, metrics, checks, reference_scores, background_scores
    )
    print(f"Отчёт: {SUMMARY_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {SUMMARY_TXT.relative_to(ROOT)}")
    print(f"График: {SCORES_PNG.relative_to(ROOT)}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
