"""Клиент Nominatim (OpenStreetMap): поиск адреса и оценка кандидатов.

Лимит — 1 запрос/с, обязательный User-Agent, атрибуция ODbL 1.0."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .geocode_cache import (
    STATUS_AMBIGUOUS,
    STATUS_ERROR,
    STATUS_NOT_FOUND,
    STATUS_OK,
    STATUS_OUT_OF_BOUNDS,
    STATUS_SKIPPED,
    GeocodeCache,
    GeocodeResult,
    OSM_ATTRIBUTION,
    utc_now_iso,
)
from .moscow_bounds import in_moscow_boundary

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

GEOCODER_ID = "nominatim"

MIN_INTERVAL_SECONDS = 1.0

USER_AGENT = (
    "coffeespot-research/0.1 "
    "(student research project; Moscow coffee shop location analysis; "
    "contact: local-project-maintainer)"
)

# Адресные типы OSM (дом), не площадные.
ADDRESS_LIKE_TYPES = ("house", "yes", "building")

# Порог статуса ambiguous.
AMBIGUOUS_SCORE = 0.55

DEFAULT_VIEWBOX = "36.80,56.03,37.97,55.14"


class NominatimGeocoder:
    """Геокодер адресов через Nominatim с кэшем и троттлингом."""

    def __init__(
        self,
        cache: GeocodeCache | None = None,
        interval: float = MIN_INTERVAL_SECONDS,
        timeout: float = 20.0,
        user_agent: str = USER_AGENT,
        autosave: bool = True,
    ) -> None:
        self.cache = cache if cache is not None else GeocodeCache()
        self.interval = max(interval, MIN_INTERVAL_SECONDS)
        self.timeout = timeout
        self.user_agent = user_agent
        self.autosave = autosave
        self._last_request_at: float | None = None
        self.request_count = 0
        self.cache_hits = 0

    @property
    def geocoder_id(self) -> str:
        return GEOCODER_ID

    def _throttle(self) -> None:
        if self._last_request_at is None:
            return
        elapsed = time.monotonic() - self._last_request_at
        remaining = self.interval - elapsed
        if remaining > 0:
            time.sleep(remaining)

    def _http_search(self, params: dict[str, str]) -> list[dict]:
        url = f"{NOMINATIM_URL}?{urllib.parse.urlencode(params)}"
        request = urllib.request.Request(
            url,
            headers={"User-Agent": self.user_agent, "Accept-Language": "ru"},
        )
        self._throttle()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read().decode("utf-8")
        finally:
            self._last_request_at = time.monotonic()
            self.request_count += 1
        return json.loads(payload)

    def _score_candidate(self, item: dict, query: str) -> tuple[float, str]:
        score = 0.0
        notes: list[str] = []

        addresstype = str(item.get("addresstype") or "").lower()
        item_type = str(item.get("type") or "").lower()
        place_class = str(item.get("class") or "").lower()
        importance = item.get("importance")

        if addresstype in ADDRESS_LIKE_TYPES or item_type in ADDRESS_LIKE_TYPES:
            score += 0.45
            notes.append("адресный объект")
        elif addresstype in ("road", "street", "neighbourhood") or item_type in (
            "road",
            "residential",
            "pedestrian",
        ):
            score += 0.15
            notes.append("улица, не дом")
        elif addresstype in ("city", "town", "administrative", "suburb", "district"):
            score += 0.0
            notes.append("административная единица, не дом")
        else:
            score += 0.20
            notes.append(f"тип {addresstype or item_type or 'неизвестен'}")

        if isinstance(importance, (int, float)):
            score += min(float(importance), 0.25)
            notes.append(f"importance={float(importance):.3f}")

        # Nominatim возвращает дом без названия POI — сверяем части адреса.
        display_name = str(item.get("display_name") or "").lower()
        query_tokens = [
            token for token in query.lower().replace("ё", "е").split() if len(token) > 2
        ]
        if query_tokens:
            matched = sum(1 for token in query_tokens if token in display_name.replace("ё", "е"))
            ratio = matched / len(query_tokens)
            score += ratio * 0.20
            if ratio < 0.5:
                notes.append(f"мало совпадений в адресе ({ratio:.0%})")

        if place_class in ("place", "boundary"):
            score -= 0.25
            notes.append("площадной объект")

        score = max(0.0, min(score, 1.0))
        return round(score, 4), "; ".join(notes)

    def _build_result(
        self,
        query: str,
        status: str,
        item: dict | None = None,
        candidates_count: int = 0,
        score: float = 0.0,
        note: str = "",
        raw: dict | None = None,
    ) -> GeocodeResult:
        lat = lon = None
        osm_type = ""
        osm_id = None
        display_name = ""
        place_class = ""
        place_type = ""
        importance = None

        if item is not None:
            try:
                lat = float(item["lat"])
                lon = float(item["lon"])
            except (KeyError, TypeError, ValueError):
                lat = lon = None
            display_name = str(item.get("display_name") or "")
            osm_type = str(item.get("osm_type") or "")
            try:
                osm_id = int(item["osm_id"]) if item.get("osm_id") is not None else None
            except (TypeError, ValueError):
                osm_id = None
            place_class = str(item.get("class") or "")
            place_type = str(item.get("type") or "")
            raw_importance = item.get("importance")
            importance = float(raw_importance) if isinstance(raw_importance, (int, float)) else None

        return GeocodeResult(
            query=query,
            status=status,
            lat=lat,
            lon=lon,
            display_name=display_name,
            osm_type=osm_type,
            osm_id=osm_id,
            place_class=place_class,
            place_type=place_type,
            importance=importance,
            candidates_count=candidates_count,
            quality_score=score,
            quality_note=note,
            geocoder=GEOCODER_ID,
            queried_at=utc_now_iso(),
            source_license=OSM_ATTRIBUTION,
            raw=raw or ({"candidate": item} if item else {}),
        )

    def geocode(
        self,
        query: str,
        use_cache: bool = True,
        boundary: dict | None = None,
    ) -> GeocodeResult:
        query = (query or "").strip()

        if not query:
            return self._build_result(
                query=query,
                status=STATUS_SKIPPED,
                note="пустой запрос",
            )

        if use_cache:
            cached = self.cache.get(query, GEOCODER_ID)
            if cached is not None:
                self.cache_hits += 1
                return cached

        params = {
            "q": query,
            "format": "jsonv2",
            "addressdetails": "1",
            "limit": "5",
            "accept-language": "ru",
            "countrycodes": "ru",
            "viewbox": DEFAULT_VIEWBOX,
            "bounded": "1",
        }

        try:
            candidates = self._http_search(params)
        except urllib.error.HTTPError as error:
            result = self._build_result(
                query=query,
                status=STATUS_ERROR,
                note=f"HTTP {error.code}",
            )
            if self.autosave:
                self.cache.put(result)
            return result
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            result = self._build_result(
                query=query,
                status=STATUS_ERROR,
                note=f"сетевая ошибка: {type(error).__name__}",
            )
            if self.autosave:
                self.cache.put(result)
            return result
        except json.JSONDecodeError:
            result = self._build_result(
                query=query,
                status=STATUS_ERROR,
                note="некорректный JSON в ответе",
            )
            if self.autosave:
                self.cache.put(result)
            return result

        if not candidates:
            result = self._build_result(
                query=query,
                status=STATUS_NOT_FOUND,
                candidates_count=0,
                note="нет кандидатов",
            )
            if self.autosave:
                self.cache.put(result)
            return result

        scored = []
        for item in candidates:
            candidate_score, candidate_note = self._score_candidate(item, query)
            scored.append((candidate_score, candidate_note, item))
        scored.sort(key=lambda entry: entry[0], reverse=True)

        best_score, best_note, best_item = scored[0]

        if not self._in_nominatim_moscow(best_item):
            result = self._build_result(
                query=query,
                status=STATUS_OUT_OF_BOUNDS,
                item=best_item,
                candidates_count=len(candidates),
                score=best_score,
                note=f"вне Москвы по адресу Nominatim: {best_note}",
                raw={"candidates": candidates},
            )
            if self.autosave:
                self.cache.put(result)
            return result

        lat, lon = self._coords(best_item)
        in_moscow, bounds_note = in_moscow_boundary(lat, lon, boundary)

        if in_moscow and best_score >= AMBIGUOUS_SCORE:
            status = STATUS_OK
            note = best_note
        elif in_moscow:
            status = STATUS_AMBIGUOUS
            note = f"низкая оценка {best_score:.2f}: {best_note}"
        else:
            status = STATUS_OUT_OF_BOUNDS
            note = f"{bounds_note}; {best_note}"

        result = self._build_result(
            query=query,
            status=status,
            item=best_item,
            candidates_count=len(candidates),
            score=best_score,
            note=note,
            raw={"candidates": candidates},
        )

        if self.autosave:
            self.cache.put(result)
        return result

    @staticmethod
    def _coords(item: dict) -> tuple[float | None, float | None]:
        try:
            return float(item["lat"]), float(item["lon"])
        except (KeyError, TypeError, ValueError):
            return None, None

    @staticmethod
    def _in_nominatim_moscow(item: dict) -> bool:
        address = item.get("address") or {}
        for key in ("state", "region", "city", "town", "county", "province"):
            value = str(address.get(key) or "").lower().replace("ё", "е")
            if not value:
                continue
            if "московская область" in value:
                return False
            if value.startswith("москва"):
                return True
        display_name = str(item.get("display_name") or "").lower().replace("ё", "е")
        if "московская область" in display_name:
            return False
        return "москва" in display_name
