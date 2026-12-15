-- Признаки окружения для сетки и точек RQ2; выполняется этапом features после grid.
-- Радиусы 300/500/1000 м; radius_m = 0 — расстояние до объекта или признак ячейки.

TRUNCATE TABLE analysis.stops_unique RESTART IDENTITY;

INSERT INTO analysis.stops_unique (name, kind, origin, merged_from, geom)
SELECT
    s.name,
    CASE
        WHEN lower(trim(COALESCE(s.railway, ''))) IN ('tram_stop', 'stop') THEN 'tram'
        WHEN lower(trim(COALESCE(s.railway, ''))) IN ('halt', 'platform', 'station') THEN 'rail'
        ELSE 'bus'
    END AS kind,
    CASE
        WHEN lower(trim(COALESCE(s.public_transport, ''))) = 'platform' THEN 'platform'
        WHEN lower(trim(COALESCE(s.public_transport, ''))) = 'stop_position' THEN 'stop_position'
        ELSE 'single'
    END AS origin,
    CASE
        WHEN lower(trim(COALESCE(s.public_transport, ''))) = 'platform' THEN (
            SELECT count(*)
            FROM osm.infra_stops q
            WHERE q.geom IS NOT NULL
              AND lower(trim(COALESCE(q.public_transport, ''))) = 'stop_position'
              AND ST_DWithin(
                  ST_Transform(q.geom, 32637),
                  ST_Transform(s.geom, 32637),
                  30
              )
              AND (
                  lower(trim(COALESCE(q.name, ''))) = lower(trim(COALESCE(s.name, '')))
                  OR COALESCE(trim(q.name), '') = ''
                  OR COALESCE(trim(s.name), '') = ''
              )
        )
        ELSE 1
    END AS merged_from,
    CASE
        WHEN GeometryType(s.geom) IN ('POLYGON', 'MULTIPOLYGON')
            THEN ST_PointOnSurface(s.geom)
        WHEN GeometryType(s.geom) = 'LINESTRING' THEN ST_LineInterpolatePoint(s.geom, 0.5)
        ELSE ST_Centroid(s.geom)
    END AS geom
FROM osm.infra_stops s
WHERE s.geom IS NOT NULL
  AND NOT (
      lower(trim(COALESCE(s.public_transport, ''))) = 'stop_position'
      AND EXISTS (
          SELECT 1
          FROM osm.infra_stops p
          WHERE p.geom IS NOT NULL
            AND lower(trim(COALESCE(p.public_transport, ''))) = 'platform'
            AND ST_DWithin(
                ST_Transform(p.geom, 32637),
                ST_Transform(s.geom, 32637),
                30
            )
            AND (
                lower(trim(COALESCE(p.name, ''))) = lower(trim(COALESCE(s.name, '')))
                OR COALESCE(trim(p.name), '') = ''
                OR COALESCE(trim(s.name), '') = ''
            )
      )
  );

CREATE OR REPLACE VIEW analysis.v_poi_cafe AS
SELECT
    osm_type,
    osm_id,
    COALESCE(NULLIF(lower(trim(COALESCE(category, ''))), ''), 'unknown') AS subcategory,
    geom
FROM osm.cafes
WHERE geom IS NOT NULL;

CREATE OR REPLACE VIEW analysis.v_poi_stop AS
SELECT kind AS subcategory, geom
FROM analysis.stops_unique
WHERE geom IS NOT NULL;

CREATE OR REPLACE VIEW analysis.v_poi_metro AS
SELECT
    CASE
        WHEN lower(trim(COALESCE(railway, ''))) = 'subway_entrance' THEN 'entrance'
        WHEN lower(trim(COALESCE(station, ''))) = 'subway' THEN 'station'
        ELSE 'other'
    END AS subcategory,
    geom
FROM osm.infra_metro
WHERE geom IS NOT NULL;

