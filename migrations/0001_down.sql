-- Destructive down migration for 0001_init.sql.
-- Only run with an explicit destructive-downgrade authorization and a tested
-- backup. This removes the V1 schema and all data.

BEGIN;

DROP TABLE IF EXISTS reference_pack_sections CASCADE;
DROP TABLE IF EXISTS reference_packs CASCADE;
DROP TABLE IF EXISTS audit_log CASCADE;
DROP TABLE IF EXISTS checklist_results CASCADE;
DROP TABLE IF EXISTS run_stages CASCADE;
DROP TABLE IF EXISTS runs CASCADE;
DROP TABLE IF EXISTS idempotency_keys CASCADE;
DROP TABLE IF EXISTS assessment_cache CASCADE;
DROP TABLE IF EXISTS llm_calls CASCADE;
DROP TABLE IF EXISTS url_verification_attempts CASCADE;
DROP TABLE IF EXISTS url_verifications CASCADE;
DROP TABLE IF EXISTS employer_research CASCADE;
DROP TABLE IF EXISTS opportunity_employers CASCADE;
DROP TABLE IF EXISTS employers CASCADE;
DROP TABLE IF EXISTS evaluation_dimensions CASCADE;
DROP TABLE IF EXISTS detailed_evaluations CASCADE;
DROP TABLE IF EXISTS screening_decisions CASCADE;
DROP TABLE IF EXISTS screening_l2_results CASCADE;
DROP TABLE IF EXISTS screening_l1_results CASCADE;
DROP TABLE IF EXISTS identity_reviews CASCADE;
DROP TABLE IF EXISTS opportunity_sources CASCADE;
DROP TABLE IF EXISTS opportunity_aliases CASCADE;
DROP TABLE IF EXISTS opportunities CASCADE;
DROP TABLE IF EXISTS raw_listings CASCADE;
DROP TABLE IF EXISTS schema_migrations CASCADE;

COMMIT;
