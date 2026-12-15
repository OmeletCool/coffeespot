-- Схема БД coffeespot: PostgreSQL + PostGIS.
-- Геометрии в EPSG:4326; метрические расчёты — через ST_Transform(geom, 32637).
-- Создаётся скриптом source/load_db.py; --recreate пересоздаёт схемы проекта.

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE SCHEMA IF NOT EXISTS osm;
CREATE SCHEMA IF NOT EXISTS yandex;
CREATE SCHEMA IF NOT EXISTS geocoding;
CREATE SCHEMA IF NOT EXISTS analysis;
CREATE SCHEMA IF NOT EXISTS meta;
-- Граница Москвы из data/raw/moscow_polygon.geojson; нужна для сетки и обрезки ячеек.
CREATE TABLE IF NOT EXISTS osm.moscow_boundary (
    boundary_id integer PRIMARY KEY,
    name        text,
    osm_type    text,
    osm_id      bigint,
    source      text,
    geom        geometry(MultiPolygon, 4326)
);

CREATE INDEX IF NOT EXISTS moscow_boundary_geom_gix
    ON osm.moscow_boundary USING gist (geom);
CREATE TABLE IF NOT EXISTS osm.cafes (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    lon              double precision,
    lat              double precision,
    tags             text,
    visible          boolean,
    addr_city        text,
    addr_country     text,
    addr_housenumber text,
    addr_postcode    text,
    addr_place       text,
    addr_street      text,
    email            text,
    name             text,
    opening_hours    text,
    operator         text,
    phone            text,
    ref              text,
    website          text,
    amenity          text,
    bar              text,
    building         text,
    building_levels  text,
    cafe             text,
    fast_food        text,
    internet_access  text,
    office           text,
    parking          text,
    source           text,
    start_date       text,
    wikipedia        text,
    library          text,
    category         text,
    likely_coffee    boolean,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS cafes_geom_gix ON osm.cafes USING gist (geom);
CREATE INDEX IF NOT EXISTS cafes_category_idx ON osm.cafes (category);
CREATE TABLE IF NOT EXISTS osm.infra_stops (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway           text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_stops_geom_gix ON osm.infra_stops USING gist (geom);

CREATE TABLE IF NOT EXISTS osm.infra_metro (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway           text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_metro_geom_gix ON osm.infra_metro USING gist (geom);

CREATE TABLE IF NOT EXISTS osm.infra_offices (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway           text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_offices_geom_gix ON osm.infra_offices USING gist (geom);

CREATE TABLE IF NOT EXISTS osm.infra_universities (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway          text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_universities_geom_gix
    ON osm.infra_universities USING gist (geom);

CREATE TABLE IF NOT EXISTS osm.infra_housing (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway           text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_housing_geom_gix ON osm.infra_housing USING gist (geom);

CREATE TABLE IF NOT EXISTS osm.infra_shops (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway           text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_shops_geom_gix ON osm.infra_shops USING gist (geom);

CREATE TABLE IF NOT EXISTS osm.infra_parks (
    osm_type         text NOT NULL,
    osm_id           bigint NOT NULL,
    name             text,
    amenity          text,
    shop             text,
    office           text,
    public_transport text,
    railway          text,
    station          text,
    subway           text,
    highway          text,
    leisure          text,
    building         text,
    operator         text,
    network          text,
    ref              text,
    geom             geometry(Geometry, 4326),
    PRIMARY KEY (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS infra_parks_geom_gix ON osm.infra_parks USING gist (geom);
-- org_key: «название | адрес» в нижнем регистре без ё; краевые пробелы удаляются при загрузке.
CREATE TABLE IF NOT EXISTS yandex.organizations (
    org_key      text PRIMARY KEY,
    name_ru      text,
    address      text,
    rubrics      text,
    review_count integer NOT NULL,
    mean_rating  double precision,
    min_rating   integer,
    max_rating   integer
);
CREATE TABLE IF NOT EXISTS yandex.reviews (
    review_id   bigserial PRIMARY KEY,
    org_key     text NOT NULL REFERENCES yandex.organizations (org_key),
    name_ru     text,
    address     text,
    rubrics     text,
    rating      integer NOT NULL,
    review_text text
);

CREATE INDEX IF NOT EXISTS reviews_org_key_idx ON yandex.reviews (org_key);
CREATE TABLE IF NOT EXISTS geocoding.cache (
    query            text NOT NULL,
    geocoder         text NOT NULL,
    status           text NOT NULL,
    lat              double precision,
    lon              double precision,
    display_name     text,
    osm_type         text,
    osm_id           bigint,
    place_class      text,
    place_type       text,
    importance       double precision,
    candidates_count integer,
    quality_score    double precision,
    quality_note     text,
    queried_at       timestamptz,
    source_license   text,
    raw              text,
    geom             geometry(Point, 4326),
    PRIMARY KEY (query, geocoder)
);

CREATE INDEX IF NOT EXISTS cache_geom_gix ON geocoding.cache USING gist (geom);
CREATE TABLE IF NOT EXISTS geocoding.resolved (
    org_key          text PRIMARY KEY REFERENCES yandex.organizations (org_key),
    name             text,
    address          text,
    review_count     integer,
    mean_rating      double precision,
    base_status      text,
    base_lat         double precision,
    base_lon         double precision,
    retry_query      text,
    retry_status     text,
    final_status     text,
    coord_source     text,
    lat              double precision,
    lon              double precision,
    display_name     text,
    osm_type         text,
    osm_id           bigint,
    quality_score    double precision,
    quality_note     text,
    candidates_count integer,
    geom             geometry(Point, 4326)
);

CREATE INDEX IF NOT EXISTS resolved_geom_gix ON geocoding.resolved USING gist (geom);
CREATE TABLE IF NOT EXISTS analysis.organization_match (
    org_key               text PRIMARY KEY REFERENCES yandex.organizations (org_key),
    name                  text,
    address               text,
    review_count          integer,
    mean_rating           double precision,
    lat                   double precision,
    lon                   double precision,
    coord_source          text,
    final_status          text,
    success_review_count  integer,
    success_mean_rating   double precision,
    success_median_rating double precision,
    success_share_ge4     double precision,
    success_share_le2     double precision,
    success_trustworthy   boolean,
    match_level           text NOT NULL,
    match_note            text,
    osm_type              text,
    osm_id                bigint,
    osm_name              text,
    osm_category          text,
    distance_m            double precision,
    name_similarity       double precision,
    candidates_count      integer,
    geom                  geometry(Point, 4326)
);

CREATE INDEX IF NOT EXISTS organization_match_geom_gix
    ON analysis.organization_match USING gist (geom);
CREATE INDEX IF NOT EXISTS organization_match_level_idx
    ON analysis.organization_match (match_level);
CREATE TABLE IF NOT EXISTS analysis.cafe_success (
    osm_type            text NOT NULL,
    osm_id              bigint NOT NULL,
    matched_orgs        integer,
    matched_org_names   text,
    strong_review_count integer,
    best_match_level    text,
    strong_mean_rating  double precision,
    strong_share_ge4    double precision,
    strong_share_le2    double precision,
    has_strong_success  boolean,
    PRIMARY KEY (osm_type, osm_id),
    FOREIGN KEY (osm_type, osm_id) REFERENCES osm.cafes (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS cafe_success_level_idx
    ON analysis.cafe_success (best_match_level);
CREATE TABLE IF NOT EXISTS meta.load_runs (
    run_id      bigserial PRIMARY KEY,
    table_name  text NOT NULL,
    source_file text,
    rows_loaded integer NOT NULL,
    loaded_at   timestamptz NOT NULL DEFAULT now()
);
-- Метрические расчёты идут через ST_Transform(geom, 32637); выражение должно
-- совпадать в индексе и в запросе, иначе GiST-индекс не применяется.
CREATE INDEX IF NOT EXISTS cafes_geom_utm_gix
    ON osm.cafes USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_stops_geom_utm_gix
    ON osm.infra_stops USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_metro_geom_utm_gix
    ON osm.infra_metro USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_offices_geom_utm_gix
    ON osm.infra_offices USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_universities_geom_utm_gix
    ON osm.infra_universities USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_housing_geom_utm_gix
    ON osm.infra_housing USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_shops_geom_utm_gix
    ON osm.infra_shops USING gist (ST_Transform(geom, 32637));
CREATE INDEX IF NOT EXISTS infra_parks_geom_utm_gix
    ON osm.infra_parks USING gist (ST_Transform(geom, 32637));
-- Остановки после объединения пар platform/stop_position; пересобирается этапом features.
CREATE TABLE IF NOT EXISTS analysis.stops_unique (
    stop_id     bigserial PRIMARY KEY,
    name        text,
    kind        text NOT NULL,
    origin      text NOT NULL,
    merged_from integer NOT NULL DEFAULT 1,
    geom        geometry(Point, 4326)
);

CREATE INDEX IF NOT EXISTS stops_unique_geom_utm_gix
    ON analysis.stops_unique USING gist (ST_Transform(geom, 32637));
CREATE TABLE IF NOT EXISTS analysis.grid_cells (
    cell_id  bigint PRIMARY KEY,
    grid_row integer NOT NULL,
    grid_col integer NOT NULL,
    area_m2  double precision NOT NULL,
    is_urban boolean NOT NULL,
    geom     geometry(Geometry, 4326)
);

CREATE INDEX IF NOT EXISTS grid_cells_geom_gix
    ON analysis.grid_cells USING gist (geom);
-- Окружение ячейки: расстояние от центра ячейки до объекта в пределах 1000 м.
CREATE TABLE IF NOT EXISTS analysis.cell_poi_distances (
    cell_id     bigint NOT NULL REFERENCES analysis.grid_cells (cell_id),
    category    text NOT NULL,
    subcategory text NOT NULL,
    weight      double precision NOT NULL DEFAULT 1,
    dist_m      double precision NOT NULL
);

CREATE INDEX IF NOT EXISTS cell_poi_distances_cell_idx
    ON analysis.cell_poi_distances (cell_id, category);
CREATE TABLE IF NOT EXISTS analysis.cell_features (
    cell_id  bigint NOT NULL REFERENCES analysis.grid_cells (cell_id),
    radius_m integer NOT NULL,
    feature  text NOT NULL,
    value    double precision,
    PRIMARY KEY (cell_id, radius_m, feature)
);

CREATE INDEX IF NOT EXISTS cell_features_feature_idx
    ON analysis.cell_features (feature, radius_m);
-- Точки привязки для RQ2: 'osm' — точка кофейни OSM, 'org' — адрес организации.
CREATE TABLE IF NOT EXISTS analysis.point_anchors (
    org_key        text NOT NULL REFERENCES yandex.organizations (org_key),
    anchor         text NOT NULL,
    cafe_osm_type  text,
    cafe_osm_id    bigint,
    geom           geometry(Point, 4326),
    PRIMARY KEY (org_key, anchor)
);

CREATE INDEX IF NOT EXISTS point_anchors_geom_utm_gix
    ON analysis.point_anchors USING gist (ST_Transform(geom, 32637));
CREATE TABLE IF NOT EXISTS analysis.point_poi_distances (
    org_key     text NOT NULL REFERENCES yandex.organizations (org_key),
    anchor      text NOT NULL,
    category    text NOT NULL,
    subcategory text NOT NULL,
    weight      double precision NOT NULL DEFAULT 1,
    dist_m      double precision NOT NULL
);

CREATE INDEX IF NOT EXISTS point_poi_distances_key_idx
    ON analysis.point_poi_distances (org_key, anchor, category);
CREATE TABLE IF NOT EXISTS analysis.point_features (
    org_key  text NOT NULL REFERENCES yandex.organizations (org_key),
    anchor   text NOT NULL,
    radius_m integer NOT NULL,
    feature  text NOT NULL,
    value    double precision,
    PRIMARY KEY (org_key, anchor, radius_m, feature)
);
-- Референс модели сходства: окружение всех существующих кофеен OSM.
CREATE TABLE IF NOT EXISTS analysis.model_reference_features (
    osm_type  text NOT NULL,
    osm_id    bigint NOT NULL,
    radius_m  integer NOT NULL,
    feature   text NOT NULL,
    value     double precision NOT NULL,
    PRIMARY KEY (osm_type, osm_id, radius_m, feature),
    FOREIGN KEY (osm_type, osm_id) REFERENCES osm.cafes (osm_type, osm_id)
);

CREATE INDEX IF NOT EXISTS model_reference_features_feature_idx
    ON analysis.model_reference_features (feature, radius_m);
CREATE TABLE IF NOT EXISTS analysis.model_calibration (
    raw_score double precision NOT NULL
);
