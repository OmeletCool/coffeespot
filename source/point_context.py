"""Объекты вокруг точки и ближайшая остановка из PostGIS для приложения."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from .analysis_common import PRIMARY_RADIUS

NEAREST_STOP_MAX_M = 1000.0


@dataclass
class PointContext:
    nearby: pd.DataFrame
    nearest_stop: dict | None


def load_point_context(
    engine: Engine,
    lat: float,
    lon: float,
    radius_m: float = PRIMARY_RADIUS,
) -> PointContext:
    """Загружает объекты в круге радиуса и ближайшую остановку в пределах 1000 м."""
    with engine.connect() as conn:
        nearby = pd.read_sql_query(
            text(
                "SELECT category, subcategory, name, dist_m, lat, lon "
                "FROM analysis.point_nearby(:lat, :lon, :radius)"
            ),
            conn,
            params={"lat": float(lat), "lon": float(lon), "radius": float(radius_m)},
        )
        stop = conn.execute(
            text(
                "SELECT name, kind, dist_m, lat, lon "
                "FROM analysis.nearest_stop(:lat, :lon, :max_dist)"
            ),
            {"lat": float(lat), "lon": float(lon), "max_dist": NEAREST_STOP_MAX_M},
        ).mappings().first()

    return PointContext(
        nearby=nearby,
        nearest_stop=dict(stop) if stop is not None else None,
    )
