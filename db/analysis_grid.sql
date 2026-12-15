-- Сетка ячеек 500 м по границе Москвы; выполняется этапом grid.
-- Ячейки строятся в EPSG:32637, обрезаются границей и сохраняются в 4326.

DELETE FROM analysis.cell_features;
DELETE FROM analysis.cell_poi_distances;
DELETE FROM analysis.grid_cells;

-- Граница Москвы содержит ~10 тыс. вершин; пересечение каждого квадрата
-- с целым полигоном идёт миллисекунды на ячейку. ST_Subdivide режет
-- границу на части, и квадраты проверяются по GiST-индексу частей.
CREATE TEMP TABLE grid_boundary_parts ON COMMIT DROP AS
SELECT ST_Subdivide(ST_Transform(geom, 32637), 256) AS geom
FROM osm.moscow_boundary;

CREATE INDEX ON grid_boundary_parts USING gist (geom);

CREATE TEMP TABLE grid_clipped_cells ON COMMIT DROP AS
WITH squares AS (
    SELECT s.i AS grid_col,
           s.j AS grid_row,
           s.geom AS cell_utm
    FROM ST_SquareGrid(
        500,
        ST_Envelope(
            (SELECT ST_Transform(geom, 32637) FROM osm.moscow_boundary)
        )
    ) AS s
    WHERE EXISTS (
        SELECT 1 FROM grid_boundary_parts p
        WHERE ST_Intersects(p.geom, s.geom)
    )
)
SELECT sq.grid_col,
       sq.grid_row,
       ST_CollectionExtract(
           ST_Intersection(sq.cell_utm, parts.geom), 3
       ) AS geom_utm
FROM squares sq
CROSS JOIN LATERAL (
    SELECT ST_Union(p.geom) AS geom
    FROM grid_boundary_parts p
    WHERE ST_Intersects(p.geom, sq.cell_utm)
) AS parts;

INSERT INTO analysis.grid_cells (cell_id, grid_row, grid_col, area_m2, is_urban, geom)
SELECT c.grid_row::bigint * 100000 + c.grid_col::bigint AS cell_id,
       c.grid_row,
       c.grid_col,
       ST_Area(c.geom_utm) AS area_m2,
       (
           EXISTS (
               SELECT 1 FROM osm.cafes o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_stops o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_metro o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_offices o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_universities o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_housing o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_shops o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
           OR EXISTS (
               SELECT 1 FROM osm.infra_parks o
               WHERE o.geom IS NOT NULL
                 AND ST_Intersects(ST_Transform(o.geom, 32637), c.geom_utm)
           )
       ) AS is_urban,
       ST_Transform(c.geom_utm, 4326) AS geom
FROM grid_clipped_cells c
WHERE ST_Dimension(c.geom_utm) = 2
  AND ST_Area(c.geom_utm) > 0;
