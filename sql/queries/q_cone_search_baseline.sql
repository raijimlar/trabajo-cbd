-- Cone search baseline: ST_DWithin sobre el GiST de stars.geom.
--
-- Parámetros: %(ra)s, %(dec)s (grados), %(radius_m)s (metros).

SELECT source_id
FROM stars
WHERE ST_DWithin(
    geom,
    ST_SetSRID(ST_MakePoint(%(ra)s, %(dec)s), 4326)::geography,
    %(radius_m)s
);
