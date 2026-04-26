-- K celdas vecinas más cercanas a una celda objetivo, con sus agregados
-- (drill-down geográfico típico de dashboards).
--
-- {cells_table}, {cell_col}, {cell_type}, %(target_cell)s, %(k)s.

WITH target_pt AS (
    SELECT ST_Centroid(geom)::geography AS pt
    FROM {cells_table}
    WHERE cell_id = %(target_cell)s::{cell_type}
),
nearby_cells AS (
    SELECT c.cell_id,
           ST_Distance(ST_Centroid(c.geom)::geography, t.pt) AS dist_m
    FROM {cells_table} c, target_pt t
    ORDER BY ST_Centroid(c.geom)::geography <-> t.pt
    LIMIT %(k)s
)
SELECT n.cell_id, n.dist_m, COUNT(s.source_id) AS n_stars
FROM nearby_cells n
LEFT JOIN stars s ON s.{cell_col} = n.cell_id
GROUP BY n.cell_id, n.dist_m
ORDER BY n.dist_m;
