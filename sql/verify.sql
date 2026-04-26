-- Verificación post-carga: conteos, validez de geometrías, NULLs en
-- cell_ids, top de celdas densas y rangos de área.

\echo '=== 1. Total de estrellas ==='
SELECT COUNT(*) AS n_stars FROM stars;

\echo ''
\echo '=== 2. Número de celdas por tabla ==='
SELECT 'cells_grid_coarse' AS tabla, COUNT(*) AS n FROM cells_grid_coarse
UNION ALL SELECT 'cells_grid_medium', COUNT(*) FROM cells_grid_medium
UNION ALL SELECT 'cells_grid_fine',   COUNT(*) FROM cells_grid_fine
UNION ALL SELECT 'cells_h3_coarse',   COUNT(*) FROM cells_h3_coarse
UNION ALL SELECT 'cells_h3_medium',   COUNT(*) FROM cells_h3_medium
UNION ALL SELECT 'cells_h3_fine',     COUNT(*) FROM cells_h3_fine
UNION ALL SELECT 'cells_hp_coarse',   COUNT(*) FROM cells_hp_coarse
UNION ALL SELECT 'cells_hp_medium',   COUNT(*) FROM cells_hp_medium
UNION ALL SELECT 'cells_hp_fine',     COUNT(*) FROM cells_hp_fine
ORDER BY tabla;

\echo ''
\echo '=== 3. Validez de las geometrías (debe ser 100% válidas) ==='
SELECT 'cells_grid_medium' AS tabla,
       COUNT(*) FILTER (WHERE ST_IsValid(geom)) AS validas,
       COUNT(*) AS total
FROM cells_grid_medium
UNION ALL
SELECT 'cells_h3_medium',
       COUNT(*) FILTER (WHERE ST_IsValid(geom)),
       COUNT(*)
FROM cells_h3_medium
UNION ALL
SELECT 'cells_hp_medium',
       COUNT(*) FILTER (WHERE ST_IsValid(geom)),
       COUNT(*)
FROM cells_hp_medium;

\echo ''
\echo '=== 4. Consistencia: suma de conteos por celda == COUNT(*) (res media) ==='
SELECT 'grid_medium' AS teselacion,
       (SELECT SUM(c) FROM (SELECT COUNT(*) AS c FROM stars GROUP BY grid_r_medium) s) AS suma,
       (SELECT COUNT(*) FROM stars) AS total
UNION ALL
SELECT 'h3_medium',
       (SELECT SUM(c) FROM (SELECT COUNT(*) AS c FROM stars GROUP BY h3_r_medium) s),
       (SELECT COUNT(*) FROM stars)
UNION ALL
SELECT 'hp_medium',
       (SELECT SUM(c) FROM (SELECT COUNT(*) AS c FROM stars GROUP BY hp_r_medium) s),
       (SELECT COUNT(*) FROM stars);

\echo ''
\echo '=== 5. NULLs en las columnas cell_id ==='
SELECT
    COUNT(*) FILTER (WHERE grid_r_coarse IS NULL) AS grid_coarse_null,
    COUNT(*) FILTER (WHERE h3_r_medium   IS NULL) AS h3_medium_null,
    COUNT(*) FILTER (WHERE hp_r_coarse   IS NULL) AS hp_coarse_null
FROM stars;

\echo ''
\echo '=== 6. Top 5 celdas más densas a resolución media (una por teselación) ==='
\echo '-- grid --'
SELECT grid_r_medium AS cell_id, COUNT(*) AS n_stars
FROM stars WHERE grid_r_medium IS NOT NULL
GROUP BY grid_r_medium ORDER BY n_stars DESC LIMIT 5;

\echo '-- h3 --'
SELECT h3_r_medium AS cell_id, COUNT(*) AS n_stars
FROM stars WHERE h3_r_medium IS NOT NULL
GROUP BY h3_r_medium ORDER BY n_stars DESC LIMIT 5;

\echo '-- hp --'
SELECT hp_r_medium AS cell_id, COUNT(*) AS n_stars
FROM stars WHERE hp_r_medium IS NOT NULL
GROUP BY hp_r_medium ORDER BY n_stars DESC LIMIT 5;

\echo ''
\echo '=== 7. Rango de area_m2 por teselación a res media ==='
SELECT 'grid_medium' AS tabla,
       ROUND(MIN(area_m2)::numeric) AS min_m2,
       ROUND(AVG(area_m2)::numeric) AS avg_m2,
       ROUND(MAX(area_m2)::numeric) AS max_m2
FROM cells_grid_medium
UNION ALL
SELECT 'h3_medium',
       ROUND(MIN(area_m2)::numeric),
       ROUND(AVG(area_m2)::numeric),
       ROUND(MAX(area_m2)::numeric)
FROM cells_h3_medium
UNION ALL
SELECT 'hp_medium',
       ROUND(MIN(area_m2)::numeric),
       ROUND(AVG(area_m2)::numeric),
       ROUND(MAX(area_m2)::numeric)
FROM cells_hp_medium;
