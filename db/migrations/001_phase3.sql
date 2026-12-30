-- Phase 3 changes for databases created before init.sql included them.
-- Safe to run more than once.
BEGIN;

-- The current Overture schema has "taxonomy" and no "categories" column.
ALTER TABLE raw_overture_poi ADD COLUMN IF NOT EXISTS taxonomy jsonb;

CREATE TABLE IF NOT EXISTS stg_poi_norm (
    source    text,   -- 'osm' or 'overture'
    source_id text,   -- osm_id or overture_id
    category  text CHECK (category IN ('cafe', 'pharmacy', 'gym')),
    name_raw  text,
    name_norm text,
    brand     text,
    is_chain  boolean,
    geom      geometry(Point, 4326),
    PRIMARY KEY (source, source_id)
);
COMMENT ON TABLE stg_poi_norm IS 'Phase 3: filled by normalize.py, one row per source place';

CREATE INDEX IF NOT EXISTS stg_poi_norm_geom_idx ON stg_poi_norm USING gist (geom);

COMMIT;
