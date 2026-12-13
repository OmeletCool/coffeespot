"""Нижняя панель приложения: точка, кнопка «Рассчитать», результат.

Кнопка пока завершается заглушкой: оценка 0–100 появится после
подключения модели (Этап 4). Факт нажатия хранится в
``st.session_state["calc_requested"]`` и сбрасывается при выборе
новой точки (это делает app.py).
"""

from __future__ import annotations

import streamlit as st


def render(
    point: tuple[float, float] | None,
    rejected_point: tuple[float, float] | None,
) -> None:
    """Отрисовывает панель под картой.

    Args:
        point: Принятая точка (широта, долгота) или None.
        rejected_point: Последний клик вне границ Москвы или None.
    """
    col_point, col_action, col_result = st.columns([1.1, 0.8, 1.7], gap="large")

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
            st.warning("Клик вне границ Москвы — маркер не поставлен.", icon="⚠️")

    with col_action:
        st.markdown("##### Расчёт")
        if st.button(
            "Рассчитать",
            type="primary",
            use_container_width=True,
            disabled=point is None,
        ):
            st.session_state["calc_requested"] = True
        st.caption("Оценка 0–100, конкуренты и инфраструктура — после Этапа 4.")

    with col_result:
        st.markdown("##### Результат")
        if st.session_state.get("calc_requested") and point is not None:
            lat, lon = point
            st.metric(label="Оценка пригодности", value="— / 100")
            st.caption(
                "Заглушка: модель ещё не подключена. "
                f"Точка {lat:.5f}, {lon:.5f} зафиксирована для будущего расчёта."
            )
        elif point is not None:
            st.info("Нажмите «Рассчитать», чтобы получить оценку.")
        else:
            st.info("Сначала выберите точку на карте.")
