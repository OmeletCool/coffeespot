-- Объекты вокруг точки и ближайшая остановка для приложения.
-- Функции идемпотентны и применяются вместе с этапом model.

CREATE OR REPLACE FUNCTION analysis.point_nearby(
    p_lat double precision,
    p_lon double precision,
    p_radius double precision
)
RETURNS TABLE (
    category text,
    subcategory text,
    name text,
    dist_m double precision,
    lat double precision,
    lon double precision
)
LANGUAGE sql
STABLE
AS $$
WITH center AS (
    SELECT ST_Transform(ST_SetSRID(ST_MakePoint(p_lon, p_lat), 4326), 32637) AS geom
),
nearby AS (
    SELECT
        'cafe'::text AS category,
        COALESCE(NULLIF(lower(trim(COALESCE(c.category, ''))), ''), 'unknown') AS subcategory,
        COALESCE(c.name, '') AS name,
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom) AS dist_m,
        g.geom
    FROM osm.cafes c
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(c.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(c.geom)
            WHEN GeometryType(c.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(c.geom, 0.5)
            ELSE c.geom
        END AS geom
    ) AS g
    WHERE c.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(c.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'stop'::text,
        s.kind,
        COALESCE(s.name, ''),
        ST_Distance(ST_Transform(s.geom, 32637), ctr.geom),
        s.geom
    FROM analysis.stops_unique s
    CROSS JOIN center ctr
    WHERE s.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(s.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'metro'::text,
        CASE
            WHEN lower(trim(COALESCE(m.railway, ''))) = 'subway_entrance' THEN 'entrance'
            WHEN lower(trim(COALESCE(m.station, ''))) = 'subway' THEN 'station'
            ELSE 'other'
        END,
        COALESCE(m.name, ''),
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom),
        g.geom
    FROM osm.infra_metro m
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(m.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(m.geom)
            WHEN GeometryType(m.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(m.geom, 0.5)
            ELSE m.geom
        END AS geom
    ) AS g
    WHERE m.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(m.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'shop'::text,
        COALESCE(NULLIF(lower(trim(COALESCE(s.shop, ''))), ''), 'other'),
        COALESCE(s.name, ''),
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom),
        g.geom
    FROM osm.infra_shops s
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(s.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(s.geom)
            WHEN GeometryType(s.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(s.geom, 0.5)
            ELSE s.geom
        END AS geom
    ) AS g
    WHERE s.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(s.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'office'::text,
        COALESCE(NULLIF(lower(trim(COALESCE(o.office, ''))), ''), 'other'),
        COALESCE(o.name, ''),
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom),
        g.geom
    FROM osm.infra_offices o
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(o.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(o.geom)
            WHEN GeometryType(o.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(o.geom, 0.5)
            ELSE o.geom
        END AS geom
    ) AS g
    WHERE o.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(o.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'education'::text,
        COALESCE(NULLIF(lower(trim(COALESCE(u.amenity, ''))), ''), 'other'),
        COALESCE(u.name, ''),
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom),
        g.geom
    FROM osm.infra_universities u
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(u.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(u.geom)
            WHEN GeometryType(u.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(u.geom, 0.5)
            ELSE u.geom
        END AS geom
    ) AS g
    WHERE u.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(u.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'green'::text,
        COALESCE(NULLIF(lower(trim(COALESCE(p.leisure, ''))), ''), 'other'),
        COALESCE(p.name, ''),
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom),
        g.geom
    FROM osm.infra_parks p
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(p.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(p.geom)
            WHEN GeometryType(p.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(p.geom, 0.5)
            ELSE p.geom
        END AS geom
    ) AS g
    WHERE p.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(p.geom, 32637), ctr.geom, p_radius)
    UNION ALL
    SELECT
        'housing'::text,
        'building'::text,
        COALESCE(h.name, ''),
        ST_Distance(ST_Transform(g.geom, 32637), ctr.geom),
        g.geom
    FROM osm.infra_housing h
    CROSS JOIN center ctr
    CROSS JOIN LATERAL (
        SELECT CASE
            WHEN GeometryType(h.geom) IN ('POLYGON', 'MULTIPOLYGON')
                THEN ST_PointOnSurface(h.geom)
            WHEN GeometryType(h.geom) = 'LINESTRING'
                THEN ST_LineInterpolatePoint(h.geom, 0.5)
            ELSE h.geom
        END AS geom
    ) AS g
    WHERE h.geom IS NOT NULL
      AND ST_DWithin(ST_Transform(h.geom, 32637), ctr.geom, p_radius)
)
SELECT
    nearby.category,
    nearby.subcategory,
    nearby.name,
    nearby.dist_m,
    ST_Y(nearby.geom) AS lat,
    ST_X(nearby.geom) AS lon
FROM nearby
ORDER BY nearby.category, nearby.dist_m
$$;

CREATE OR REPLACE FUNCTION analysis.nearest_stop(
    p_lat double precision,
    p_lon double precision,
    p_max_dist double precision DEFAULT 1000
)
RETURNS TABLE (
    name text,
    kind text,
    dist_m double precision,
    lat double precision,
    lon double precision
)
LANGUAGE sql
STABLE
AS $$
WITH center AS (
    SELECT ST_Transform(ST_SetSRID(ST_MakePoint(p_lon, p_lat), 4326), 32637) AS geom
)
SELECT
    COALESCE(s.name, ''),
    s.kind,
    ST_Distance(ST_Transform(s.geom, 32637), ctr.geom) AS dist_m,
    ST_Y(s.geom) AS lat,
    ST_X(s.geom) AS lon
FROM analysis.stops_unique s
CROSS JOIN center ctr
WHERE s.geom IS NOT NULL
  AND ST_DWithin(ST_Transform(s.geom, 32637), ctr.geom, p_max_dist)
ORDER BY ST_Distance(ST_Transform(s.geom, 32637), ctr.geom)
LIMIT 1
$$;
