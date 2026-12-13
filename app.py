"""Приложение coffeespot: выбор точки на карте Москвы.

Фундамент интерфейса (Этап 4): интерактивная карта Москвы с выделенной
границей, ограничениями панорамирования и масштаба, выбор одной точки
кликом (пин с красной «шляпкой») и кнопка «Рассчитать» — пока заглушка,
модель оценки 0–100 появится на следующем шаге.

Запуск из корня coffeespot:
    .venv\\Scripts\\python.exe -m streamlit run app.py
"""

from __future__ import annotations

import streamlit as st
from streamlit_folium import st_folium

from source import moscow_bounds
from ui import map_view, panel


MAP_HEIGHT = 640


def _init_state() -> None:
    """Инициализирует состояние приложения при первом запуске."""
    st.session_state.setdefault("selected_point", None)
    st.session_state.setdefault("rejected_point", None)
    st.session_state.setdefault("calc_requested", False)


def _sidebar() -> None:
    """Справка по работе с приложением и атрибуция подложки."""
    with st.sidebar:
        st.header("О проекте")
        st.markdown(
            "Прототип оценки пригодности локации для малого бизнеса "
            "(тестовая категория — кофейни Москвы). Оценка 0–100 — мера "
            "сходства места с локациями, где уже работают кофейни; "
            "это не прогноз прибыли."
        )
        st.header("Как пользоваться")
        st.markdown(
            "1. Двигайте карту и меняйте масштаб — в пределах Москвы.\n"
            "2. Кликните по точке внутри выделенной границы.\n"
            "3. Нажмите «Рассчитать»."
        )
        st.header("Легенда")
        st.markdown(
            "- Красная линия — граница Москвы.\n"
            "- Пин с красной шляпкой — выбранная точка."
        )
        st.divider()
        st.caption(
            "Данные и подложка: © OpenStreetMap contributors, ODbL 1.0."
        )


def _handle_click(boundary: dict | None, response: dict | None) -> None:
    """Переносит пин на кликнутую точку, если она в границах Москвы.

    Клик вне границ отклоняется с предупреждением: выбранная точка
    и пин не меняются.
    """
    clicked = (response or {}).get("last_clicked") or {}
    if "lat" not in clicked or "lng" not in clicked:
        return

    lat = float(clicked["lat"])
    lon = float(clicked["lng"])
    inside, _reason = moscow_bounds.in_moscow_boundary(
        lat, lon, boundary=map_view.boundary_geometry(boundary)
    )

    if not inside:
        st.session_state.rejected_point = (lat, lon)
        return

    if (lat, lon) == st.session_state.selected_point:
        return

    st.session_state.selected_point = (lat, lon)
    st.session_state.rejected_point = None
    st.session_state.calc_requested = False
    st.rerun()


def main() -> None:
    """Точка входа Streamlit-приложения."""
    st.set_page_config(
        page_title="Coffeespot — карта локаций Москвы",
        page_icon="📍",
        layout="wide",
    )
    _init_state()
    _sidebar()

    st.title("Coffeespot — оценка локации")
    st.caption(
        "Карта Москвы: выберите точку внутри границы и нажмите "
        "«Рассчитать». Оценка пригодности 0–100 появится после "
        "подключения модели (Этап 4)."
    )

    boundary = map_view.load_boundary()
    map_obj, feature_group = map_view.build_map(
        boundary, st.session_state.selected_point
    )

    response = st_folium(
        map_obj,
        feature_group_to_add=feature_group,
        key="moscow_map",
        height=MAP_HEIGHT,
        use_container_width=True,
        # Возвращаем только клики: движение и зум не перезапускают скрипт.
        returned_objects=["last_clicked"],
    )

    _handle_click(boundary, response)
    panel.render(
        st.session_state.selected_point,
        st.session_state.rejected_point,
    )


if __name__ == "__main__":
    main()
