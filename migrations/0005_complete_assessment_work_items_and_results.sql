-- 0005_complete_assessment_work_items_and_results.sql
--
-- Additive foundation for the complete-assessment invariant:
--   * durable per-opportunity/stage work items
--   * canonical assessment results, independent from work-item status
--   * protected historical assessment markers
--   * run reconciliation counts, including preserved vs newly assessed
--
-- This migration does not backfill assessments and does not invent terminal
-- outcomes.  Existing data is left untouched.  New work is stored in the new
-- tables; existing historical assessments remain protected by data supplied
-- by the run rather than being reclassified or re-assessed.
--
-- A work item marked ASSESSED is deliberately not linked to a terminal
-- assessment result.  The completion gate must join/reconcile work items to
-- assessment_results.  This separation prevents an L2 work item from implying
-- a completed job assessment when a RETAIN final or another required result
-- is still missing.

CREATE TABLE IF NOT EXISTS assessment_work_items (
    run_id text NOT NULL,
    opportunity_id text NOT NULL,
    stage text NOT NULL,
    status text NOT NULL,
    attempt_count integer NOT NULL DEFAULT 0,
    last_error text,
    blocked_reason text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    PRIMARY KEY (run_id, opportunity_id, stage),
    CONSTRAINT assessment_work_items_stage_check
        CHECK (stage IN ('L2', 'PRELIMINARY', 'FINAL')),
    CONSTRAINT assessment_work_items_status_check
        CHECK (status IN (
            'PENDING',
            'IN_PROGRESS',
            'ASSESSED',
            'PENDING_RESEARCH',
            'RETRYABLE',
            'FAILED',
            'BLOCKED',
            'UNRESOLVED_IDENTITY'
        )),
    CONSTRAINT assessment_work_items_attempt_nonnegative
        CHECK (attempt_count >= 0),
    CONSTRAINT assessment_work_items_assessed_has_completion
        CHECK (status <> 'ASSESSED' OR completed_at IS NOT NULL),
    CONSTRAINT assessment_work_items_opportunity_fk
        FOREIGN KEY (opportunity_id)
        REFERENCES opportunities(opportunity_id)
);

CREATE INDEX IF NOT EXISTS assessment_work_items_run_status_idx
    ON assessment_work_items (run_id, status);

CREATE INDEX IF NOT EXISTS assessment_work_items_opportunity_idx
    ON assessment_work_items (opportunity_id);

CREATE TABLE IF NOT EXISTS assessment_results (
    assessment_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    assessment_status text NOT NULL,
    assessment_outcome text,
    missing_information jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    assessed_at timestamptz,
    supersedes_id bigint
        REFERENCES assessment_results(assessment_id),
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT assessment_results_status_check
        CHECK (assessment_status IN (
            'NOT_ASSESSED',
            'PENDING',
            'ASSESSED',
            'FAILED',
            'BLOCKED',
            'UNRESOLVED_IDENTITY'
        )),
    CONSTRAINT assessment_results_outcome_check
        CHECK (assessment_outcome IS NULL OR assessment_outcome IN (
            'SUITABLE',
            'NOT_SUITABLE',
            'INSUFFICIENT_INFORMATION'
        )),
    CONSTRAINT assessment_results_terminal_has_outcome
        CHECK ((assessment_status = 'ASSESSED') = (assessment_outcome IS NOT NULL)),
    CONSTRAINT assessment_results_missing_information_array
        CHECK (jsonb_typeof(missing_information) = 'array'),
    CONSTRAINT assessment_results_insufficient_has_missing
        CHECK (
            assessment_outcome <> 'INSUFFICIENT_INFORMATION'
            OR jsonb_array_length(missing_information) > 0
        ),
    CONSTRAINT assessment_results_terminal_has_evidence
        CHECK (assessment_status <> 'ASSESSED' OR evidence <> '{}'::jsonb),
    CONSTRAINT assessment_results_terminal_has_assessed_at
        CHECK (assessment_status <> 'ASSESSED' OR assessed_at IS NOT NULL),
    CONSTRAINT assessment_results_no_self_supersession
        CHECK (supersedes_id IS NULL OR supersedes_id <> assessment_id),
    CONSTRAINT assessment_results_opportunity_fk
        FOREIGN KEY (opportunity_id)
        REFERENCES opportunities(opportunity_id)
);

