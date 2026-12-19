# coffeespot

Сопоставление кофеен Москвы из OpenStreetMap с организациями Yandex Geo
Reviews 2023 и оценка мест по окружающей инфраструктуре.
Снимок OSM — 01.01.2024, отзывы — за 2023 год.

## Быстрый старт

1. Скопировать `.env.example` в `.env` и вписать пароль PostgreSQL.
2. Положить в `data/raw/` файлы из таблицы ниже (`geo-reviews-2023.parquet`
   и `central-fed-district-240101.osm.pbf`).
3. Собрать данные и загрузить в PostGIS: `python main.py --stage all --force`.
4. Запустить приложение: `python -m streamlit run app.py`.

Нужны Python 3.13, зависимости (`pip install -r requirements.txt`) и
запущенный PostgreSQL + PostGIS с базой `coffeespot`. Этап `geocode`
пропускается: координаты уже зафиксированы в репозитории.

## Данные и лицензии

- Yandex Geo Reviews Dataset 2023 — отзывы и оценки (MIT):
  `github.com/yandex/geo-reviews-dataset-2023`, зеркало
  `d0rj/geo-reviews-dataset-2023` на Hugging Face.
- OpenStreetMap, PBF Центрального ФО (снимок 01.01.2024) — кафе,
  инфраструктура; контур Москвы (ODbL 1.0, © OpenStreetMap contributors).
- Nominatim — координаты по адресам (ODbL 1.0).

Тяжёлые исходники и результаты расчётов в репозиторий не входят (кроме
зафиксированных результатов геокодирования): после запуска этапов они
появляются в `data/` (CSV-отчёты, `*.gpkg`, карта).

| Файл для `data/raw/` | Размер, байт | sha256 |
|---|---|---|
| `geo-reviews-2023.parquet` | 170 880 716 | `10dee53b12dd9dc99b499f9d3fdc0617fd46ac3ebd594654fa5e89e0314a040f` |
| `central-fed-district-240101.osm.pbf` | 771 197 216 | `87d3e196e91d9922e78bb319b0d02ee7d0b1677b844065d9dfceb03425a9d2d5` |

Результаты геокодирования зафиксированы в репозитории как входные
данные: `data/processed/geocoding.sqlite` (кэш Nominatim) и
`data/reports/geocode_resolved.csv` (итоговые координаты 1 674
организаций). Этап `geocode` для воспроизведения не требуется — он
нужен только для пересборки координат с нуля.

## Структура

```
coffeespot/
├── app.py                       # Streamlit-приложение: карта, выбор точки
├── main.py                      # оркестратор этапов
├── .env.example                 # шаблон DSN (скопировать в .env)
├── db/
│   ├── schema.sql               # DDL: схемы и таблицы PostgreSQL + PostGIS
│   ├── analysis_grid.sql        # сетка ячеек 500 м
│   ├── analysis_features.sql    # признаки окружения и представления POI
│   ├── analysis_model.sql       # референс модели и функция признаков точки
│   └── point_context.sql        # SQL-функции окружения точки для приложения
├── ui/
│   ├── map_view.py              # карта: граница, лимиты, пин, слои
│   ├── panel.py                 # точка, оценка, факторы, окружение
│   ├── layers.py                # цвета, подписи и лимиты слоёв
│   ├── theme.py                 # презентационные константы
│   └── formatting.py            # форматирование значений
└── source/
    ├── osm_cafes.py             # кафе из PBF: выгрузка, чистка, аудит, карта
    ├── yandex_success.py        # отзывы: Москва, кофейни, метрики популярности
    ├── geocode_cache.py         # кэш геокодирования (SQLite)
    ├── nominatim_geocoder.py    # клиент Nominatim
    ├── geocode.py               # геокодирование: первый и повторный проход
    ├── moscow_bounds.py         # проверка принадлежности Москве
    ├── extract_infrastructure.py# слои инфраструктуры из PBF
    ├── match_osm.py             # сопоставление организаций с OSM
    ├── name_similarity.py       # сходство названий организаций и OSM-объектов
    ├── load_db.py               # загрузка данных в PostgreSQL + PostGIS
    ├── db.py                    # движок SQLAlchemy по DSN
    ├── analysis_common.py       # общие функции анализа (FDR, тесты, бутстрап)
    ├── analysis_grid.py         # этап grid: сетка 500 м
    ├── analysis_features.py     # этап features: признаки окружения
    ├── analysis_rq1.py          # этап rq1: наличие кофейни
    ├── analysis_rq2.py          # этап rq2: успешность кофейни
    ├── analysis_gate.py         # этап gate: выбор семантики модели
    ├── location_model.py        # модель сходства 0–100 и объяснение факторов
    ├── point_context.py         # объекты вокруг точки и ближайшая остановка
    └── presentation_figures.py  # презентационные графики по отчётам
```

## Этапы

