-- Drill-down para la cuadrícula: derivado vía ST_Contains porque la
-- cuadrícula NO tiene jerarquía nativa (a diferencia de H3 y HEALPix).
-- Existe para mostrar el coste de no tener jerarquía implícita: join
-- espacial vs. lookup B-tree en H3/HP.
--
-- {parent_res}, {child_res}, %(target_cell)s.

WITH parent AS (
    SELECT geom AS g
    FROM cells_grid_{parent_res}
    WHERE cell_id = %(target_cell)s::bigint
),
children AS (
    SELECT cm.cell_id
    FROM cells_grid_{child_res} cm, parent p
    WHERE ST_Contains(p.g, ST_Centroid(cm.geom))
)
SELECT c.cell_id AS cell_id, COUNT(s.source_id) AS n_stars
FROM children c
LEFT JOIN stars s ON s.grid_r_{child_res} = c.cell_id
GROUP BY c.cell_id;
