"""Историческая сверка пилотной выборки кофеен через Overpass API.

Отчёт: data/reports/overpass_history.csv|txt."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from .geocode import ensure_integer_osm_id
from .geocode_cache import GeocodeCache
from .nominatim_geocoder import NominatimGeocoder
from .overpass_history import (
    ALL_VERDICTS,
    HISTORICAL_DATE,
    OSM_ATTRIBUTION,
    SEARCH_RADIUS_M,
    VERDICT_AMBIGUOUS,
    VERDICT_CONFIRMED,
    VERDICT_NO_POSITION,
    VERDICT_NOT_IN_HISTORY,
    VERDICT_UNAVAILABLE,
    HistoricalOverpass,
    decide_verdict,
    evaluate_candidate,
)

ROOT = Path(__file__).resolve().parent.parent
PILOT_CSV = ROOT / "data" / "reports" / "geocode_pilot.csv"
REPORT_CSV = ROOT / "data" / "reports" / "overpass_history.csv"
REPORT_TXT = ROOT / "data" / "reports" / "overpass_history.txt"


def load_pilot() -> pd.DataFrame:
    frame = pd.read_csv(PILOT_CSV, encoding="utf-8-sig")
    return frame


def resolve_position(row: pd.Series, geocoder: NominatimGeocoder) -> tuple[float | None, float | None, str]:
    """Возвращает координаты (из пилота или кэша) и их источник."""
    lat = row.get("lat")
    lon = row.get("lon")

    if pd.notna(lat) and pd.notna(lon):
        return float(lat), float(lon), "геокодирование пилота"

    address = str(row.get("address") or "").strip()
    if not address or address.lower() == "nan":
        return None, None, "адрес отсутствует"

    result = geocoder.geocode(address)
    if result.lat is not None and result.lon is not None:
        return result.lat, result.lon, f"повторное геокодирование ({result.status})"

    return None, None, f"адрес не геокодируется ({result.status})"


def run_check() -> list[dict]:
    frame = load_pilot()

    print("ИСТОРИЧЕСКАЯ СВЕРКА ЧЕРЕЗ OVERPASS API")
    print("=" * 60)
    print(f"Организаций в выборке: {len(frame)}")
    print(f"Историческая дата: {HISTORICAL_DATE}")
    print(f"Радиус поиска: {SEARCH_RADIUS_M:.0f} м")
    print(f"Атрибуция: {OSM_ATTRIBUTION}")
    print()

    overpass = HistoricalOverpass()
    rows: list[dict] = []

    with GeocodeCache() as cache:
        geocoder = NominatimGeocoder(cache=cache)

        for index, row in frame.iterrows():
            name = str(row.get("name") or "")
            address = str(row.get("address") or "")

            lat, lon, position_source = resolve_position(row, geocoder)

            if lat is None or lon is None:
                print(f"[{index + 1}/{len(frame)}] {VERDICT_NO_POSITION:<16} {name[:30]}")
                rows.append({
                    "name": name,
                    "address": address,
                    "review_count": row.get("review_count", 0),
                    "geocode_status": row.get("status", ""),
                    "lat": None,
                    "lon": None,
                    "position_source": position_source,
                    "verdict": VERDICT_NO_POSITION,
                    "verdict_note": "координаты адреса не определены — "
                                    "это не признак закрытия заведения",
                    "osm_type": "",
                    "osm_id": None,
                    "osm_name": "",
                    "amenity": "",
                    "distance_m": None,
                    "name_similarity": None,
                    "candidates_nearby": 0,
                })
                continue

            ok, payload = overpass.fetch_nearby(lat, lon)

            if not ok:
                print(f"[{index + 1}/{len(frame)}] {VERDICT_UNAVAILABLE:<16} {name[:30]} ({payload})")
                rows.append({
                    "name": name,
                    "address": address,
                    "review_count": row.get("review_count", 0),
                    "geocode_status": row.get("status", ""),
                    "lat": lat,
                    "lon": lon,
                    "position_source": position_source,
                    "verdict": VERDICT_UNAVAILABLE,
                    "verdict_note": f"запрос не выполнен: {payload}",
                    "osm_type": "",
                    "osm_id": None,
                    "osm_name": "",
                    "amenity": "",
                    "distance_m": None,
                    "name_similarity": None,
                    "candidates_nearby": 0,
                })
                continue

            candidates = [
                evaluate_candidate(name, lat, lon, element) for element in payload
            ]

            verdict, note, best = decide_verdict(name, candidates)

            print(
                f"[{index + 1}/{len(frame)}] {verdict:<16} {name[:28]:<28} "
                f"рядом={len(candidates)}"
            )

            rows.append({
                "name": name,
                "address": address,
                "review_count": row.get("review_count", 0),
                "geocode_status": row.get("status", ""),
                "lat": lat,
                "lon": lon,
                "position_source": position_source,
                "verdict": verdict,
                "verdict_note": note,
                "osm_type": best["osm_type"] if best else "",
                "osm_id": best["osm_id"] if best else None,
                "osm_name": best["osm_name"] if best else "",
                "amenity": best["amenity"] if best else "",
                "distance_m": best["distance_m"] if best else None,
                "name_similarity": best["name_similarity"] if best else None,
                "candidates_nearby": len(candidates),
            })

    print()
    print(f"Запросов к Overpass: {overpass.request_count}")
    print(f"Неудачных попыток: {overpass.failures}")

    return rows

VERDICT_LABELS = {
    VERDICT_CONFIRMED: "подтверждённое историческое совпадение",
    VERDICT_AMBIGUOUS: "неоднозначное совпадение",
    VERDICT_NOT_IN_HISTORY: "объект не найден в историческом OSM",
    VERDICT_UNAVAILABLE: "запрос невозможен / данные недоступны",
    VERDICT_NO_POSITION: "положение адреса не определено",
}


def write_reports(rows: list[dict]) -> dict[str, int]:
    frame = ensure_integer_osm_id(pd.DataFrame(rows))
    frame.to_csv(REPORT_CSV, index=False, encoding="utf-8-sig")

    counts = frame["verdict"].value_counts().to_dict()
    total = len(frame)

    lines: list[str] = []
    lines.append("ИСТОРИЧЕСКАЯ СВЕРКА КОФЕЕН МОСКВЫ (Overpass API)")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"Историческая дата: {HISTORICAL_DATE}")
    lines.append(f"Радиус поиска: {SEARCH_RADIUS_M:.0f} м")
    lines.append(f"Организаций в выборке: {total}")
    lines.append(f"Атрибуция: {OSM_ATTRIBUTION}")
    lines.append("")
    lines.append("СТАТИСТИКА ПО ВЕРДИКТАМ")
    lines.append("-" * 60)

    for verdict, label in VERDICT_LABELS.items():
        count = int(counts.get(verdict, 0))
        share = (count / total * 100) if total else 0.0
        lines.append(f"{label:<48} {count:>4}  {share:>5.1f}%")

    lines.append("")
    lines.append("ПОДТВЕРЖДЁННЫЕ СОВПАДЕНИЯ")
    lines.append("-" * 60)
    confirmed = frame[frame["verdict"] == VERDICT_CONFIRMED]
    for _, row in confirmed.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(
            f"  OSM: {row['osm_type']}/{row['osm_id']} «{row['osm_name']}» "
            f"({row['amenity']}), {row['distance_m']} м"
        )
        lines.append(f"  совпадение названия: {row['name_similarity']}")
        lines.append("")
    if confirmed.empty:
        lines.append("нет")
        lines.append("")

    lines.append("НЕОДНОЗНАЧНЫЕ СОВПАДЕНИЯ")
    lines.append("-" * 60)
    ambiguous = frame[frame["verdict"] == VERDICT_AMBIGUOUS]
    for _, row in ambiguous.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(f"  причина: {row['verdict_note']}")
        if row.get("osm_name"):
            lines.append(f"  ближайший объект: «{row['osm_name']}»")
        lines.append("")
    if ambiguous.empty:
        lines.append("нет")
        lines.append("")

    lines.append("ОБЪЕКТЫ, НЕ НАЙДЕННЫЕ В ИСТОРИЧЕСКОМ OSM")
    lines.append("-" * 60)
    missing = frame[frame["verdict"] == VERDICT_NOT_IN_HISTORY]
    for _, row in missing.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(f"  рядом заведений: {row['candidates_nearby']}; {row['verdict_note']}")
        lines.append("")
    if missing.empty:
        lines.append("нет")
        lines.append("")

    lines.append("БЕЗ КООРДИНАТ (не признак закрытия)")
    lines.append("-" * 60)
    no_position = frame[frame["verdict"] == VERDICT_NO_POSITION]
    for _, row in no_position.iterrows():
        lines.append(f"{row['name']} — {row['address']}")
        lines.append(f"  причина: {row['position_source']}")
        lines.append("")
    if no_position.empty:
        lines.append("нет")
        lines.append("")

    lines.append("ОГРАНИЧЕНИЯ МЕТОДА")
    lines.append("-" * 60)
    for limitation in (
        "1. Запрос [date:...] возвращает только объекты, существующие в БД",
        "   на запрошенную дату; безвозвратно удалённые объекты восстановить",
        "   невозможно. Отсутствие объекта в истории НЕ доказывает, что",
        "   заведения не было: его могли просто не отрисовать в OSM.",
        "2. Редакторы OSM наносят POI с задержкой, поэтому даже при реальном",
        "   существовании кофейни её может не быть в OSM на дату.",
        "3. Координаты из Nominatim указывают на здание, а не на кофейню,",
        "   поэтому радиус 120 м может захватывать соседние заведения.",
        "4. Совпадение названий сравнивается по словам: переименования,",
        "   латиница/кириллица и опечатки снижают точность.",
        "5. Число организаций мало (пилотная выборка), статистика",
        "   ориентировочная и не переносится автоматически на всю базу.",
    ):
        lines.append(limitation)

    REPORT_TXT.write_text("\n".join(lines), encoding="utf-8")
    return {str(key): int(value) for key, value in counts.items()}


def main() -> int:
    rows = run_check()
    stats = write_reports(rows)

    print()
    print("=" * 60)
    print("ИТОГ ИСТОРИЧЕСКОЙ СВЕРКИ")
    print("=" * 60)
    print(f"Отчёт: {REPORT_CSV.relative_to(ROOT)}")
    print(f"Отчёт: {REPORT_TXT.relative_to(ROOT)}")
    for verdict in ALL_VERDICTS:
        print(f"  {verdict:<16} {stats.get(verdict, 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
