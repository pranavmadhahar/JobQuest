-- 0010_resume_intelligence_results.sql
-- Append-only persistence for validated Resume Intelligence results.
--
-- One row per (run_id, execution_id). A completion hash is unique within a run,
-- so a repeated submission is idempotent while a conflicting or duplicate
-- result cannot overwrite an existing row. The complete result payload and the
-- source/audit hashes are stored for deterministic readback and verification.

CREATE TABLE IF NOT EXISTS resume_intelligence_results (
    run_id text NOT NULL,
    execution_id text NOT NULL,
    schema_version text NOT NULL,
    result_payload jsonb NOT NULL,
    result_sha256 text NOT NULL,
    completion_hash text NOT NULL,
    completion_canonicalization text NOT NULL,
    request_manifest_sha256 text NOT NULL,
    prompt_sha256 text NOT NULL,
    evidence_fingerprint text NOT NULL,
    opportunity_ids jsonb NOT NULL,
    candidate_id text NOT NULL,
    resume_reference text NOT NULL,
    supersedes_execution jsonb,
    execution_sha256 text NOT NULL,
    ledger_sha256 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, execution_id),
    CONSTRAINT resume_intelligence_results_completion_unique
        UNIQUE (run_id, completion_hash),
    CONSTRAINT resume_intelligence_results_run_execution_nonblank
        CHECK (btrim(run_id) <> '' AND btrim(execution_id) <> ''),
    CONSTRAINT resume_intelligence_results_schema_nonblank
        CHECK (btrim(schema_version) <> ''),
    CONSTRAINT resume_intelligence_results_result_sha256_format
        CHECK (result_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT resume_intelligence_results_completion_hash_format
        CHECK (completion_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT resume_intelligence_results_completion_canonicalization_nonblank
        CHECK (btrim(completion_canonicalization) <> ''),
    CONSTRAINT resume_intelligence_results_request_hashes_nonblank
        CHECK (
            btrim(request_manifest_sha256) <> ''
            AND btrim(prompt_sha256) <> ''
            AND btrim(evidence_fingerprint) <> ''
        ),
    CONSTRAINT resume_intelligence_results_opportunity_ids_array
        CHECK (jsonb_typeof(opportunity_ids) = 'array'),
    CONSTRAINT resume_intelligence_results_payload_object
        CHECK (jsonb_typeof(result_payload) = 'object'),
    CONSTRAINT resume_intelligence_results_supersedes_object
        CHECK (
            supersedes_execution IS NULL
            OR jsonb_typeof(supersedes_execution) = 'object'
        ),
    CONSTRAINT resume_intelligence_results_execution_sha256_format
        CHECK (execution_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT resume_intelligence_results_ledger_sha256_format
        CHECK (ledger_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT resume_intelligence_results_candidate_nonblank
        CHECK (btrim(candidate_id) <> '' AND btrim(resume_reference) <> '')
);

CREATE INDEX IF NOT EXISTS resume_intelligence_results_completion_hash_idx
    ON resume_intelligence_results (run_id, completion_hash);

-- Enforce append-only behaviour at the database level. The persistence layer
-- is insert-only, but the table owner must not be able to overwrite or remove
-- a committed result through an ordinary statement.
CREATE OR REPLACE FUNCTION resume_intelligence_results_append_only()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION
        'resume_intelligence_results is append-only; % is not permitted',
        TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

CREATE TRIGGER resume_intelligence_results_no_update_or_delete
BEFORE UPDATE OR DELETE ON resume_intelligence_results
FOR EACH ROW
EXECUTE FUNCTION resume_intelligence_results_append_only();