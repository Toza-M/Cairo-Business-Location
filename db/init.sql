-- Full schema. Runs once, when the database volume is empty.
-- All geometry is EPSG:4326. Unknown values are stored as NULL.

CREATE EXTENSION IF NOT EXISTS postgis;

-- Raw layer: untouched source rows ------------------------------------------

CREATE TABLE raw_osm_poi (
    osm_id   bigint,   -- unique only together with osm_type
    osm_type text,
    tags     jsonb,
    geom     geometry(Geometry, 4326)   -- points, or polygons for buildings
);
COMMENT ON TABLE raw_osm_poi IS 'Phase 3: filled by ingest_osm.py';

CREATE TABLE raw_overture_poi (
    overture_id text,
    names       jsonb,
    categories  jsonb,  -- older Overture schema; NULL for current files
    taxonomy    jsonb,  -- replaces categories in the current schema
    brand       text,
    source      text,   -- licences differ per source, so keep it on every row
    confidence  double precision,   -- Overture's score that the place exists, 0 to 1
    geom        geometry(Geometry, 4326)
);
COMMENT ON TABLE raw_overture_poi IS 'Phase 3: filled by ingest_overture.py';

-- Staging layer -------------------------------------------------------------

CREATE TABLE stg_population_hex (
    hex_id     text PRIMARY KEY,
    population double precision
);
COMMENT ON TABLE stg_population_hex IS 'Phase 3: filled by ingest_population.py';

CREATE TABLE stg_poi_norm (
    source      text,   -- 'osm' or 'overture'
    source_id   text,   -- 'node/123' for OSM, overture_id for Overture
    category    text CHECK (category IN ('cafe', 'pharmacy', 'gym')),
    name_raw    text,
    name_norm   text,
    brand       text,
    is_chain    boolean,
    chain_basis text,   -- 'brand', 'repeat', or NULL when not a chain
    confidence  double precision,   -- Overture only
    geom        geometry(Point, 4326),
    PRIMARY KEY (source, source_id)
);
COMMENT ON TABLE stg_poi_norm IS 'Phase 3: filled by normalize.py, one row per source place';

-- Core layer ----------------------------------------------------------------

CREATE TABLE dim_hex (
    hex_id      text PRIMARY KEY,   -- H3 cell, resolution 8
    district    text,
    governorate text,
    population  double precision,
    geom        geometry(Polygon, 4326)
);
COMMENT ON TABLE dim_hex IS 'Phase 4: filled by build_hex.py';

CREATE TABLE poi (
    poi_id      bigserial PRIMARY KEY,
    category    text CHECK (category IN ('cafe', 'pharmacy', 'gym')),
    name_raw    text,
    name_norm   text,
    is_chain    boolean,
    chain_basis text,   -- 'brand', 'repeat', or NULL when not a chain
    osm_ref     text,   -- 'node/123'; NULL when the place is only in Overture
    overture_id text,   -- NULL when the place is only in OSM
    source      text,   -- 'osm', 'overture' or 'both'
    confidence  double precision,   -- Overture only
    low_confidence boolean,   -- only in Overture, with confidence below 0.5
    hex_id      text,
    geom        geometry(Point, 4326)
);
COMMENT ON TABLE poi IS 'Phase 4: filled by dedupe.py, one row per real place';

CREATE TABLE dedupe_audit (
    audit_id     bigserial PRIMARY KEY,
    osm_ref      text,
    overture_id  text,
    category     text,
    distance_m   double precision,
    name_score   double precision,   -- 0 to 100; NULL when a name is missing
    match_reason text   -- 'name', 'brand', 'alias' or 'close_unnamed'
);
COMMENT ON TABLE dedupe_audit IS 'Phase 4: filled by dedupe.py, one row per merged pair';

-- ring1_* and ring2_* are sums over the hexagon plus its H3 neighbours.
-- _hc = high confidence: the same counts without low-confidence places.
CREATE TABLE fact_hex_category (
    hex_id            text,
    category          text,
    n_total           int,
    n_chain           int,
    n_independent     int,
    ring1_total       int,
    ring1_chain       int,
    ring1_independent int,
    ring1_population  double precision,
    ring2_total       int,
    ring2_chain       int,
    ring2_independent int,
    ring2_population  double precision,
    n_total_hc           int,
    n_chain_hc           int,
    n_independent_hc     int,
    ring1_total_hc       int,
    ring1_chain_hc       int,
    ring1_independent_hc int,
    ring2_total_hc       int,
    ring2_chain_hc       int,
    ring2_independent_hc int,
    PRIMARY KEY (hex_id, category)
);
COMMENT ON TABLE fact_hex_category IS 'Phase 4: filled by aggregate.py';

-- Indexes -------------------------------------------------------------------

CREATE INDEX raw_osm_poi_geom_idx      ON raw_osm_poi      USING gist (geom);
CREATE INDEX raw_overture_poi_geom_idx ON raw_overture_poi USING gist (geom);
CREATE INDEX stg_poi_norm_geom_idx     ON stg_poi_norm     USING gist (geom);
CREATE INDEX dim_hex_geom_idx          ON dim_hex          USING gist (geom);
CREATE INDEX poi_geom_idx              ON poi              USING gist (geom);

CREATE INDEX poi_hex_id_idx       ON poi (hex_id);
CREATE INDEX poi_category_idx     ON poi (category);
CREATE INDEX dim_hex_district_idx ON dim_hex (district);
