"""Приложение coffeespot: карта Москвы, оценка локации и окружение.

Запуск из корня coffeespot:
    .venv\\Scripts\\python.exe -m streamlit run app.py
"""

from __future__ import annotations

from dataclasses import dataclass

import streamlit as st
from streamlit_folium import st_folium

from source import location_model, moscow_bounds, point_context
from source.db import create_db_engine
from ui import layers, map_view, panel, theme


@dataclass
class Calculation:
    point: tuple[float, float]
    score: location_model.LocationScore
    context: point_context.PointContext


@st.cache_resource(show_spinner=False)
def _load_resources() -> tuple[object, location_model.LocationModel]:
    engine = create_db_engine(None)
    model = location_model.load_model(engine)
    return engine, model


def _init_state() -> None:
    st.session_state.setdefault("selected_point", None)
    st.session_state.setdefault("rejected_point", None)
    st.session_state.setdefault("calc_requested", False)
    st.session_state.setdefault("calculation", None)
    st.session_state.setdefault("calc_error", None)
    for spec in layers.LAYER_SPECS:
        st.session_state.setdefault(
            f"layer_check_{spec.category}", spec.default_visible
        )


def _calculate(
    point: tuple[float, float]
) -> tuple[Calculation | None, str | None]:
    lat, lon = point
    try:
        engine, model = _load_resources()
        score = location_model.score_location(engine, lat, lon, model)
        context = point_context.load_point_context(engine, lat, lon)
        return Calculation(point=point, score=score, context=context), None
    except (Exception, SystemExit) as exc:
        message = str(exc) or exc.__class__.__name__
        if "DSN" in message:
            hint = (
                "Переменная COFFEESPOT_DSN не задана в процессе "
                "приложения. Задайте её в том же терминале перед "
                "запуском Streamlit."
            )
        else:
            hint = (
                "Не удалось прочитать модель или окружение из PostGIS. "
                "Проверьте COFFEESPOT_DSN и выполнение этапа model."
            )
        return None, f"Модель недоступна: {message}. {hint}"


def _sidebar() -> dict[str, bool]:
    visibility = layers.default_visibility()
    calculation = st.session_state.get("calculation")
    with st.sidebar:
        st.header("О проекте")
        st.markdown(
            "Прототип оценки локации для малого бизнеса (тестовая "
            "категория — кофейни Москвы). Оценка 0–100 — мера сходства "
            "окружения с местами, где уже работают кофейни; это не "
            "прогноз прибыли."
        )
        st.header("Как пользоваться")
        st.markdown(
            "1. Двигайте карту и меняйте масштаб — в пределах Москвы.\n"
            "2. Кликните по точке внутри выделенной границы.\n"
            "3. Нажмите «Рассчитать».\n"
            "4. При необходимости включайте и выключайте слои окружения."
        )
        st.header("Легенда")
        st.markdown(
            "- Красная линия — граница Москвы.\n"
            "- Пин с красной шляпкой — выбранная точка."
        )
        if calculation is not None:
            for spec in layers.LAYER_SPECS:
                st.markdown(
                    f"- <span style='color:{spec.color}'>●</span> "
                    f"{spec.title}",
                    unsafe_allow_html=True,
                )
            st.header("Слои окружения")
            for spec in layers.LAYER_SPECS:
                key = f"layer_check_{spec.category}"
                visibility[spec.category] = st.checkbox(spec.title, key=key)
        st.divider()
        st.caption(
            "Данные и подложка: © OpenStreetMap contributors, ODbL 1.0."
        )
    return visibility


def _handle_click(boundary: dict | None, response: dict | None) -> None:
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
    st.session_state.calculation = None
    st.session_state.calc_error = None
    st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Coffeespot — карта локаций Москвы",
        page_icon="📍",
        layout="wide",
    )
    _init_state()

    point = st.session_state.selected_point
    if st.session_state.calc_requested and point is not None:
        calculation, error = _calculate(point)
        st.session_state.calculation = calculation
        st.session_state.calc_error = error
        st.session_state.calc_requested = False

    visible_layers = _sidebar()
    calculation = st.session_state.get("calculation")
    context = calculation.context if calculation is not None else None

    st.title("Coffeespot — оценка локации")
    st.caption(
        "Карта Москвы: выберите точку внутри границы и нажмите "
        "«Рассчитать». Оценка показывает, насколько окружение точки "
        "похоже на окружение существующих кофеен."
    )

    boundary = map_view.load_boundary()
    map_obj, feature_group = map_view.build_map(
        boundary,
        st.session_state.selected_point,
    )
    layer_groups = (
        map_view.build_layer_groups(
            context.nearby,
            context.nearest_stop,
            visible_layers,
        )
        if context is not None
        else []
    )

    response = st_folium(
        map_obj,
        feature_group_to_add=[feature_group, *layer_groups],
        key="moscow_map",
        height=theme.MAP_HEIGHT,
        use_container_width=True,
        # Только клики: панорамирование и зум не перезапускают скрипт.
        returned_objects=["last_clicked"],
    )

    _handle_click(boundary, response)
    clicked = panel.render(
        st.session_state.selected_point,
        st.session_state.rejected_point,
        st.session_state.calculation,
        st.session_state.calc_error,
    )
    if clicked and st.session_state.selected_point is not None:
        st.session_state.calculation = None
        st.session_state.calc_error = None
        st.session_state.calc_requested = True
        st.rerun()


if __name__ == "__main__":
    main()

