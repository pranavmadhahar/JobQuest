-- Forward-only hardening: ensure the raw_listing -> opportunity foreign key
-- exists. This migration is idempotent and safe for:
--   * fresh installs, where 0001_init.sql already created and validated the
--     constraint; and
--   * databases where 0001 is recorded but the constraint is missing or not
--     validated.
--
-- 0001_init.sql is intentionally not modified. If the constraint is absent,
-- it is added NOT VALID so the schema change does not scan or block on
-- existing rows; the following statement validates it in the same migration
-- transaction. Invalid existing data therefore fails the migration and rolls
-- it back rather than leaving a silently unvalidated constraint.

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'raw_listings_linked_opportunity_fk'
          AND conrelid = 'raw_listings'::regclass
    ) THEN
        ALTER TABLE raw_listings
            ADD CONSTRAINT raw_listings_linked_opportunity_fk
            FOREIGN KEY (linked_opportunity_id)
            REFERENCES opportunities(opportunity_id)
            ON DELETE RESTRICT
            NOT VALID;
    END IF;
END
$$;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'raw_listings_linked_opportunity_fk'
          AND conrelid = 'raw_listings'::regclass
          AND NOT convalidated
    ) THEN
        ALTER TABLE raw_listings
            VALIDATE CONSTRAINT raw_listings_linked_opportunity_fk;
    END IF;
END
$$;
