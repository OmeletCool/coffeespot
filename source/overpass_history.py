"""Исторические запросы к Overpass API (Attic Data) и оценка совпадений.

Радиус поиска — 120 м, пауза между запросами — 3 с."""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request

OVERPASS_ENDPOINT = "https://overpass-api.de/api/interpreter"

USER_AGENT = (
    "coffeespot-research/0.1 "
    "(student research project; Moscow coffee shop location analysis)"
)

HISTORICAL_DATE = "2023-07-31T00:00:00Z"

OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"

# Минимальная пауза между запросами к публичному Overpass.
MIN_INTERVAL_SECONDS = 3.0

# Радиус поиска вокруг адреса, метры.
SEARCH_RADIUS_M = 120.0

# Категории OSM, которые считаются «заведением, где подают кофе».
FOOD_AMENITY_VALUES = (
    "cafe",
    "restaurant",
    "fast_food",
    "coffee",
    "bakery",
    "ice_cream",
)

# Итоговые классы сверки.
VERDICT_CONFIRMED = "confirmed"
VERDICT_AMBIGUOUS = "ambiguous"
VERDICT_NOT_IN_HISTORY = "not_in_history"
VERDICT_UNAVAILABLE = "unavailable"
VERDICT_NO_POSITION = "no_position"

ALL_VERDICTS = (
    VERDICT_CONFIRMED,
    VERDICT_AMBIGUOUS,
    VERDICT_NOT_IN_HISTORY,
    VERDICT_UNAVAILABLE,
    VERDICT_NO_POSITION,
)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def _normalize(text: str) -> str:
    lowered = str(text or "").lower().replace("ё", "е")
    lowered = re.sub(r"[«»\"'`]", " ", lowered)
    lowered = re.sub(r"[^а-яa-z0-9\s]", " ", lowered)
    return re.sub(r"\s+", " ", lowered).strip()


def name_similarity(left: str, right: str) -> tuple[float, str]:
    """Сходство названий 0..1 по общим значимым словам."""
    left_norm = _normalize(left)
    right_norm = _normalize(right)

    if not left_norm:
        return 0.0, "нет названия у организации"
    if not right_norm:
        return 0.0, "нет названия у объекта OSM"

    if left_norm == right_norm:
        return 1.0, "точное совпадение"

    if left_norm in right_norm or right_norm in left_norm:
        return 0.9, "вхождение названия"

    left_words = {word for word in left_norm.split() if len(word) > 2}
    right_words = {word for word in right_norm.split() if len(word) > 2}

    if not left_words or not right_words:
        return 0.0, "названия короче порога"

    common = left_words & right_words
    if not common:
        return 0.0, "нет общих слов"

    ratio = len(common) / max(len(left_words), len(right_words))
    return round(ratio, 4), f"общие слова: {', '.join(sorted(common))}"


