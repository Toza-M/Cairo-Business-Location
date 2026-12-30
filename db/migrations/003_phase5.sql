-- Phase 5 changes for databases created before init.sql included them.
-- Safe to run more than once.
BEGIN;

ALTER TABLE poi ADD COLUMN IF NOT EXISTS low_confidence boolean;

-- _hc = high confidence: the same counts without low-confidence places.
ALTER TABLE fact_hex_category
    ADD COLUMN IF NOT EXISTS n_total_hc           int,
    ADD COLUMN IF NOT EXISTS n_chain_hc           int,
    ADD COLUMN IF NOT EXISTS n_independent_hc     int,
    ADD COLUMN IF NOT EXISTS ring1_total_hc       int,
    ADD COLUMN IF NOT EXISTS ring1_chain_hc       int,
    ADD COLUMN IF NOT EXISTS ring1_independent_hc int,
    ADD COLUMN IF NOT EXISTS ring2_total_hc       int,
    ADD COLUMN IF NOT EXISTS ring2_chain_hc       int,
    ADD COLUMN IF NOT EXISTS ring2_independent_hc int;

COMMIT;
