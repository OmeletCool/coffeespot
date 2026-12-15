"""Форматирование подписей и чисел для интерфейса (легко менять отдельно)."""

from __future__ import annotations


def display_name(value: object, fallback: str) -> str:
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return fallback
    return text


def format_measure(value: float, unit: str) -> str:
    number = f"{float(value):,.0f}".replace(",", " ")
    return f"{number} {unit}"


def format_contribution(value: float) -> str:
    return f"{float(value):+.1f}"
