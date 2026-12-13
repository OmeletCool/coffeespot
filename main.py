"""Оркестратор этапов проекта coffeespot.

Запускает этапы пайплайна по имени. Этапы, результаты которых уже
зафиксированы в репозитории, по умолчанию пропускаются, чтобы не
обращаться повторно к внешним сервисам (Nominatim, Overpass) и не
пересчитывать тяжёлые выгрузки. Флаг --force перезапускает этап.

Примеры:
    python main.py --list
    python main.py --stage all
    python main.py --stage map --force
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Callable


ROOT = Path(__file__).resolve().parent

# Этап -> файл-маркер: если он существует, результат этапа уже получен
# и этап можно пропустить.
STAGE_TARGETS = {
    "reviews": ROOT / "data" / "reports" / "yandex_coffee_moscow_orgs.csv",
    "osm": ROOT / "data" / "processed" / "cafes.gpkg",
    "map": ROOT / "data" / "reports" / "cafes_map.html",
    "geocode": ROOT / "data" / "reports" / "geocode_resolved.csv",
    "match": ROOT / "data" / "reports" / "osm_match.csv",
    "history": ROOT / "data" / "reports" / "overpass_history.csv",
    "infra": ROOT / "data" / "processed" / "infra_housing.gpkg",
}

# Порядок полного прогона: каждый этап зависит от предыдущих.
STAGE_ORDER = ("reviews", "osm", "map", "geocode", "match", "history", "infra")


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


def _run_history() -> int:
    from source.overpass_history_check import main

    return main()


def _run_infra() -> int:
    from source.extract_infrastructure import main

    return main()


STAGE_ACTIONS: dict[str, Callable[[], int]] = {
    "reviews": _run_reviews,
    "osm": _run_osm,
    "map": _run_map,
    "geocode": _run_geocode,
    "match": _run_match,
    "history": _run_history,
    "infra": _run_infra,
}


def run_stage(name: str, force: bool) -> int:
    """Выполняет этап, если его результат отсутствует или задан --force."""
    target = STAGE_TARGETS[name]

    if target.exists() and not force:
        print(
            f"[{name}] пропущен: результат уже есть ({target.name}); "
            "--force для перезапуска"
        )
        return 0

    print(f"[{name}] выполняется...")
    return STAGE_ACTIONS[name]()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Оркестратор этапов проекта coffeespot"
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
        return 0

    stages = STAGE_ORDER if args.stage == "all" else (args.stage,)
    for name in stages:
        code = run_stage(name, args.force)
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
