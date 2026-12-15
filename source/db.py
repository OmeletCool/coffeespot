"""Подключение к PostgreSQL + PostGIS для этапов анализа.

DSN — из --dsn или COFFEESPOT_DSN (правила те же, что в source/load_db.py).
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from .load_db import resolve_dsn


def create_db_engine(dsn: str | None = None) -> Engine:
    return create_engine(resolve_dsn(dsn))
