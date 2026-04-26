-- Cone search con prefiltro por celda: restringe por cell_id (lista de
-- celdas que solapan el cono, calculada en Python con la API de cada
-- teselación) y luego aplica ST_DWithin fino.
--
-- {cell_col}, {cell_type}, %(cell_ids)s, %(ra)s, %(dec)s, %(radius_m)s.

SELECT source_id
FROM stars
WHERE {cell_col} = ANY(%(cell_ids)s::{cell_type}[])
  AND ST_DWithin(
      geom,
      ST_SetSRID(ST_MakePoint(%(ra)s, %(dec)s), 4326)::geography,
      %(radius_m)s
  );