class HistoricalOverpass:
    """Точечные исторические запросы к Overpass API."""

    def __init__(
        self,
        endpoint: str = OVERPASS_ENDPOINT,
        date: str = HISTORICAL_DATE,
        interval: float = MIN_INTERVAL_SECONDS,
        timeout: float = 90.0,
    ) -> None:
        self.endpoint = endpoint
        self.date = date
        self.interval = max(interval, MIN_INTERVAL_SECONDS)
        self.timeout = timeout
        self._last_request_at: float | None = None
        self.request_count = 0
        self.failures = 0

    @property
    def source_license(self) -> str:
        return OSM_ATTRIBUTION

    def _throttle(self) -> None:
        if self._last_request_at is None:
            return
        remaining = self.interval - (time.monotonic() - self._last_request_at)
        if remaining > 0:
            time.sleep(remaining)

    def _call(self, body: str, retries: int = 2) -> tuple[bool, list | str]:
        data = urllib.parse.urlencode({"data": body}).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint,
            data=data,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )

        last_error = "неизвестная ошибка"

        for attempt in range(retries + 1):
            self._throttle()
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    text = response.read().decode("utf-8", errors="replace")
                self._last_request_at = time.monotonic()
                self.request_count += 1

                if text.lstrip().startswith(("{", "[")):
                    payload = json.loads(text)
                    return True, payload.get("elements", [])

                self.failures += 1
                last_error = "сервер вернул не JSON (вероятно, перегрузка)"
            except urllib.error.HTTPError as error:
                self._last_request_at = time.monotonic()
                self.request_count += 1
                self.failures += 1
                last_error = f"HTTP {error.code}"
            except Exception as error:
                self._last_request_at = time.monotonic()
                self.request_count += 1
                self.failures += 1
                last_error = f"{type(error).__name__}"

            # Экспоненциальная пауза перед повтором.
            time.sleep(self.interval * (2 ** attempt))

        return False, last_error

    def fetch_nearby(
        self,
        lat: float,
        lon: float,
        radius_m: float = SEARCH_RADIUS_M,
    ) -> tuple[bool, list | str]:
        d_lat = radius_m / 111320.0
        d_lon = radius_m / (111320.0 * max(math.cos(math.radians(lat)), 0.1))

        south = lat - d_lat
        north = lat + d_lat
        west = lon - d_lon
        east = lon + d_lon

        amenity_filter = "|".join(FOOD_AMENITY_VALUES)

        body = (
            f'[out:json][timeout:60][date:"{self.date}"];\n'
            "(\n"
            f'  nwr["amenity"~"^({amenity_filter})$"]'
            f"({south:.7f},{west:.7f},{north:.7f},{east:.7f});\n"
            f'  nwr["shop"="coffee"]({south:.7f},{west:.7f},{north:.7f},{east:.7f});\n'
            ");\n"
            "out center tags;\n"
        )

        return self._call(body)


def evaluate_candidate(
    org_name: str,
    lat: float,
    lon: float,
    element: dict,
) -> dict:
    """Оценивает объект OSM как кандидата на совпадение."""
    tags = element.get("tags", {}) or {}
    osm_name = str(tags.get("name") or tags.get("name:ru") or "")

    centre = element.get("center") or {}
    candidate_lat = element.get("lat", centre.get("lat"))
    candidate_lon = element.get("lon", centre.get("lon"))

    distance = None
    if candidate_lat is not None and candidate_lon is not None:
        distance = round(
            haversine_m(lat, lon, float(candidate_lat), float(candidate_lon)), 1
        )

    similarity, name_note = name_similarity(org_name, osm_name)

    amenity = str(tags.get("amenity") or tags.get("shop") or "")
    category_ok = amenity in FOOD_AMENITY_VALUES or amenity == "coffee"

    return {
        "osm_type": element.get("type", ""),
        "osm_id": element.get("id"),
        "osm_name": osm_name,
        "amenity": amenity,
        "distance_m": distance,
        "name_similarity": similarity,
        "name_note": name_note,
        "category_ok": category_ok,
        "tags_subset": {
            key: tags[key]
            for key in ("name", "amenity", "shop", "cuisine", "brand", "opening_hours")
            if key in tags
        },
    }


def decide_verdict(org_name: str, candidates: list[dict]) -> tuple[str, str, dict | None]:
    """Возвращает (вердикт, пояснение, лучший кандидат)."""
    if not candidates:
        return VERDICT_NOT_IN_HISTORY, "заведений рядом на дату нет", None

    best = max(candidates, key=lambda item: item["name_similarity"])
    similarity = best["name_similarity"]
    distance = best["distance_m"]

    if similarity >= 0.85 and distance is not None and distance <= 80.0:
        return (
            VERDICT_CONFIRMED,
            f"название совпадает ({similarity:.2f}), {distance:.0f} м",
            best,
        )

    if similarity >= 0.4:
        return (
            VERDICT_AMBIGUOUS,
            f"частичное совпадение названия ({similarity:.2f}), {distance} м",
            best,
        )

    if best["category_ok"] and distance is not None and distance <= 40.0:
        return (
            VERDICT_AMBIGUOUS,
            f"категория совпадает, но название иное ({best['osm_name'] or '—'}), {distance:.0f} м",
            best,
        )

    return (
        VERDICT_NOT_IN_HISTORY,
        f"рядом {len(candidates)} заведений, но ни одно не совпадает по названию",
        best,
    )