-- Exactly one current canonical result per opportunity/candidate/policy.
CREATE UNIQUE INDEX IF NOT EXISTS assessment_results_current_scope_uidx
    ON assessment_results (opportunity_id, candidate_id, policy_id)
    WHERE is_current;

CREATE INDEX IF NOT EXISTS assessment_results_opportunity_idx
    ON assessment_results (opportunity_id, candidate_id, policy_id, assessment_id DESC);

CREATE OR REPLACE FUNCTION assessment_results_ensure_same_scope_supersession()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    old_scope record;
BEGIN
    IF NEW.supersedes_id IS NOT NULL THEN
        SELECT opportunity_id, candidate_id, policy_id
          INTO old_scope
          FROM assessment_results
         WHERE assessment_id = NEW.supersedes_id;

        IF NOT FOUND THEN
            RAISE EXCEPTION
                'assessment_results supersedes_id % does not exist',
                NEW.supersedes_id;
        END IF;

        IF old_scope.opportunity_id <> NEW.opportunity_id
           OR old_scope.candidate_id <> NEW.candidate_id
           OR old_scope.policy_id <> NEW.policy_id THEN
            RAISE EXCEPTION
                'assessment_results supersession crosses candidate/scope';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

CREATE OR REPLACE TRIGGER assessment_results_supersession_same_scope
BEFORE INSERT OR UPDATE OF supersedes_id ON assessment_results
FOR EACH ROW
EXECUTE FUNCTION assessment_results_ensure_same_scope_supersession();

CREATE TABLE IF NOT EXISTS run_protections (
    run_id text NOT NULL,
    opportunity_id text NOT NULL,
    assessment_id bigint,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, opportunity_id),
    CONSTRAINT run_protections_opportunity_fk
        FOREIGN KEY (opportunity_id)
        REFERENCES opportunities(opportunity_id)
);

CREATE INDEX IF NOT EXISTS run_protections_run_idx
    ON run_protections (run_id);

-- Counts are deliberately separate: preserved historical assessments are
-- valid assessments but are not newly assessed.  The completion gate must
-- reconcile declared population, preserved, newly assessed, terminal, pending,
-- failed, blocked, unresolved identity, duplicate/non-job/invalid, and detailed
-- final counts without collapsing preserved into newly assessed.
CREATE TABLE IF NOT EXISTS run_reconciliations (
    run_id text PRIMARY KEY,
    declared_unique_count integer NOT NULL CHECK (declared_unique_count >= 0),
    preserved_count integer NOT NULL DEFAULT 0 CHECK (preserved_count >= 0),
    newly_assessed_count integer NOT NULL DEFAULT 0 CHECK (newly_assessed_count >= 0),
    terminal_assessed_count integer NOT NULL DEFAULT 0 CHECK (terminal_assessed_count >= 0),
    pending_count integer NOT NULL DEFAULT 0 CHECK (pending_count >= 0),
    failed_count integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    blocked_count integer NOT NULL DEFAULT 0 CHECK (blocked_count >= 0),
    unresolved_identity_count integer NOT NULL DEFAULT 0
        CHECK (unresolved_identity_count >= 0),
    duplicate_nonjob_invalid_count integer NOT NULL DEFAULT 0
        CHECK (duplicate_nonjob_invalid_count >= 0),
    detailed_final_count integer NOT NULL DEFAULT 0
        CHECK (detailed_final_count >= 0),
    status text NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'IN_PROGRESS', 'COMPLETE', 'INCOMPLETE', 'FAILED')),
    metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);