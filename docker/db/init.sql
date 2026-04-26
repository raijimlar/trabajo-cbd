CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS h3;
-- h3_postgis depende de postgis_raster; CASCADE lo instala también.
CREATE EXTENSION IF NOT EXISTS h3_postgis CASCADE;
