-- Setup de count_per_region: tabla `regions` con 12 caps esféricos de
-- 15° de radio, centrados en los pixels de HEALPix Nside=1 (4 al norte
-- a Dec=+41.81°, 4 ecuatoriales, 4 al sur).
--
-- Caps (bordes curvos) en lugar de franjas en RA constante: estas
-- últimas darían ventaja artificial a la cuadrícula. Idempotente
-- (DROP + CREATE); fuera del cronómetro de los benchmarks.

DROP TABLE IF EXISTS regions CASCADE;

CREATE TABLE regions (
    region_id INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL
);

-- 12 centros HEALPix Nside=1; 15° ≈ 1.67 Mm de radio.
INSERT INTO regions (region_id, name, geom)
SELECT
    centers.region_id,
    centers.name,
    ST_Multi(
        ST_Buffer(
            ST_SetSRID(ST_MakePoint(centers.ra, centers.dec), 4326)::geography,
            15.0 * 111320.0   -- 15° de radio (~1.67 Mm)
        )::geometry
    )::geometry(MultiPolygon, 4326) AS geom
FROM (VALUES
    (0,  'cap_N1', 45.0,   41.8103),
    (1,  'cap_N2', 135.0,  41.8103),
    (2,  'cap_N3', 225.0,  41.8103),
    (3,  'cap_N4', 315.0,  41.8103),
    (4,  'cap_E1', 0.0,    0.0),
    (5,  'cap_E2', 90.0,   0.0),
    (6,  'cap_E3', 180.0,  0.0),
    (7,  'cap_E4', 270.0,  0.0),
    (8,  'cap_S1', 45.0,  -41.8103),
    (9,  'cap_S2', 135.0, -41.8103),
    (10, 'cap_S3', 225.0, -41.8103),
    (11, 'cap_S4', 315.0, -41.8103)
) AS centers(region_id, name, ra, dec);

CREATE INDEX regions_geom_gist ON regions USING GIST (geom);

ANALYZE regions;
