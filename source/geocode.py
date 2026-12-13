"""Геокодирование адресов кофеен: пилотный прогон и повторный проход.

Первый проход геокодирует выборку организаций через Nominatim
(не более 1 запроса в секунду, кэш возобновляемый). Второй проход
повторяет запросы для адресов со статусом not_found, предварительно
убирая служебные части строения/корпуса, и собирает итоговый файл
координат для сопоставления с OSM.

Файлы:
    data/processed/geocoding.sqlite     — кэш запросов (SQLite)
    data/reports/geocode_pilot.csv|txt  — результаты пилотного прогона
    data/reports/geocode_full.csv       — полный прогон (--out)
    data/reports/geocode_retry.csv|txt  — результаты повторного прохода
    data/reports/geocode_resolved.csv   — итоговые координаты

Атрибуция: данные OpenStreetMap, © OpenStreetMap contributors, ODbL 1.0.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pandas as pd

from .geocode_cache import (
    OSM_ATTRIBUTION,
    STATUS_AMBIGUOUS,
    STATUS_ERROR,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_OUT_OF_BOUNDS,
    STATUS_SKIPPED,
    GeocodeCache,
)
from .moscow_bounds import find_boundary_file, load_boundary
from .nominatim_geocoder import (
    MIN_INTERVAL_SECONDS,
    USER_AGENT,
    NominatimGeocoder,
)


ROOT = Path(__file__).resolve().parent.parent
ORG_FILE = ROOT / "data" / "reports" / "yandex_coffee_moscow_orgs.csv"
DEFAULT_REPORT_PREFIX = ROOT / "data" / "reports" / "geocode_pilot"
FULL_CSV = ROOT / "data" / "reports" / "geocode_full.csv"
RETRY_CSV = ROOT / "data" / "reports" / "geocode_retry.csv"
RETRY_TXT = ROOT / "data" / "reports" / "geocode_retry.txt"
RESOLVED_CSV = ROOT / "data" / "reports" / "geocode_resolved.csv"

DEFAULT_LIMIT = 25

# Статусы, при которых координаты можно использовать для сопоставления.
USABLE_STATUSES = (STATUS_OK, STATUS_AMBIGUOUS)

# Служебные части адреса, которые часто ломают поиск дома.
BUILDING_PART_PATTERN = re.compile(
    r"^(?:стр\.?|строение|корп\.?|корпус|вл\.?|владение|лит\.?|литера)\s*\d+[а-я]?$",
    re.IGNORECASE,
)
TRAILING_BUILDING_PATTERN = re.compile(
    r"(?:\s*(?:стр\.?|строение|корп\.?|корпус)\s*\d+[а-я]?"
    r"|(?<=\d)\s*с\d+[а-я]?)\s*$",
    re.IGNORECASE,
)
def resolve_report_paths(prefix: str | None) -> tuple[Path, Path]:
    """Возвращает пути CSV и TXT отчётов по базовому имени.

    Args:
        prefix: Базовое имя без расширения (абсолютное или относительно
            корня проекта). Если не задано, используется пилотный отчёт.

    Returns:
        Кортеж (путь_csv, путь_txt). Каталог создаётся при необходимости.
    """
    if not prefix:
        return (
            DEFAULT_REPORT_PREFIX.with_suffix(".csv"),
            DEFAULT_REPORT_PREFIX.with_suffix(".txt"),
        )

    base = Path(prefix)
    if not base.is_absolute():
        base = ROOT / base
    if base.suffix in (".csv", ".txt"):
        base = base.with_suffix("")

    base.parent.mkdir(parents=True, exist_ok=True)
    return base.with_suffix(".csv"), base.with_suffix(".txt")


def load_sample(limit: int, offset: int = 0) -> pd.DataFrame:
    """Читает организации и формирует выборку для геокодирования.

    Выборка не случайна: она берёт организации с наибольшим числом
    отзывов, потому что для них метрика популярности наиболее
    содержательна, а проверка адреса — наиболее важна.

    Args:
        limit: Сколько организаций обработать.
        offset: Сколько организаций пропустить в начале сортировки.
    """
    orgs = pd.read_csv(ORG_FILE, encoding="utf-8-sig")
    orgs = orgs.sort_values("review_count", ascending=False)
    return orgs.iloc[offset:offset + limit].reset_index(drop=True)


def build_query(row: pd.Series) -> tuple[str, str]:
    """Формирует поисковый запрос и пояснение.

    Nominatim ищет адреса, а не организации. Если поставить название
    кофейни в начало строки, поиск почти всегда возвращает пустой
    результат: POI с таким названием в OSM обычно не обозначен.
    Поэтому запрос строится ТОЛЬКО по адресу, а название сохраняется
    отдельно и используется для верификации результата.

    Returns:
        Кортеж (запрос, причина пропуска или пустая строка).
    """
    address = str(row.get("address") or "").strip()

    if not address or address.lower() == "nan":
        return "", "пустой адрес"

    return address, ""


def _normalize(text: str) -> str:
    """Приводит текст к нижнему регистру без ё."""
    return str(text or "").lower().replace("ё", "е")


def name_matches(name: str, display_name: str) -> tuple[bool, str]:
    """Проверяет, встречается ли название организации в ответе геокодера.

    Nominatim для адресных объектов возвращает поле name пустым,
    поэтому совпадение названия — приятный бонус, а не критерий.
    """
    clean_name = _normalize(name).strip()
    if not clean_name or clean_name == "nan":
        return False, "название отсутствует"

    shown = _normalize(display_name)

    if clean_name in shown:
        return True, "название найдено в ответе"

    # Сравниваем по значимым словам названия длиннее трёх символов.
    words = [word for word in clean_name.split() if len(word) > 3]
    if not words:
        return False, "название короче порога сравнения"

    hits = sum(1 for word in words if word in shown)
    ratio = hits / len(words)

    if ratio >= 0.6:
        return True, f"частичное совпадение названия ({ratio:.0%})"

    return False, f"название не подтверждено ({ratio:.0%})"
def run_pilot(limit: int, offset: int = 0) -> list[dict]:
    """Выполняет геокодирование выборки и возвращает строки отчёта."""
    sample = load_sample(limit, offset)
    boundary = load_boundary()

    boundary_note = (
        "файл границы найден"
        if find_boundary_file() is not None
        else "файл границы отсутствует, только рамка"
    )

    print(f"Выборка: {len(sample)} организаций")
    print(f"Интервал между запросами: {MIN_INTERVAL_SECONDS} сек")
    print(f"User-Agent: {USER_AGENT}")
    print(f"Проверка границ: {boundary_note}")
    print(f"Атрибуция: {OSM_ATTRIBUTION}")
    print()

    rows: list[dict] = []

    with GeocodeCache() as cache:
        geocoder = NominatimGeocoder(cache=cache)

        for index, row in sample.iterrows():
            query, skip_reason = build_query(row)

            if skip_reason:
                print(f"[{index + 1}/{len(sample)}] ПРОПУСК: {skip_reason}")
                rows.append({
                    "name": row.get("name_ru", ""),
                    "address": row.get("address", ""),
                    "review_count": row.get("review_count", 0),
                    "mean_rating": row.get("mean_rating", None),
                    "query": "",
                    "status": STATUS_SKIPPED,
                    "lat": None,
                    "lon": None,
                    "osm_type": "",
                    "osm_id": None,
                    "display_name": "",
                    "quality_score": 0.0,
                    "quality_note": skip_reason,
                    "name_confirmed": False,
                    "name_note": "запрос не выполнялся",
                    "candidates_count": 0,
                    "source_license": "",
                })
                continue

            result = geocoder.geocode(query, boundary=boundary)

            name_ok, name_note = name_matches(
                row.get("name_ru", ""), result.display_name
            )

            print(
                f"[{index + 1}/{len(sample)}] {result.status:<14} "
                f"score={result.quality_score:.2f} name={'+' if name_ok else '-'} "
                f"{str(row.get('name_ru', ''))[:28]}"
            )

            rows.append({
                "name": row.get("name_ru", ""),
                "address": row.get("address", ""),
                "review_count": row.get("review_count", 0),
                "mean_rating": row.get("mean_rating", None),
                "query": result.query,
                "status": result.status,
                "lat": result.lat,
                "lon": result.lon,
                "osm_type": result.osm_type,
                "osm_id": result.osm_id,
                "display_name": result.display_name,
                "quality_score": result.quality_score,
                "quality_note": result.quality_note,
                "name_confirmed": name_ok,
                "name_note": name_note,
                "candidates_count": result.candidates_count,
                "source_license": result.source_license,
            })

        stats = cache.count_by_status(geocoder.geocoder_id)
        cache_size = len(cache)

    print()
    print(f"Сетевых запросов: {geocoder.request_count}")
    print(f"Попаданий в кэш: {geocoder.cache_hits}")
    print(f"Записей в кэше: {cache_size}")
    print(f"Статусы в кэше: {stats}")

    return rows
def write_reports(
    rows: list[dict],
    report_csv: Path,
    report_txt: Path,
) -> dict[str, int]:
    """Сохраняет CSV и текстовый отчёт, возвращает статистику по статусам."""
    frame = pd.DataFrame(rows)
    frame.to_csv(report_csv, index=False, encoding="utf-8-sig")

    stats = frame["status"].value_counts().to_dict()
    total = len(frame)

    lines: list[str] = []
    lines.append("ПИЛОТ ГЕОКОДИРОВАНИЯ КОФЕЕН МОСКВЫ")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"Обработано организаций: {total}")
    lines.append(f"Интервал между запросами: {MIN_INTERVAL_SECONDS} сек")
    lines.append(f"User-Agent: {USER_AGENT}")
    lines.append(f"Атрибуция координат: {OSM_ATTRIBUTION}")
    lines.append("")
    lines.append("СТАТИСТИКА ПО СТАТУСАМ")
    lines.append("-" * 60)

    labels = {
        STATUS_OK: "успешно (ok)",
        STATUS_AMBIGUOUS: "неоднозначно (ambiguous)",
        STATUS_NOT_FOUND: "не найдено (not_found)",
        STATUS_OUT_OF_BOUNDS: "вне границ Москвы (out_of_bounds)",
        STATUS_ERROR: "ошибка (error)",
        STATUS_SKIPPED: "пропущено (skipped)",
    }

    for status, label in labels.items():
        count = int(stats.get(status, 0))
        share = (count / total * 100) if total else 0.0
        lines.append(f"{label:<40} {count:>4}  {share:>5.1f}%")

    confirmed = int(frame["name_confirmed"].sum()) if "name_confirmed" in frame else 0
    lines.append("")
    lines.append(f"Название подтверждено в ответе: {confirmed} из {total}")
    lines.append(
        "Пояснение: Nominatim ищет адреса, поэтому для домов поле name "
        "обычно пустое и совпадение названия — скорее исключение."
    )

    lines.append("")
    lines.append("ПРИМЕРЫ УСПЕШНЫХ СОВПАДЕНИЙ")
    lines.append("-" * 60)

    ok_rows = frame[frame["status"] == STATUS_OK].head(8)
    for _, row in ok_rows.iterrows():
        lines.append(f"Организация: {row['name']}")
        lines.append(f"  запрос:   {row['query']}")
        lines.append(f"  найдено:  {row['display_name']}")
        lines.append(f"  координаты: {row['lat']}, {row['lon']}")
        lines.append(f"  OSM:      {row['osm_type']}/{row['osm_id']}")
        lines.append(f"  качество: {row['quality_score']} ({row['quality_note']})")
        lines.append("")

    problem_rows = frame[frame["status"] != STATUS_OK].head(10)
    if not problem_rows.empty:
        lines.append("ПРОБЛЕМНЫЕ И НЕОДНОЗНАЧНЫЕ СЛУЧАИ")
        lines.append("-" * 60)
        for _, row in problem_rows.iterrows():
            lines.append(f"[{row['status']}] {row['name']}")
            lines.append(f"  запрос:  {row['query']}")
            lines.append(f"  найдено: {row['display_name'] or '—'}")
            lines.append(f"  заметка: {row['quality_note']}")
            lines.append("")

    report_txt.write_text("\n".join(lines), encoding="utf-8")
    return {str(k): int(v) for k, v in stats.items()}
def _text(value: object) -> str:
    """Приводит значение поля к строке без NaN."""
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def simplify_address(address: object) -> str:
    """Убирает из адреса служебные части строения/корпуса.

    Примеры:
        «Москва, Лубянский проезд, 7, стр. 1» → «Москва, Лубянский проезд, 7»
        «Москва, Ленинградский проспект, 37А, корп. 14, стр. 6» →
        «Москва, Ленинградский проспект, 37А»
        «Москва, улица Большая Дмитровка, 7/5с6» →
        «Москва, улица Большая Дмитровка, 7/5»
    """
    source = _text(address)
    if not source:
        return ""

    parts: list[str] = []
    for raw_part in source.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if BUILDING_PART_PATTERN.match(part):
            continue

        cleaned = TRAILING_BUILDING_PATTERN.sub("", part).strip()
        if cleaned:
            parts.append(cleaned)

    return ", ".join(parts)


def org_key(name: object, address: object) -> str:
    """Нормализованный ключ организации, как в yandex_success.py."""
    normalized_name = _text(name).lower().replace("ё", "е")
    normalized_address = _text(address).lower().replace("ё", "е")
    return f"{normalized_name} | {normalized_address}"


def load_full_report() -> pd.DataFrame:
    """Читает отчёт полного геокодирования."""
    if not FULL_CSV.exists():
        raise FileNotFoundError(
            f"Нет отчёта полного геокодирования: {FULL_CSV}. "
            "Сначала выполните: python -m source.geocode --limit 1674 "
            "--out data/reports/geocode_full"
        )
    return pd.read_csv(FULL_CSV, encoding="utf-8-sig")
def run_retry(frame: pd.DataFrame) -> tuple[list[dict], dict[int, dict]]:
    """Повторно геокодирует адреса со статусом not_found.

    Returns:
        Кортеж (строки отчёта, результаты по индексам исходной таблицы).
    """
    retried = frame[frame["status"] == STATUS_NOT_FOUND]

    print("ПОВТОРНЫЙ ПРОХОД ГЕОКОДИРОВАНИЯ")
    print("=" * 60)
    print(f"Организаций в отчёте: {len(frame)}")
    print(f"Со статусом not_found: {len(retried)}")
    print(f"Интервал между запросами: {MIN_INTERVAL_SECONDS} сек")
    print(f"User-Agent: {USER_AGENT}")
    print(f"Атрибуция: {OSM_ATTRIBUTION}")
    print()

    boundary = load_boundary()
    rows: list[dict] = []
    results: dict[int, dict] = {}

    with GeocodeCache() as cache:
        geocoder = NominatimGeocoder(cache=cache)

        for position, (index, row) in enumerate(retried.iterrows(), start=1):
            original = _text(row.get("address"))
            query = simplify_address(original)

            if not query:
                print(f"[{position}/{len(retried)}] ПРОПУСК: пустой адрес")
                record = {
                    "status": STATUS_SKIPPED,
                    "quality_note": "пустой адрес",
                }
                results[index] = _empty_result(record, query)
                rows.append(_retry_row(row, query, results[index]))
                continue

            if query == original:
                print(f"[{position}/{len(retried)}] БЕЗ УПРОЩЕНИЯ: {original[:50]}")
                record = {
                    "status": STATUS_SKIPPED,
                    "quality_note": "упрощение не изменило адрес",
                }
                results[index] = _empty_result(record, query)
                rows.append(_retry_row(row, query, results[index]))
                continue

            result = geocoder.geocode(query, boundary=boundary)
            print(
                f"[{position}/{len(retried)}] {result.status:<14} "
                f"score={result.quality_score:.2f} {original[:50]}"
            )
            results[index] = result.__dict__ if hasattr(result, "__dict__") else result
            rows.append(_retry_row(row, query, results[index]))

        print()
        print(f"Сетевых запросов: {geocoder.request_count}")
        print(f"Попаданий в кэш: {geocoder.cache_hits}")
        print(f"Записей в кэше всего: {len(cache)}")

    return rows, results


def _empty_result(record: dict, query: str) -> dict:
    """Формирует словарь результата для пропущенного адреса."""
    return {
        "query": query,
        "status": record.get("status", STATUS_SKIPPED),
        "lat": None,
        "lon": None,
        "display_name": "",
        "osm_type": "",
        "osm_id": None,
        "quality_score": 0.0,
        "quality_note": record.get("quality_note", ""),
        "candidates_count": 0,
    }


def _retry_row(row: pd.Series, query: str, result: object) -> dict:
    """Собирает строку отчёта повторного прохода."""
    data = result if isinstance(result, dict) else getattr(result, "__dict__", {})
    return {
        "name": row.get("name"),
        "address": row.get("address"),
        "review_count": row.get("review_count", 0),
        "original_status": row.get("status"),
        "retry_query": query,
        "status": data.get("status", ""),
        "lat": data.get("lat"),
        "lon": data.get("lon"),
        "display_name": data.get("display_name", ""),
        "osm_type": data.get("osm_type", ""),
        "osm_id": data.get("osm_id"),
        "quality_score": data.get("quality_score", 0.0),
        "quality_note": data.get("quality_note", ""),
        "candidates_count": data.get("candidates_count", 0),
    }


def _coords(lat: object, lon: object) -> tuple[float | None, float | None]:
    """Возвращает координаты, если оба значения заданы."""
    if lat is None or lon is None or pd.isna(lat) or pd.isna(lon):
        return None, None
    return float(lat), float(lon)
def build_resolved(frame: pd.DataFrame, results: dict[int, dict]) -> pd.DataFrame:
    """Объединяет первый и повторный проход в итоговые координаты.

    Координаты первого прохода используются только для статусов ok и
    ambiguous. Координаты со статусом out_of_bounds не принимаются:
    это точка вне Москвы. Приоритет у первого прохода; повторный
    проход применяется, когда первого результата нет.
    """
    rows: list[dict] = []

    for index, row in frame.iterrows():
        base_status = _text(row.get("status"))
        base_lat, base_lon = _coords(row.get("lat"), row.get("lon"))

        lat = lon = None
        coord_source = ""
        final_status = base_status
        display_name = _text(row.get("display_name"))
        osm_type = _text(row.get("osm_type"))
        osm_id = row.get("osm_id")
        quality_score = row.get("quality_score")
        quality_note = _text(row.get("quality_note"))
        candidates_count = row.get("candidates_count", 0)

        if base_status in USABLE_STATUSES and base_lat is not None:
            lat, lon = base_lat, base_lon
            coord_source = "base"

        retry = results.get(index)
        retry_status = _text(retry.get("status")) if retry else ""
        retry_lat, retry_lon = _coords(
            retry.get("lat") if retry else None,
            retry.get("lon") if retry else None,
        )

        if lat is None and retry_status in USABLE_STATUSES and retry_lat is not None:
            lat, lon = retry_lat, retry_lon
            coord_source = "retry"
            final_status = retry_status
            display_name = _text(retry.get("display_name"))
            osm_type = _text(retry.get("osm_type"))
            osm_id = retry.get("osm_id")
            quality_score = retry.get("quality_score")
            quality_note = _text(retry.get("quality_note"))
            candidates_count = retry.get("candidates_count", 0)

        if lat is None and retry:
            final_status = retry_status or base_status

        rows.append({
            "org_key": org_key(row.get("name"), row.get("address")),
            "name": row.get("name"),
            "address": row.get("address"),
            "review_count": row.get("review_count", 0),
            "mean_rating": row.get("mean_rating"),
            "base_status": base_status,
            "base_lat": base_lat,
            "base_lon": base_lon,
            "retry_query": retry.get("query", "") if retry else "",
            "retry_status": retry_status,
            "final_status": final_status,
            "coord_source": coord_source,
            "lat": lat,
            "lon": lon,
            "display_name": display_name,
            "osm_type": osm_type,
            "osm_id": osm_id,
            "quality_score": quality_score,
            "quality_note": quality_note,
            "candidates_count": candidates_count,
        })

    return pd.DataFrame(rows)
def write_text_report(
    retry_rows: list[dict],
    resolved: pd.DataFrame,
    stats: dict[str, int],
) -> None:
    """Сохраняет текстовый отчёт повторного прохода."""
    retry_frame = pd.DataFrame(retry_rows)
    total = len(resolved)
    with_coords = int(resolved["lat"].notna().sum())
    from_retry = int((resolved["coord_source"] == "retry").sum())
    from_base = int((resolved["coord_source"] == "base").sum())
    without = total - with_coords

    lines: list[str] = []
    lines.append("ПОВТОРНЫЙ ПРОХОД ГЕОКОДИРОВАНИЯ")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"Организаций всего: {total}")
    lines.append(f"Со статусом not_found после первого прохода: {len(retry_frame)}")
    lines.append(f"Интервал между запросами: {MIN_INTERVAL_SECONDS} сек")
    lines.append(f"User-Agent: {USER_AGENT}")
    lines.append(f"Атрибуция координат: {OSM_ATTRIBUTION}")
    lines.append("")
    lines.append("ИТОГИ ПОВТОРНОГО ПРОХОДА")
    lines.append("-" * 60)
    if not retry_frame.empty:
        for status, count in retry_frame["status"].value_counts().items():
            share = count / len(retry_frame) * 100
            lines.append(f"{status:<16} {int(count):>4}  {share:>5.1f}%")
    lines.append("")
    lines.append("ИТОГОВОЕ ПОКРЫТИЕ КООРДИНАТАМИ")
    lines.append("-" * 60)
    lines.append(f"Координаты первого прохода: {from_base}")
    lines.append(f"Координаты повторного прохода: {from_retry}")
    lines.append(f"Всего с координатами: {with_coords} ({with_coords / total * 100:.1f}%)")
    lines.append(f"Без координат: {without} ({without / total * 100:.1f}%)")
    lines.append("")
    lines.append("СТАТИСТИКА")
    lines.append("-" * 60)
    for key, value in stats.items():
        lines.append(f"{key:<32} {value}")
    lines.append("")
    lines.append("ПРИМЕРЫ УСПЕШНОГО ПОВТОРНОГО ПРОХОДА")
    lines.append("-" * 60)

    resolved_retry = resolved[resolved["coord_source"] == "retry"].head(10)
    for _, row in resolved_retry.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(f"  упрощённый запрос: {row['retry_query']}")
        lines.append(f"  найдено: {row['display_name']}")
        lines.append(f"  координаты: {row['lat']}, {row['lon']}")
        lines.append(f"  OSM: {row['osm_type']}/{row['osm_id']}")
        lines.append("")
    if resolved_retry.empty:
        lines.append("нет")
        lines.append("")

    lines.append("АДРЕСА, КОТОРЫЕ НЕ УДАЛОСЬ РАЗРЕШИТЬ")
    lines.append("-" * 60)
    failed = resolved[resolved["lat"].isna()].head(15)
    for _, row in failed.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(f"  статус: {row['final_status']}; {row['quality_note']}")
        lines.append("")
    if failed.empty:
        lines.append("нет")
        lines.append("")

    RETRY_TXT.write_text("\n".join(lines), encoding="utf-8")
def main(argv: list[str] | None = None) -> int:
    """CLI: первый проход, при необходимости — повторный и resolved."""
    parser = argparse.ArgumentParser(description="Геокодирование кофеен Москвы")
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"сколько организаций обработать (по умолчанию {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--offset",
        type=int,
        default=0,
        help="сколько организаций пропустить в начале сортировки",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="базовое имя отчётов первого прохода (без расширения)",
    )
    parser.add_argument(
        "--retry",
        action="store_true",
        help="после первого прохода выполнить повторный и собрать resolved",
    )
    parser.add_argument(
        "--retry-only",
        action="store_true",
        help="только повторный проход по data/reports/geocode_full.csv",
    )
    args = parser.parse_args(argv)

    if args.retry_only:
        frame = load_full_report()
    else:
        report_csv, report_txt = resolve_report_paths(args.out)
        rows = run_pilot(args.limit, args.offset)
        stats = write_reports(rows, report_csv, report_txt)

        print()
        print("=" * 60)
        print("ИТОГ ГЕОКОДИРОВАНИЯ")
        print("=" * 60)
        print(
            f"Организаций обработано: {len(rows)} "
            f"(offset={args.offset}, limit={args.limit})"
        )
        print(f"Отчёт: {report_csv}")
        print(f"Отчёт: {report_txt}")
        print(f"Статистика: {stats}")

        frame = pd.read_csv(report_csv, encoding="utf-8-sig")

    if not (args.retry or args.retry_only):
        return 0

    retry_rows, results = run_retry(frame)
    retry_stats = (
        pd.DataFrame(retry_rows)["status"].value_counts().to_dict()
        if retry_rows
        else {}
    )

    pd.DataFrame(retry_rows).to_csv(RETRY_CSV, index=False, encoding="utf-8-sig")
    resolved = build_resolved(frame, results)
    resolved.to_csv(RESOLVED_CSV, index=False, encoding="utf-8-sig")
    write_text_report(
        retry_rows, resolved, {str(k): int(v) for k, v in retry_stats.items()}
    )

    print()
    print("=" * 60)
    print("ИТОГ ПОВТОРНОГО ПРОХОДА")
    print("=" * 60)
    print(f"Отчёт: {RETRY_CSV}")
    print(f"Отчёт: {RETRY_TXT}")
    print(f"Итоговые координаты: {RESOLVED_CSV}")
    print(f"Статистика повтора: {retry_stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
