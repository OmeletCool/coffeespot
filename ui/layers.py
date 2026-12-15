"""Настройки слоёв окружения: подписи, цвета, лимиты и видимость.

Презентационные параметры вынесены сюда, чтобы менять дизайн слоёв
без правки логики карты и панели.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LayerSpec:
    category: str
    title: str
    color: str
    default_visible: bool = True
    limit: int = 50


LAYER_SPECS = (
    LayerSpec("cafe", "Кофейни-конкуренты", "#d84315"),
    LayerSpec("stop", "Остановки транспорта", "#1e88e5"),
    LayerSpec("metro", "Метро", "#8e24aa"),
    LayerSpec("shop", "Магазины", "#43a047"),
    LayerSpec("office", "Офисы", "#fb8c00"),
    LayerSpec("education", "Вузы и колледжи", "#00acc1"),
    LayerSpec("green", "Парки и площадки", "#7cb342"),
    LayerSpec("housing", "Жилые здания", "#6d4c41", default_visible=False),
)

LAYERS_BY_CATEGORY = {spec.category: spec for spec in LAYER_SPECS}


def default_visibility() -> dict[str, bool]:
    return {
        spec.category: spec.default_visible for spec in LAYER_SPECS
    }