| Этап | Модуль | Вход → результат |
|---|---|---|
| reviews | `source.yandex_success` | parquet → `yandex_coffee_moscow_orgs.csv` |
| osm | `source.osm_cafes` | PBF → `cafes.gpkg`, отчёты качества |
| map | `source.osm_cafes` | `cafes.gpkg` → `cafes_map.html` |
| geocode | `source.geocode` | организации → `geocode_resolved.csv` (необязателен: результат зафиксирован в репозитории) |
| match | `source.match_osm` | координаты + кафе → `osm_match.csv`, `cafes_with_success.gpkg` |
| infra | `source.extract_infrastructure` | PBF → `infra_*.gpkg` |
| storage | `source.load_db` | подготовленные данные → PostgreSQL + PostGIS, `db_load_summary.*` |
| grid | `source.analysis_grid` | PostGIS → `analysis.grid_cells`, `analysis_grid.*` |
| features | `source.analysis_features` | ячейки + POI → `analysis.cell_features`, `analysis_features_summary.*` |
| rq1 | `source.analysis_rq1` | признаки ячеек → `analysis_rq1.*` |
| rq2 | `source.analysis_rq2` | признаки точек → `analysis_rq2.*` |
| gate | `source.analysis_gate` | RQ2 → `analysis_gate.*`, код решения |
| model | `source.location_model` | признаки окружения → оценка 0–100 и факторы, `analysis_model.*` |

Презентационные графики по готовым отчётам (11 PNG в
`data/reports/presentation/`, без БД): `python -m source.presentation_figures`.

## Запуск

Python 3.13. Установка зависимостей (версии зафиксированы в `requirements.txt`):

```
pip install -r requirements.txt
```

```
python main.py --list          # этапы и файлы-маркеры
python main.py --stage match   # этап выполнится, только если результата нет
```

Пересбор с нуля: положить оба файла из таблицы в `data/raw/`, затем
`python main.py --stage all --force`. Этап `geocode` по умолчанию
пропускается (результат координат зафиксирован в репозитории); для его
пересборки нужны сеть и лимит Nominatim 1 запрос/с.

## База данных

PostgreSQL 19 + PostGIS 3.7, база `coffeespot`, расширение `postgis`.
Схемы: `osm` (кофейни и 7 слоёв инфраструктуры), `yandex` (организации
и сырые отзывы), `geocoding` (кэш и итоговые координаты), `analysis`
(сопоставление и метрики кофеен), `meta` (журнал загрузок). Геометрии
хранятся в EPSG:4326, метрические расчёты — через
`ST_Transform(geom, 32637)`, чтобы не смешивать градусы и метры.
DDL — `db/schema.sql`.

DSN читается из переменной окружения `COFFEESPOT_DSN`, а если она не
задана — из локального файла `.env` в корне проекта. Один раз создать
`.env` по образцу `.env.example` и вписать свой пароль:

```bat
copy .env.example .env
```

Файл `.env` в `.gitignore` и в репозиторий не попадает. Пример строки:
`COFFEESPOT_DSN=postgresql+psycopg://postgres:ПАРОЛЬ@localhost:5432/coffeespot`.
Без файла можно передать `--dsn`.

```
python -m source.load_db --recreate    # пересоздать схемы и залить данные
python main.py --stage storage --force # загрузка через оркестратор
```

Загрузка выполняется одной транзакцией и завершается отчётом
`data/reports/db_load_summary.csv|txt`: сверка числа строк с источником,
SRID 4326 и наличие GiST-индексов. Флаг `--recreate` удаляет схемы
проекта (`osm`, `yandex`, `geocoding`, `analysis`, `meta`) и создаёт их
заново; без флага данные таблиц заменяются (`TRUNCATE` + загрузка).

## Интерфейс

Приложение (Этап 4): карта Москвы с выделенной границей, выбор точки
кликом, оценка сходства 0–100, объяснение факторов, ближайшие
конкуренты, ближайшая остановка и слои объектов вокруг точки (кофейни,
остановки, метро, магазины, офисы, вузы, парки, жильё). Подложка —
OpenStreetMap, граница читается из `data/raw/moscow_polygon.geojson`.
Оценка считается моделью `source/location_model.py` по PostGIS и не
является вероятностью прибыли.

Перед запуском должен быть задан DSN через `.env` или `COFFEESPOT_DSN`
(модель и окружение читаются из PostgreSQL + PostGIS; этапы `storage`,
`grid`, `features`, `model` должны быть выполнены):

```
python -m streamlit run app.py
```

При запуске карта показывает всю Москву; масштаб ограничен 9–18,
панорамирование — рамкой Москвы. Клик внутри границы ставит точку,
клик вне границы отклоняется с предупреждением. После нажатия
«Рассчитать» появляются оценка, факторы, конкуренты, ближайшая
остановка и переключатели слоёв в сайдбаре.

## Метод

- Адреса геокодируются через Nominatim; кэш в SQLite, повторный
  проход упрощает адрес, убирая части строений и корпусов.
- Сопоставление с OSM — по названию и расстоянию (EPSG:32637, радиус
  200 м); уровни `exact / high / medium / low / unmatched`, в анализ
  идут только `exact` и `high`.
- Популярность — по числу отзывов и оценкам; это прокси внимания, а не
  прибыль организации.

## Ограничения

- Координаты Nominatim указывают на здание, а не на вход в кофейню;
  сопоставление приблизительное.
- PBF — датированный снимок OSM на 01.01.2024 (sha256 выше); данные
  воспроизводятся только на этом снимке. Отзывы относятся к 2023 году,
  поэтому часть расхождений объясняется открытиями и закрытиями внутри
  2023 года.
- Названия сравниваются по словам: латиница, переименования и опечатки
  снижают точность.