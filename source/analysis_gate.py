"""Гейт решения RQ2: сигнал успешности и выбор целевой переменной модели.

Читает data/reports/analysis_rq2.csv; критерии — |rho| >= 0.2, p_fdr < 0.05
у >= 2 признаков, устойчивость к радиусу 300/500/1000 м.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "reports"

RQ2_CSV = REPORTS_DIR / "analysis_rq2.csv"
GATE_CSV = REPORTS_DIR / "analysis_gate.csv"
GATE_TXT = REPORTS_DIR / "analysis_gate.txt"

MIN_ABS_RHO = 0.2
MAX_FDR = 0.05
MIN_FEATURES = 2
RADII = (300, 500, 1000)
PRIMARY_RADIUS = 500
PRIMARY_ANCHOR = "osm"
PRIMARY_SAMPLE = "main"
PRIMARY_TARGET = "review_count"

DECISION_SIGNAL = "similarity_with_successful_cafes"
DECISION_FALLBACK = "similarity_with_any_cafes"


def evaluate(results: pd.DataFrame) -> pd.DataFrame:
    subset = results[
        (results["anchor"] == PRIMARY_ANCHOR)
        & (results["sample"] == PRIMARY_SAMPLE)
        & (results["target"] == PRIMARY_TARGET)
        & (results["radius_m"].isin(RADII))
    ].copy()

    records: list[dict] = []
    for feature, group in subset.groupby("feature"):
        by_radius = {int(row["radius_m"]): row for _, row in group.iterrows()}
        if PRIMARY_RADIUS not in by_radius:
            continue
        record: dict = {"feature": feature}
        for radius in RADII:
            row = by_radius.get(radius)
            record[f"rho_{radius}"] = float(row["rho"]) if row is not None else np.nan
            record[f"p_fdr_{radius}"] = (
                float(row["p_fdr"]) if row is not None else np.nan
            )

        primary_row = by_radius[PRIMARY_RADIUS]
        primary_pass = (
            abs(primary_row["rho"]) >= MIN_ABS_RHO
            and primary_row["p_fdr"] < MAX_FDR
        )
        sign = np.sign(primary_row["rho"])
        stable_pass = bool(primary_pass)
        for radius in RADII:
            row = by_radius.get(radius)
            if row is None:
                stable_pass = False
                continue
            if (
                abs(row["rho"]) < MIN_ABS_RHO
                or row["p_fdr"] >= MAX_FDR
                or np.sign(row["rho"]) != sign
            ):
                stable_pass = False

        record["primary_pass"] = bool(primary_pass)
        record["radius_stable_pass"] = stable_pass
        records.append(record)

    frame = pd.DataFrame(records)
    if frame.empty:
        return frame
    return frame.sort_values("rho_500", key=lambda s: s.abs(), ascending=False)


def decide(gate: pd.DataFrame) -> tuple[str, list[str]]:
    if gate.empty:
        return DECISION_FALLBACK, []
    passing = gate[gate["radius_stable_pass"]]["feature"].tolist()
    decision = DECISION_SIGNAL if len(passing) >= MIN_FEATURES else DECISION_FALLBACK
    return decision, passing


def write_report(gate: pd.DataFrame, decision: str, passing: list[str]) -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    gate.to_csv(GATE_CSV, index=False, encoding="utf-8-sig")

    lines = [
        "ГЕЙТ РЕШЕНИЯ RQ2: ВЫБОР ЦЕЛИ МОДЕЛИ",
        "=" * 70,
        "",
        "КРИТЕРИИ (зафиксированы в docs/CURRENT_STATUS.md)",
        "-" * 70,
        f"Привязка: {PRIMARY_ANCHOR}; выборка: {PRIMARY_SAMPLE} (>= 3 отзыва);",
        f"цель: {PRIMARY_TARGET}; приоритетный радиус: {PRIMARY_RADIUS} м.",
        f"Сигнал подтверждён, если |rho| >= {MIN_ABS_RHO} и p_fdr < {MAX_FDR}",
        f"минимум у {MIN_FEATURES} признаков на радиусе {PRIMARY_RADIUS} м и",
        "у каждого из них те же знак и значимость на 300 и 1000 м.",
        "",
        "ПРИЗНАКИ, ПРОШЕДШИЕ КРИТЕРИЙ НА РАДИУСЕ 500 М",
        "-" * 70,
    ]
    if gate.empty:
        lines.append("  нет данных")
    else:
        for _, row in gate.iterrows():
            if not row["primary_pass"]:
                continue
            mark = "да" if row["radius_stable_pass"] else "нет"
            lines.append(
                f"  {row['feature']:<26} rho: "
                f"300={row['rho_300']:+.3f} 500={row['rho_500']:+.3f} "
                f"1000={row['rho_1000']:+.3f}; устойчиво: {mark}"
            )

    lines.extend(["", "ВЕРДИКТ", "-" * 70])
    if decision == DECISION_SIGNAL:
        lines.append(
            f"Сигнал успешности подтверждён ({len(passing)} признаков: "
            + ", ".join(passing)
            + ")."
        )
        lines.append(
            "Этап 4: модель измеряет сходство с успешными кофейнями "
            "(exact/high, >= 3 отзыва)."
        )
    else:
        lines.append(
            "Сигнал успешности не подтверждён: устойчивых признаков "
            f"{len(passing)} < {MIN_FEATURES}."
        )
        lines.append(
            "Этап 4: откат к семантике сходства с любыми существующими "
            "кофейнями (как в PROJECT_BRIEF.md)."
        )
    lines.extend([
        "",
        "ОГРАНИЧЕНИЯ",
        "-" * 70,
        "1. Гейт — статистическое правило, а не доказательство причинности.",
        "2. Признаки конкурентов и плотности взаимосвязаны, поэтому число",
        "   независимых подтверждений меньше числа прошедших признаков.",
        "3. Число отзывов — прокси пользовательского внимания, а не прибыль.",
        "4. Выборка основного среза мала; часть результатов может не",
        "   повториться на другом периоде или городе.",
    ])
    lines.append("")
    lines.append(f"Код решения: {decision}")
    GATE_TXT.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Гейт решения по результатам RQ2")
    parser.parse_args(argv)

    if not RQ2_CSV.exists():
        raise FileNotFoundError(
            f"Нет результатов RQ2: {RQ2_CSV}. Сначала выполните: "
            "python -m source.analysis_rq2"
        )
    results = pd.read_csv(RQ2_CSV, encoding="utf-8-sig")
    gate = evaluate(results)
    decision, passing = decide(gate)
    write_report(gate, decision, passing)

    print("ГЕЙТ РЕШЕНИЯ RQ2")
    print("=" * 60)
    print(f"Устойчивых признаков: {len(passing)} из {len(gate)}")
    print(f"Решение: {decision}")
    print(f"Отчёт: {GATE_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {GATE_TXT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