CREATE OR REPLACE VIEW analysis.v_poi_shop AS
SELECT
    CASE
        WHEN x.shop IN ('convenience', 'supermarket', 'greengrocer', 'butcher',
                        'seafood', 'bakery', 'confectionery', 'food') THEN 'grocery'
        WHEN x.shop IN ('alcohol', 'wine') THEN 'alcohol'
        WHEN x.shop IN ('outpost', 'parcel_locker') THEN 'pickup'
        WHEN x.shop IN ('beauty', 'hairdresser', 'cosmetics', 'massage') THEN 'beauty'
        WHEN x.shop IN ('clothes', 'shoes', 'tailor', 'fabric') THEN 'clothes'
        WHEN x.shop IN ('chemist', 'pharmacy', 'medical_supply') THEN 'pharmacy'
        WHEN x.shop IN ('mobile_phone', 'electronics') THEN 'electronics'
        WHEN x.shop = 'florist' THEN 'florist'
        WHEN x.shop IN ('hardware', 'doityourself', 'houseware', 'furniture',
                        'kitchen', 'interior_decoration') THEN 'household'
        WHEN x.shop IN ('car_repair', 'car', 'car_parts') THEN 'auto'
        ELSE 'other'
    END AS subcategory,
    x.geom
FROM (
    SELECT lower(trim(COALESCE(shop, ''))) AS shop, geom
    FROM osm.infra_shops
    WHERE geom IS NOT NULL
) AS x;

CREATE OR REPLACE VIEW analysis.v_poi_office AS
SELECT
    CASE
        WHEN x.office IN ('government', 'diplomatic', 'political_party',
                          'quango', 'administrative') THEN 'government'
        WHEN x.office IN ('insurance', 'lawyer', 'notary', 'estate_agent',
                          'property_management', 'bank', 'financial',
                          'financial_advisor', 'accountant') THEN 'finance'
        WHEN x.office IN ('company', 'it', 'telecommunication', 'research',
                          'logistics', 'coworking', 'association', 'ngo',
                          'advertising_agency', 'consulting',
                          'construction_company', 'engineer', 'architect',
                          'security', 'employment_agency', 'travel_agent',
                          'newspaper', 'publisher', 'news_agency',
                          'educational_institution', 'yes') THEN 'corporate'
        ELSE 'other'
    END AS subcategory,
    x.geom
FROM (
    SELECT lower(trim(COALESCE(office, ''))) AS office, geom
    FROM osm.infra_offices
    WHERE geom IS NOT NULL
) AS x;

CREATE OR REPLACE VIEW analysis.v_poi_education AS
SELECT
    COALESCE(NULLIF(lower(trim(COALESCE(amenity, ''))), ''), 'other') AS subcategory,
    geom
FROM osm.infra_universities
WHERE geom IS NOT NULL;

-- Площадь застройки нужна как прокси численности населения вокруг точки.
CREATE OR REPLACE VIEW analysis.v_poi_housing AS
SELECT
    'building'::text AS subcategory,
    ST_Area(ST_Transform(geom, 32637)) AS weight,
    geom
FROM osm.infra_housing
WHERE geom IS NOT NULL;

CREATE OR REPLACE VIEW analysis.v_poi_green AS
SELECT
    COALESCE(NULLIF(lower(trim(COALESCE(leisure, ''))), ''), 'other') AS subcategory,
    geom
FROM osm.infra_parks
WHERE geom IS NOT NULL;

DELETE FROM analysis.point_features;
DELETE FROM analysis.point_poi_distances;
DELETE FROM analysis.point_anchors;
DELETE FROM analysis.cell_features;
DELETE FROM analysis.cell_poi_distances;
INSERT INTO analysis.point_anchors (org_key, anchor, cafe_osm_type, cafe_osm_id, geom)
SELECT
    m.org_key,
    'osm',
    m.osm_type,
    m.osm_id,
    CASE
        WHEN GeometryType(c.geom) IN ('POLYGON', 'MULTIPOLYGON')
            THEN ST_PointOnSurface(c.geom)
        ELSE c.geom
    END
