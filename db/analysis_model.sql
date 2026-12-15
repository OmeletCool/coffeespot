-- Признаки окружения для модели сходства; выполняется этапом model после features.
-- Таблица референса: те же признаки, что у произвольной точки, для всех кофеен OSM.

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

CREATE OR REPLACE FUNCTION analysis.model_point_features(
    p_lat double precision,
    p_lon double precision,
    p_exclude_osm_type text DEFAULT NULL,
    p_exclude_osm_id bigint DEFAULT NULL
)
RETURNS TABLE (feature text, radius_m integer, value double precision)
LANGUAGE sql
STABLE
AS $$
WITH center AS (
    SELECT ST_Transform(ST_SetSRID(ST_MakePoint(p_lon, p_lat), 4326), 32637) AS geom
)
SELECT 'cafe_all'::text AS feature, 500::integer AS radius_m,
       count(*)::double precision AS value
FROM analysis.v_poi_cafe p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
  AND NOT (
      p_exclude_osm_type IS NOT NULL
      AND p_exclude_osm_id IS NOT NULL
      AND p.osm_type = p_exclude_osm_type
      AND p.osm_id = p_exclude_osm_id
  )
UNION ALL
SELECT 'stop_all', 500, count(*)::double precision
FROM analysis.v_poi_stop p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'metro_all', 500, count(*)::double precision
FROM analysis.v_poi_metro p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'shop_all', 500, count(*)::double precision
FROM analysis.v_poi_shop p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'office_all', 500, count(*)::double precision
FROM analysis.v_poi_office p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'education_all', 500, count(*)::double precision
FROM analysis.v_poi_education p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'green_all', 500, count(*)::double precision
FROM analysis.v_poi_green p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'housing_area_m2', 500, COALESCE(sum(p.weight), 0)::double precision
FROM analysis.v_poi_housing p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 500)
UNION ALL
SELECT 'dist_cafe_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_cafe p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
  AND NOT (
      p_exclude_osm_type IS NOT NULL
      AND p_exclude_osm_id IS NOT NULL
      AND p.osm_type = p_exclude_osm_type
      AND p.osm_id = p_exclude_osm_id
  )
UNION ALL
SELECT 'dist_stop_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_stop p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
UNION ALL
SELECT 'dist_metro_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_metro p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
UNION ALL
SELECT 'dist_shop_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_shop p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
UNION ALL
SELECT 'dist_office_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_office p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
UNION ALL
SELECT 'dist_education_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_education p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
UNION ALL
SELECT 'dist_green_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_green p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
UNION ALL
SELECT 'dist_housing_m', 0,
       COALESCE(min(ST_Distance(ST_Transform(p.geom, 32637), c.geom)), 1000.0)
FROM analysis.v_poi_housing p
CROSS JOIN center c
WHERE ST_DWithin(ST_Transform(p.geom, 32637), c.geom, 1000)
$$;

DELETE FROM analysis.model_reference_features;
WITH cafe_points AS (
    SELECT
        osm_type,
        osm_id,
        CASE
            WHEN GeometryType(geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(geom)
            ELSE geom
        END AS geom
    FROM osm.cafes
    WHERE geom IS NOT NULL
)
INSERT INTO analysis.model_reference_features (osm_type, osm_id, radius_m, feature, value)
SELECT
    cp.osm_type,
    cp.osm_id,
    f.radius_m,
    f.feature,
    f.value
FROM cafe_points cp
CROSS JOIN LATERAL analysis.model_point_features(
    ST_Y(cp.geom),
    ST_X(cp.geom),
    cp.osm_type,
    cp.osm_id
) AS f;
