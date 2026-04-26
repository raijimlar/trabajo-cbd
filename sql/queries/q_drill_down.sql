-- Drill-down sobre la jerarquía nativa de H3/HEALPix: GROUP BY hijo
-- filtrando por la columna padre (precomputadas en stars).
--
-- {parent_col}, {child_col}, {cell_type}, %(target_cell)s.

SELECT {child_col} AS cell_id, COUNT(*) AS n_stars
FROM stars
WHERE {parent_col} = %(target_cell)s::{cell_type}
  AND {child_col} IS NOT NULL
GROUP BY {child_col};
