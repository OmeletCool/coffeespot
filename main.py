"""Оркестратор этапов coffeespot.

Запуск:
    python main.py --list
    python main.py --stage <этап> [--force]
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Callable


ROOT = Path(__file__).resolve().parent

RAW_PBF = ROOT / "data" / "raw" / "central-fed-district-240101.osm.pbf"
RAW_PARQUET = ROOT / "data" / "raw" / "geo-reviews-2023.parquet"
STAGE_INPUTS = {
    "reviews": (RAW_PARQUET,),
    "osm": (RAW_PBF,),
    "infra": (RAW_PBF,),
}

STAGE_TARGETS = {
    "reviews": ROOT / "data" / "reports" / "yandex_coffee_moscow_orgs.csv",
    "osm": ROOT / "data" / "processed" / "cafes.gpkg",
    "map": ROOT / "data" / "reports" / "cafes_map.html",
    "geocode": ROOT / "data" / "reports" / "geocode_resolved.csv",
    "match": ROOT / "data" / "reports" / "osm_match.csv",
    "infra": ROOT / "data" / "processed" / "infra_housing.gpkg",
    "storage": ROOT / "data" / "reports" / "db_load_summary.csv",
    "grid": ROOT / "data" / "reports" / "analysis_grid.csv",
    "features": ROOT / "data" / "reports" / "analysis_features_summary.csv",
    "rq1": ROOT / "data" / "reports" / "analysis_rq1.csv",
    "rq2": ROOT / "data" / "reports" / "analysis_rq2.csv",
    "gate": ROOT / "data" / "reports" / "analysis_gate.csv",
    "model": ROOT / "data" / "reports" / "analysis_model.csv",
}

STAGE_ORDER = (
    "reviews",
    "osm",
    "map",
    "geocode",
    "match",
    "infra",
    "storage",
    "grid",
    "features",
    "rq1",
    "rq2",
    "gate",
    "model",
)


def _run_reviews() -> int:
    from source.yandex_success import main

    return main()


def _run_osm() -> int:
    from source.osm_cafes import main

    return main(["--step", "all"])


def _run_map() -> int:
    from source.osm_cafes import main

    return main(["--step", "map"])


def _run_geocode() -> int:
    from source.geocode import main

    return main([
        "--limit", "1674",
        "--out", "data/reports/geocode_full",
        "--retry",
    ])


def _run_match() -> int:
    from source.match_osm import main

    return main()


def _run_infra() -> int:
    from source.extract_infrastructure import main

    return main()


def _run_storage() -> int:
    from source.load_db import main

    # DSN из COFFEESPOT_DSN; --recreate задаётся при прямом запуске.
    return main([])


def _run_grid() -> int:
    from source.analysis_grid import main

    return main([])


def _run_features() -> int:
    from source.analysis_features import main

    return main([])


def _run_rq1() -> int:
    from source.analysis_rq1 import main

    return main([])


def _run_rq2() -> int:
    from source.analysis_rq2 import main

    return main([])


def _run_gate() -> int:
    from source.analysis_gate import main

    return main([])


def _run_model() -> int:
    from source.location_model import main

    return main([])


STAGE_ACTIONS: dict[str, Callable[[], int]] = {
    "reviews": _run_reviews,
    "osm": _run_osm,
    "map": _run_map,
    "geocode": _run_geocode,
    "match": _run_match,
    "infra": _run_infra,
    "storage": _run_storage,
    "grid": _run_grid,
    "features": _run_features,
    "rq1": _run_rq1,
    "rq2": _run_rq2,
    "gate": _run_gate,
    "model": _run_model,
}


def _check_inputs(name: str) -> None:
    missing = [path for path in STAGE_INPUTS.get(name, ()) if not path.exists()]
    if not missing:
        return
    names = ", ".join(path.relative_to(ROOT).as_posix() for path in missing)
    raise SystemExit(
        f"[{name}] нет входных файлов: {names}. "
        "Положите их в data/raw по таблице из README («Данные и лицензии»)."
    )


def run_stage(name: str, force: bool) -> int:
    target = STAGE_TARGETS[name]

    if target.exists() and not force:
        print(
            f"[{name}] пропущен: результат уже есть ({target.name}); "
            "--force для перезапуска"
        )
        return 0

    _check_inputs(name)
    print(f"[{name}] выполняется...")
    return STAGE_ACTIONS[name]()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Оркестратор этапов проекта coffeespot",
        epilog=(
            "Примеры: python main.py --stage all --force; "
            "python main.py --stage model --force"
        ),
    )
    parser.add_argument(
        "--stage",
        choices=(*STAGE_ORDER, "all"),
        help="какой этап выполнить",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="перезапустить этап, даже если результат уже существует",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="показать этапы и их файлы-маркеры",
    )
    args = parser.parse_args(argv)

    if args.list or not args.stage:
        print(f"{'этап':<10} файл-маркер")
        for name in STAGE_ORDER:
            target = STAGE_TARGETS[name]
            status = "готово" if target.exists() else "нет"
            print(f"{name:<10} {target.relative_to(ROOT)} ({status})")
        print()
        print("Все этапы:  python main.py --stage all --force")
        print("Один этап:  python main.py --stage <этап> [--force]")
        print("Входные данные: data/raw (README), DSN: .env или COFFEESPOT_DSN")
        return 0

    stages = STAGE_ORDER if args.stage == "all" else (args.stage,)
    for name in stages:
        code = run_stage(name, args.force)
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
