-- KNN baseline: ORDER BY <-> + LIMIT con GiST sobre stars.geom.
--
-- Parámetros: %(ra)s, %(dec)s, %(k)s.

SELECT source_id,
       ST_Distance(
           geom,
           ST_SetSRID(ST_MakePoint(%(ra)s, %(dec)s), 4326)::geography
       ) AS dist_m
FROM stars
ORDER BY geom <-> ST_SetSRID(ST_MakePoint(%(ra)s, %(dec)s), 4326)::geography
LIMIT %(k)s;
