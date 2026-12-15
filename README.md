# coffeespot

Сопоставление кофеен Москвы из OpenStreetMap с организациями Yandex Geo
Reviews 2023 и оценка мест по окружающей инфраструктуре.
Результаты зафиксированы на срез 2026 года.

## Данные и лицензии

- Yandex Geo Reviews Dataset 2023 — отзывы и оценки (MIT):
  `github.com/yandex/geo-reviews-dataset-2023`, зеркало
  `d0rj/geo-reviews-dataset-2023` на Hugging Face.
- OpenStreetMap, PBF Центрального ФО с Geofabrik — кафе, инфраструктура,
  контур Москвы (ODbL 1.0, © OpenStreetMap contributors).
- Nominatim — координаты по адресам (ODbL 1.0).
- Overpass API, Attic Data — состояние OSM на 2023-07-31 (ODbL 1.0).

Исходники в репозиторий не входят; результаты всех этапов сохранены в
`data/` (CSV-отчёты, `*.gpkg`, геокодированный кэш-итог, карта).

| Файл для `data/raw/` | Размер, байт | sha256 |
|---|---|---|
| `geo-reviews-2023.parquet` | 170 880 716 | `10dee53b12dd9dc99b499f9d3fdc0617fd46ac3ebd594654fa5e89e0314a040f` |
| `central-fed-district-latest.osm.pbf` | 888 086 973 | `8e878d6ec32e16fde014d40a52890656c83a9a90528dfac2d840ad9d75d9cf28` |

## Структура

```
coffeespot/
├── app.py                       # Streamlit-приложение: карта, выбор точки
├── main.py                      # оркестратор этапов
├── db/
│   ├── schema.sql               # DDL: схемы и таблицы PostgreSQL + PostGIS
│   └── analysis_model.sql       # референс модели и функция признаков точки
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
    ├── load_db.py               # загрузка данных в PostgreSQL + PostGIS
    ├── location_model.py        # модель сходства 0–100 и объяснение факторов
    ├── point_context.py         # объекты вокруг точки и ближайшая остановка
    ├── overpass_history.py      # клиент исторического Overpass
    └── overpass_history_check.py# историческая сверка выборки
```

## Этапы

| Этап | Модуль | Вход → результат |
|---|---|---|
| reviews | `source.yandex_success` | parquet → `yandex_coffee_moscow_orgs.csv` |
| osm | `source.osm_cafes` | PBF → `cafes.gpkg`, отчёты качества |
| map | `source.osm_cafes` | `cafes.gpkg` → `cafes_map.html` |
| geocode | `source.geocode` | организации → `geocode_resolved.csv` |
| match | `source.match_osm` | координаты + кафе → `osm_match.csv`, `cafes_with_success.gpkg` |
| history | `source.overpass_history_check` | выборка → `overpass_history.csv` |
| infra | `source.extract_infrastructure` | PBF → `infra_*.gpkg` |
| storage | `source.load_db` | подготовленные данные → PostgreSQL + PostGIS, `db_load_summary.*` |
| model | `source.location_model` | признаки окружения → оценка 0–100 и факторы, `analysis_model.*` |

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
`python main.py --stage all --force`. Этапы `geocode` и `history`
обращаются к Nominatim и Overpass, соблюдая их лимиты (1 запрос/с и
пауза 3 с между запросами).

## База данных

PostgreSQL 19 + PostGIS 3.7, база `coffeespot`, расширение `postgis`.
Схемы: `osm` (кофейни и 7 слоёв инфраструктуры), `yandex` (организации
и сырые отзывы), `geocoding` (кэш и итоговые координаты), `analysis`
(сопоставление и метрики кофеен), `meta` (журнал загрузок). Геометрии
хранятся в EPSG:4326, метрические расчёты — через
`ST_Transform(geom, 32637)`, чтобы не смешивать градусы и метры.
DDL — `db/schema.sql`.

DSN задаётся переменной окружения `COFFEESPOT_DSN`:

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

Перед запуском задайте `COFFEESPOT_DSN` (модель и окружение читаются из
PostgreSQL + PostGIS; этапы `storage`, `grid`, `features`, `model`
должны быть выполнены):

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
- Историческая сверка 25 организаций: запрос состояния OSM на
  2023-07-31 через Overpass Attic Data.

## Ограничения

- Координаты Nominatim указывают на здание, а не на вход в кофейню;
  сопоставление приблизительное.
- PBF — снимок «latest» на дату скачивания (sha256 выше), поэтому
  данные OSM воспроизводятся только на этом снимке.
- Названия сравниваются по словам: латиница, переименования и опечатки
  снижают точность.