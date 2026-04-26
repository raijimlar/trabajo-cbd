CREATE INDEX IF NOT EXISTS stars_geom_gist ON stars USING GIST (geom);

CREATE INDEX IF NOT EXISTS stars_grid_coarse_idx ON stars (grid_r_coarse);
CREATE INDEX IF NOT EXISTS stars_grid_medium_idx ON stars (grid_r_medium);
CREATE INDEX IF NOT EXISTS stars_grid_fine_idx   ON stars (grid_r_fine);

CREATE INDEX IF NOT EXISTS stars_h3_coarse_idx   ON stars (h3_r_coarse);
CREATE INDEX IF NOT EXISTS stars_h3_medium_idx   ON stars (h3_r_medium);
CREATE INDEX IF NOT EXISTS stars_h3_fine_idx     ON stars (h3_r_fine);

CREATE INDEX IF NOT EXISTS stars_hp_coarse_idx   ON stars (hp_r_coarse);
CREATE INDEX IF NOT EXISTS stars_hp_medium_idx   ON stars (hp_r_medium);
CREATE INDEX IF NOT EXISTS stars_hp_fine_idx     ON stars (hp_r_fine);

CREATE INDEX IF NOT EXISTS cells_grid_coarse_geom_gist ON cells_grid_coarse USING GIST (geom);
CREATE INDEX IF NOT EXISTS cells_grid_medium_geom_gist ON cells_grid_medium USING GIST (geom);
CREATE INDEX IF NOT EXISTS cells_grid_fine_geom_gist   ON cells_grid_fine   USING GIST (geom);

CREATE INDEX IF NOT EXISTS cells_h3_coarse_geom_gist ON cells_h3_coarse USING GIST (geom);
CREATE INDEX IF NOT EXISTS cells_h3_medium_geom_gist ON cells_h3_medium USING GIST (geom);
CREATE INDEX IF NOT EXISTS cells_h3_fine_geom_gist   ON cells_h3_fine   USING GIST (geom);

CREATE INDEX IF NOT EXISTS cells_hp_coarse_geom_gist ON cells_hp_coarse USING GIST (geom);
CREATE INDEX IF NOT EXISTS cells_hp_medium_geom_gist ON cells_hp_medium USING GIST (geom);
CREATE INDEX IF NOT EXISTS cells_hp_fine_geom_gist   ON cells_hp_fine   USING GIST (geom);
