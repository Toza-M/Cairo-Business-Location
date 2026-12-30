-- Phase 4 changes for databases created before init.sql included them.
-- Safe to run more than once.
BEGIN;

ALTER TABLE raw_overture_poi ADD COLUMN IF NOT EXISTS confidence double precision;
ALTER TABLE stg_poi_norm     ADD COLUMN IF NOT EXISTS confidence double precision;
ALTER TABLE stg_poi_norm     ADD COLUMN IF NOT EXISTS chain_basis text;
ALTER TABLE poi              ADD COLUMN IF NOT EXISTS confidence double precision;
ALTER TABLE poi              ADD COLUMN IF NOT EXISTS chain_basis text;
ALTER TABLE dedupe_audit     ADD COLUMN IF NOT EXISTS match_reason text;

-- osm_id (bigint) becomes osm_ref (text, 'node/123'), only if not done yet.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['poi', 'dedupe_audit'] LOOP
        IF EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = t AND column_name = 'osm_id') THEN
            EXECUTE format('ALTER TABLE %I RENAME COLUMN osm_id TO osm_ref', t);
            EXECUTE format('ALTER TABLE %I ALTER COLUMN osm_ref TYPE text', t);
        END IF;
    END LOOP;
END $$;

COMMIT;