FROM analysis.organization_match m
JOIN osm.cafes c
  ON c.osm_type = m.osm_type AND c.osm_id = m.osm_id
WHERE m.match_level IN ('exact', 'high')
  AND c.geom IS NOT NULL;

INSERT INTO analysis.point_anchors (org_key, anchor, cafe_osm_type, cafe_osm_id, geom)
SELECT
    m.org_key,
    'org',
    m.osm_type,
    m.osm_id,
    ST_SetSRID(ST_MakePoint(m.lon, m.lat), 4326)
FROM analysis.organization_match m
WHERE m.match_level IN ('exact', 'high')
  AND m.lon IS NOT NULL
  AND m.lat IS NOT NULL;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'cafe', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_cafe p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'stop', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_stop p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'metro', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_metro p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'shop', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_shop p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;
INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'office', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_office p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'education', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_education p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'housing', 'building',
       ST_Area(ST_Transform(o.geom, 32637)),
       ST_Distance(ST_Transform(o.geom, 32637), c.center_utm)
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.geom
    FROM osm.infra_housing p
    WHERE p.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;

INSERT INTO analysis.cell_poi_distances (cell_id, category, subcategory, weight, dist_m)
WITH centers AS MATERIALIZED (
    SELECT cell_id, ST_Transform(ST_PointOnSurface(geom), 32637) AS center_utm
    FROM analysis.grid_cells
)
SELECT c.cell_id, 'green', o.subcategory, 1.0, o.dist_m
FROM centers c
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), c.center_utm) AS dist_m
    FROM analysis.v_poi_green p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.center_utm, 1000)
) AS o;
INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, cafe_osm_type, cafe_osm_id,
           ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'cafe', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.osm_type, p.osm_id, p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_cafe p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
      AND NOT (p.osm_type = a.cafe_osm_type AND p.osm_id = a.cafe_osm_id)
) AS o;

INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'stop', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_stop p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;

INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'metro', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_metro p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;

INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'shop', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_shop p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;
INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'office', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_office p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;

INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'education', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_education p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;

INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'housing', 'building',
       ST_Area(ST_Transform(o.geom, 32637)),
       ST_Distance(ST_Transform(o.geom, 32637), a.center_utm)
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.geom
    FROM osm.infra_housing p
    WHERE p.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;

INSERT INTO analysis.point_poi_distances (org_key, anchor, category, subcategory, weight, dist_m)
WITH anchors AS MATERIALIZED (
    SELECT org_key, anchor, ST_Transform(geom, 32637) AS center_utm
    FROM analysis.point_anchors
)
SELECT a.org_key, a.anchor, 'green', o.subcategory, 1.0, o.dist_m
FROM anchors a
CROSS JOIN LATERAL (
    SELECT p.subcategory,
           ST_Distance(ST_Transform(p.geom, 32637), a.center_utm) AS dist_m
    FROM analysis.v_poi_green p
    WHERE ST_DWithin(ST_Transform(p.geom, 32637), a.center_utm, 1000)
) AS o;
INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT
    d.cell_id,
    r.radius_m,
    d.category || '_' || d.subcategory,
    count(*)::double precision
FROM analysis.cell_poi_distances d
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
WHERE d.dist_m <= r.radius_m
GROUP BY d.cell_id, r.radius_m, d.category, d.subcategory;

INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT d.cell_id, r.radius_m, d.category || '_all', count(*)::double precision
FROM analysis.cell_poi_distances d
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
WHERE d.dist_m <= r.radius_m
GROUP BY d.cell_id, r.radius_m, d.category;

INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT d.cell_id, r.radius_m, 'housing_area_m2', sum(d.weight)
FROM analysis.cell_poi_distances d
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
WHERE d.dist_m <= r.radius_m
  AND d.category = 'housing'
