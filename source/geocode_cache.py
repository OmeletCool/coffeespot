"""Кэш геокодирования Nominatim в SQLite.

Кэшируются все статусы, включая неуспешные; ключ — (запрос, геокодер).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_PATH = ROOT / "data" / "processed" / "geocoding.sqlite"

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
    """Результат геокодирования одного адреса."""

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
        data = asdict(self)
        data["raw"] = json.dumps(self.raw, ensure_ascii=False)
        return data

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "GeocodeResult":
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
    """Постоянный кэш результатов геокодирования в SQLite."""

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
        cursor = self._conn.execute(
            "SELECT * FROM geocode_cache WHERE query = ? AND geocoder = ?",
            (query, geocoder),
        )
        row = cursor.fetchone()
        return GeocodeResult.from_row(row) if row else None

    def put(self, result: GeocodeResult) -> None:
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
        cursor = self._conn.execute("SELECT * FROM geocode_cache ORDER BY queried_at")
        return [GeocodeResult.from_row(row) for row in cursor.fetchall()]

    def count_by_status(self, geocoder: str | None = None) -> dict[str, int]:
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
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
