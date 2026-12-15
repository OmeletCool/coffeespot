"""Нижняя панель под картой: точка, расчёт, оценка, факторы и окружение."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import streamlit as st

from . import formatting, theme

if TYPE_CHECKING:
    from source.location_model import LocationScore
    from source.point_context import PointContext


KIND_TITLES = {
    "bus": "автобус",
    "tram": "трамвай",
    "rail": "железная дорога",
}


def render(
    point: tuple[float, float] | None,
    rejected_point: tuple[float, float] | None,
    calculation: object | None = None,
    calc_error: str | None = None,
) -> bool:
    clicked = False
    col_point, col_action, col_result = st.columns(
        theme.PANEL_COLUMNS, gap=theme.PANEL_GAP
    )

    with col_point:
        st.markdown("##### Выбранная точка")
        if point is not None:
            lat, lon = point
            st.markdown(f"Широта: `{lat:.6f}`  \nДолгота: `{lon:.6f}`")
            st.caption("Точка внутри границ Москвы.")
        else:
            st.markdown("Точка пока не выбрана.")
            if rejected_point is None:
                st.caption("Кликните по карте внутри выделенной границы.")
        if rejected_point is not None:
            st.warning("Клик вне границ Москвы — маркер не поставлен.")

    with col_action:
        st.markdown("##### Расчёт")
        clicked = st.button(
            "Рассчитать",
            type="primary",
            use_container_width=True,
            disabled=point is None,
        )
        st.caption("Оценка 0–100, факторы, конкуренты и ближайшая остановка.")

    with col_result:
        st.markdown("##### Результат")
        if calc_error:
            st.error(calc_error)
        elif calculation is not None:
            score = calculation.score.score
            st.metric(
                label="Оценка сходства",
                value=f"{score:.0f} {theme.SCORE_SUFFIX}",
            )
            st.caption(
                "Сходство окружения с местами, где работают кофейни; "
                "это не вероятность прибыли."
            )
            st.caption(
                f"Сходство сильнее, чем у {score:.0f} % городских ячеек Москвы."
            )
        elif point is not None:
            st.info("Нажмите «Рассчитать», чтобы получить оценку.")
        else:
            st.info("Сначала выберите точку на карте.")

    if calculation is not None:
        st.divider()
        col_factors, col_context = st.columns(
            theme.DETAIL_COLUMNS, gap=theme.PANEL_GAP
        )
        with col_factors:
            _render_factors(calculation.score)
        with col_context:
            _render_context(calculation.context, calculation.score)
    return clicked


def _factors_table(factors: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "Признак": factors["title"],
        "Значение": [
            formatting.format_measure(value, unit)
            for value, unit in zip(factors["value"], factors["unit"])
        ],
        "Типично у кофеен": [
            formatting.format_measure(value, unit)
            for value, unit in zip(
                factors["typical_value"], factors["unit"]
            )
        ],
        "Вклад, пунктов": [
            formatting.format_contribution(value)
            for value in factors["contribution"]
        ],
        "Направление": factors["direction"],
    })


def _summary_text(factors: pd.DataFrame) -> str:
    positive = factors[factors["direction"] == "повысил"].head(2)
    negative = factors[factors["direction"] == "понизил"].head(2)
    parts: list[str] = []
    if not positive.empty:
        items = [
            f"{row.title} "
            f"({formatting.format_measure(row.value, row.unit)}, "
            f"{formatting.format_contribution(row.contribution)})"
            for row in positive.itertuples(index=False)
        ]
        parts.append("Повышают сходство: " + "; ".join(items) + ".")
    if not negative.empty:
        items = [
            f"{row.title} "
            f"({formatting.format_measure(row.value, row.unit)}, "
            f"{formatting.format_contribution(row.contribution)})"
            for row in negative.itertuples(index=False)
        ]
        parts.append("Понижают сходство: " + "; ".join(items) + ".")
    if not parts:
        return "Существенных отклонений от окружения кофеен не найдено."
    return " ".join(parts)


def _render_factors(score: "LocationScore") -> None:
    st.markdown("##### Факторы оценки")
    factors = score.factors
    if factors is None or factors.empty:
        st.info("Объяснение факторов недоступно.")
        return
    st.markdown(_summary_text(factors))
    table = _factors_table(factors)
    st.dataframe(table.head(6), hide_index=True, use_container_width=True)
    with st.expander("Все факторы"):
        st.dataframe(table, hide_index=True, use_container_width=True)
    st.caption(
        "Вклад — изменение оценки в пунктах, если бы значение признака "
        "стало типичным для кофеен."
    )


def _render_context(
    context: "PointContext",
    score: "LocationScore",
) -> None:
    st.markdown("##### Конкуренты и остановка")
    nearby = context.nearby
    if nearby is None or nearby.empty:
        cafes = pd.DataFrame()
    else:
        cafes = nearby[nearby["category"] == "cafe"].sort_values("dist_m")
    total = int(round(score.features.get("cafe_all_500m", len(cafes))))
    st.markdown(f"**Кофейни в радиусе 500 м:** {total}")
    if cafes.empty:
        st.caption("В радиусе 500 м кофеен не найдено (по данным OSM).")
    else:
        rows = [
            f"- {formatting.display_name(row.name, 'кофейня без названия')} "
            f"— {float(row.dist_m):.0f} м"
            for row in cafes.head(10).itertuples(index=False)
        ]
        st.markdown("\n".join(rows))
        if len(cafes) > 10:
            st.caption(f"Показаны 10 ближайших из {len(cafes)}.")

    st.markdown("**Ближайшая остановка**")
    stop = context.nearest_stop
    if stop is None:
        st.caption("В пределах 1000 м остановка не найдена (по данным OSM).")
        return
    label = formatting.display_name(
        stop.get("name"), "Остановка без названия"
    )
    kind = KIND_TITLES.get(str(stop.get("kind", "")), str(stop.get("kind", "")))
    st.markdown(f"- {label} ({kind}) — {float(stop['dist_m']):.0f} м")

