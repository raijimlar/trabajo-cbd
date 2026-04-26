-- Spatial join baseline: ST_Contains entre regions y stars.geom.
-- Usamos s.geom directamente (no ST_MakePoint(s.ra, s.dec)) para que
-- el planificador pueda apoyarse en el GiST de stars.geom.

SELECT r.region_id, r.name, COUNT(*) AS n_stars
FROM regions r
JOIN stars s
  ON ST_Contains(r.geom, s.geom::geometry)
GROUP BY r.region_id, r.name
ORDER BY r.region_id;
