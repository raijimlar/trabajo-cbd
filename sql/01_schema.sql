-- Schema principal. DESTRUCTIVO: dropea y recrea las 10 tablas
-- (stars + 9 cells_<tess>_<res>).

-- stars: una fila por estrella del subconjunto de Gaia DR3.
--   geom: GENERATED desde (ra, dec).
--   <tess>_r_<res>: 9 cell_id (3 teselaciones × 3 resoluciones).
--   tipos: grid_*/hp_* = BIGINT, h3_* = H3INDEX (h3-pg).

DROP TABLE IF EXISTS stars CASCADE;

CREATE TABLE stars (
    source_id       BIGINT PRIMARY KEY,
    ra              DOUBLE PRECISION NOT NULL,
    dec             DOUBLE PRECISION NOT NULL,
    parallax        REAL,
    g_mag           REAL,
    bp_rp           REAL,
    l               REAL,
    b               REAL,
    geom            GEOGRAPHY(Point, 4326) GENERATED ALWAYS AS
                    (ST_SetSRID(ST_MakePoint(ra, dec), 4326)::geography) STORED,

    grid_r_coarse   BIGINT,
    grid_r_medium   BIGINT,
    grid_r_fine     BIGINT,

    h3_r_coarse     H3INDEX,
    h3_r_medium     H3INDEX,
    h3_r_fine       H3INDEX,

    hp_r_coarse     BIGINT,
    hp_r_medium     BIGINT,
    hp_r_fine       BIGINT
);

COMMENT ON TABLE stars IS
    'Subconjunto de gaiadr3.gaia_source con cell_id precomputados para '
    'cada teselación x resolución.';

-- Cuadrícula regular
DROP TABLE IF EXISTS cells_grid_coarse CASCADE;
CREATE TABLE cells_grid_coarse (
    cell_id   BIGINT PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
DROP TABLE IF EXISTS cells_grid_medium CASCADE;
CREATE TABLE cells_grid_medium (
    cell_id   BIGINT PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
DROP TABLE IF EXISTS cells_grid_fine CASCADE;
CREATE TABLE cells_grid_fine (
    cell_id   BIGINT PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);

-- H3
DROP TABLE IF EXISTS cells_h3_coarse CASCADE;
CREATE TABLE cells_h3_coarse (
    cell_id   H3INDEX PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
DROP TABLE IF EXISTS cells_h3_medium CASCADE;
CREATE TABLE cells_h3_medium (
    cell_id   H3INDEX PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
DROP TABLE IF EXISTS cells_h3_fine CASCADE;
CREATE TABLE cells_h3_fine (
    cell_id   H3INDEX PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);

-- HEALPix
DROP TABLE IF EXISTS cells_hp_coarse CASCADE;
CREATE TABLE cells_hp_coarse (
    cell_id   BIGINT PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
DROP TABLE IF EXISTS cells_hp_medium CASCADE;
CREATE TABLE cells_hp_medium (
    cell_id   BIGINT PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
DROP TABLE IF EXISTS cells_hp_fine CASCADE;
CREATE TABLE cells_hp_fine (
    cell_id   BIGINT PRIMARY KEY,
    geom      GEOMETRY(MultiPolygon, 4326) NOT NULL,
    area_m2   DOUBLE PRECISION NOT NULL
);
