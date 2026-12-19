"""Сходство названий организаций и объектов OSM."""

from __future__ import annotations

import re


def _normalize(text: str) -> str:
    lowered = str(text or "").lower().replace("ё", "е")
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
    return round(ratio, 4), "общие слова: " + ", ".join(sorted(common))
