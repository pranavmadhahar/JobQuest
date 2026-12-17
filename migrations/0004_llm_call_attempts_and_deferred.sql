-- 0004_llm_call_attempts_and_deferred.sql
--
-- Preserve each provider attempt, including confirmed rate-limit deferrals.
-- Existing rows map to attempt 1 of their current call_id.

ALTER TABLE llm_calls
    ADD COLUMN provider text NOT NULL DEFAULT '',
    ADD COLUMN logical_call_id text,
    ADD COLUMN attempt integer NOT NULL DEFAULT 1,
    ADD COLUMN error_details jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN retry_after_seconds double precision,
    ADD COLUMN next_eligible_at timestamptz;

UPDATE llm_calls
SET logical_call_id = call_id
WHERE logical_call_id IS NULL;

ALTER TABLE llm_calls
    ALTER COLUMN logical_call_id SET NOT NULL,
    ADD CONSTRAINT llm_calls_attempt_positive CHECK (attempt > 0),
    ADD CONSTRAINT llm_calls_retry_after_nonnegative
        CHECK (retry_after_seconds IS NULL OR retry_after_seconds >= 0),
    ADD CONSTRAINT llm_calls_deferred_has_eligibility
        CHECK (status <> 'DEFERRED' OR next_eligible_at IS NOT NULL);

ALTER TABLE llm_calls
    DROP CONSTRAINT llm_calls_status_check,
    ADD CONSTRAINT llm_calls_status_check CHECK (status IN (
        'INTENT_PERSISTED',
        'IN_FLIGHT',
        'SUCCEEDED',
        'FAILED_KNOWN',
        'DEFERRED',
        'INTERRUPTED/UNCERTAIN',
        'INVALID_OUTPUT',
        'REJECTED',
        'CACHED_REUSED'
    ));

CREATE UNIQUE INDEX llm_calls_logical_attempt_unique
    ON llm_calls (scope, logical_call_id, attempt);

CREATE INDEX llm_calls_deferred_due_idx
    ON llm_calls (next_eligible_at)
    WHERE status = 'DEFERRED';
