-- Spatial join con agregación previa por celda: GROUP BY cell_id
-- (B-tree) y luego ST_Contains de centroides en regiones. Cuando
-- celdas << estrellas el join espacial es mucho menor; coste:
-- aproximación por centroide en celdas que crucen el borde.
--
-- {cells_table}, {cell_col}.

WITH cell_counts AS (
    SELECT {cell_col} AS cid, COUNT(*) AS n
    FROM stars
    WHERE {cell_col} IS NOT NULL
    GROUP BY {cell_col}
)
SELECT r.region_id, r.name, SUM(c.n)::bigint AS n_stars
FROM regions r
JOIN {cells_table} cells ON ST_Contains(r.geom, ST_Centroid(cells.geom))
JOIN cell_counts  c       ON c.cid = cells.cell_id
GROUP BY r.region_id, r.name
ORDER BY r.region_id;
