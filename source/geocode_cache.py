"""Кэш результатов геокодирования адресов.

Кэш хранится в SQLite: это файловая БД, уже входящая в стандартную
библиотеку Python, поэтому новые зависимости не требуются.

Кэшируются ВСЕ исходы запроса, включая неуспешные и неоднозначные:
повторный запуск не должен заново обращаться к внешнему сервису
по тем же адресам. Это требование ограничений Nominatim.

Атрибуция OSM обязательна: данные OpenStreetMap распространяются
по лицензии ODbL, сведения об источнике сохраняются вместе с кэшем.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_PATH = ROOT / "data" / "processed" / "geocoding.sqlite"

# Статусы исхода геокодирования.
STATUS_OK = "ok"
STATUS_NOT_FOUND = "not_found"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_OUT_OF_BOUNDS = "out_of_bounds"
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"

ALL_STATUSES = (
    STATUS_OK,
    STATUS_NOT_FOUND,
    STATUS_AMBIGUOUS,
    STATUS_OUT_OF_BOUNDS,
    STATUS_ERROR,
    STATUS_SKIPPED,
)

OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"


@dataclass
class GeocodeResult:
    """Результат геокодирования одного адреса.

    Attributes:
        query: Исходная строка запроса (как отправлялась).
        status: Один из STATUS_*.
        lat: Широта, если найдена.
        lon: Долгота, если найдена.
        display_name: Полное имя места от геокодера.
        osm_type: Тип объекта OSM: node, way или relation.
        osm_id: Идентификатор объекта OSM.
        place_class: Класс места OSM (amenity, shop и т.п.).
        place_type: Тип места OSM (cafe, house и т.п.).
        importance: Значимость места по версии геокодера.
        candidates_count: Сколько кандидатов вернул геокодер.
        quality_score: Оценка качества сопоставления 0.0–1.0.
        quality_note: Пояснение к оценке качества.
        geocoder: Идентификатор геокодера.
        queried_at: Время выполнения запроса (UTC, ISO 8601).
        source_license: Лицензия источника координат.
        raw: Сырой ответ геокодера (для отладки и перепроверки).
    """

    query: str
    status: str
    lat: float | None = None
    lon: float | None = None
    display_name: str = ""
    osm_type: str = ""
    osm_id: int | None = None
    place_class: str = ""
    place_type: str = ""
    importance: float | None = None
    candidates_count: int = 0
    quality_score: float = 0.0
    quality_note: str = ""
    geocoder: str = ""
    queried_at: str = ""
    source_license: str = ""
    raw: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        """Преобразует результат в плоскую строку для SQLite."""
        data = asdict(self)
        data["raw"] = json.dumps(self.raw, ensure_ascii=False)
        return data

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "GeocodeResult":
        """Восстанавливает результат из строки SQLite."""
        data = dict(row)
        raw_value = data.pop("raw", "") or "{}"
        try:
            data["raw"] = json.loads(raw_value)
        except json.JSONDecodeError:
            data["raw"] = {}
        return cls(**data)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS geocode_cache (
    query            TEXT NOT NULL,
    geocoder         TEXT NOT NULL,
    status           TEXT NOT NULL,
    lat              REAL,
    lon              REAL,
    display_name     TEXT,
    osm_type         TEXT,
    osm_id           INTEGER,
    place_class      TEXT,
    place_type       TEXT,
    importance       REAL,
    candidates_count INTEGER,
    quality_score    REAL,
    quality_note     TEXT,
    queried_at       TEXT,
    source_license   TEXT,
    raw              TEXT,
    PRIMARY KEY (query, geocoder)
);
"""


class GeocodeCache:
    """Постоянный кэш результатов геокодирования в SQLite.

    Args:
        path: Путь к файлу базы кэша. Создаётся при необходимости.
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_CACHE_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "GeocodeCache":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def get(self, query: str, geocoder: str) -> GeocodeResult | None:
        """Возвращает закэшированный результат или None.

        Кэшируются все статусы, поэтому результат со статусом
        not_found тоже будет возвращён — повторный запрос не нужен.
        """
        cursor = self._conn.execute(
            "SELECT * FROM geocode_cache WHERE query = ? AND geocoder = ?",
            (query, geocoder),
        )
        row = cursor.fetchone()
        return GeocodeResult.from_row(row) if row else None

    def put(self, result: GeocodeResult) -> None:
        """Сохраняет или перезаписывает результат."""
        row = result.to_row()
        columns = ", ".join(row)
        placeholders = ", ".join(f":{name}" for name in row)
        with self._conn:
            self._conn.execute(
                f"INSERT OR REPLACE INTO geocode_cache ({columns}) "
                f"VALUES ({placeholders})",
                row,
            )

    def all_results(self) -> list[GeocodeResult]:
        """Возвращает все записи кэша."""
        cursor = self._conn.execute("SELECT * FROM geocode_cache ORDER BY queried_at")
        return [GeocodeResult.from_row(row) for row in cursor.fetchall()]

    def count_by_status(self, geocoder: str | None = None) -> dict[str, int]:
        """Считает количество записей по статусам."""
        if geocoder:
            cursor = self._conn.execute(
                "SELECT status, COUNT(*) FROM geocode_cache "
                "WHERE geocoder = ? GROUP BY status",
                (geocoder,),
            )
        else:
            cursor = self._conn.execute(
                "SELECT status, COUNT(*) FROM geocode_cache GROUP BY status"
            )
        return {status: int(count) for status, count in cursor.fetchall()}

    def __len__(self) -> int:
        cursor = self._conn.execute("SELECT COUNT(*) FROM geocode_cache")
        return int(cursor.fetchone()[0])


def utc_now_iso() -> str:
    """Текущее время в UTC в формате ISO 8601."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