GROUP BY d.cell_id, r.radius_m;

INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT cell_id, 0, 'dist_' || category || '_m', min(dist_m)
FROM analysis.cell_poi_distances
GROUP BY cell_id, category;

INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT
    g.cell_id,
    0,
    'cafe_cell_count',
    (
        SELECT count(*)
        FROM osm.cafes o
        WHERE o.geom IS NOT NULL
          AND ST_Intersects(
              ST_Transform(o.geom, 32637),
              ST_Transform(g.geom, 32637)
          )
    )::double precision
FROM analysis.grid_cells g;

-- Плотность на км²: счётчик в круге радиуса 500 м делится на площадь круга.
INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT
    cell_id,
    radius_m,
    feature || '_density_km2',
    value * 1000000.0 / (pi() * radius_m * radius_m)
FROM analysis.cell_features
WHERE radius_m = 500
  AND feature IN ('cafe_all', 'stop_all', 'metro_all', 'shop_all',
                  'office_all', 'education_all', 'housing_building', 'green_all');

INSERT INTO analysis.cell_features (cell_id, radius_m, feature, value)
SELECT c.cell_id, r.radius_m, f.feature, 0
FROM analysis.grid_cells c
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
CROSS JOIN (
    SELECT DISTINCT feature
    FROM analysis.cell_features
    WHERE radius_m IN (300, 500, 1000)
      AND NOT starts_with(feature, 'dist_')
      AND strpos(feature, 'density') = 0
) AS f
WHERE NOT EXISTS (
    SELECT 1
    FROM analysis.cell_features e
    WHERE e.cell_id = c.cell_id
      AND e.radius_m = r.radius_m
      AND e.feature = f.feature
);
INSERT INTO analysis.point_features (org_key, anchor, radius_m, feature, value)
SELECT
    d.org_key,
    d.anchor,
    r.radius_m,
    d.category || '_' || d.subcategory,
    count(*)::double precision
FROM analysis.point_poi_distances d
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
WHERE d.dist_m <= r.radius_m
GROUP BY d.org_key, d.anchor, r.radius_m, d.category, d.subcategory;

INSERT INTO analysis.point_features (org_key, anchor, radius_m, feature, value)
SELECT
    d.org_key,
    d.anchor,
    r.radius_m,
    d.category || '_all',
    count(*)::double precision
FROM analysis.point_poi_distances d
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
WHERE d.dist_m <= r.radius_m
GROUP BY d.org_key, d.anchor, r.radius_m, d.category;

INSERT INTO analysis.point_features (org_key, anchor, radius_m, feature, value)
SELECT d.org_key, d.anchor, r.radius_m, 'housing_area_m2', sum(d.weight)
FROM analysis.point_poi_distances d
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
WHERE d.dist_m <= r.radius_m
  AND d.category = 'housing'
GROUP BY d.org_key, d.anchor, r.radius_m;

INSERT INTO analysis.point_features (org_key, anchor, radius_m, feature, value)
SELECT org_key, anchor, 0, 'dist_' || category || '_m', min(dist_m)
FROM analysis.point_poi_distances
GROUP BY org_key, anchor, category;

INSERT INTO analysis.point_features (org_key, anchor, radius_m, feature, value)
SELECT a.org_key, a.anchor, r.radius_m, f.feature, 0
FROM analysis.point_anchors a
CROSS JOIN (VALUES (300), (500), (1000)) AS r(radius_m)
CROSS JOIN (
    SELECT DISTINCT feature
    FROM analysis.point_features
    WHERE radius_m IN (300, 500, 1000)
      AND NOT starts_with(feature, 'dist_')
      AND strpos(feature, 'density') = 0
) AS f
WHERE NOT EXISTS (
    SELECT 1
    FROM analysis.point_features e
    WHERE e.org_key = a.org_key
      AND e.anchor = a.anchor
      AND e.radius_m = r.radius_m
      AND e.feature = f.feature
);







