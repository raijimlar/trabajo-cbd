-- Densidad estelar por celda: COUNT(*) GROUP BY cell_id.
-- {cell_col} se sustituye con str.format en benchmark.py.

SELECT {cell_col} AS cell_id, COUNT(*) AS n_stars
FROM stars
WHERE {cell_col} IS NOT NULL
GROUP BY {cell_col};
