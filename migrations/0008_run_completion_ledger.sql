-- 0008_run_completion_ledger.sql
--
-- Append-only completion ledger for the designated finalize/report path.
-- The ledger records the authoritative reconciliation snapshot and the
-- separate status dimensions at the moment a run is marked Completed. It is
-- intentionally insert-only: a completed run is not reopened by writing a new
-- ledger row, and a conflicting completion is rejected by the finalize gate.
--
-- This migration does not mark any existing run complete and does not alter
-- assessment work items, results, protections, or reconciliations.

CREATE TABLE IF NOT EXISTS run_completion_ledgers (
    run_id text PRIMARY KEY,
    status text NOT NULL DEFAULT 'COMPLETE'
        CHECK (status = 'COMPLETE'),
    finalized_at timestamptz NOT NULL DEFAULT now(),
    declared_unique_count integer NOT NULL CHECK (declared_unique_count >= 0),
    preserved_count integer NOT NULL CHECK (preserved_count >= 0),
    newly_assessed_count integer NOT NULL CHECK (newly_assessed_count >= 0),
    terminal_assessed_count integer NOT NULL CHECK (terminal_assessed_count >= 0),
    pending_count integer NOT NULL DEFAULT 0 CHECK (pending_count >= 0),
    failed_count integer NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    blocked_count integer NOT NULL DEFAULT 0 CHECK (blocked_count >= 0),
    unresolved_identity_count integer NOT NULL DEFAULT 0
        CHECK (unresolved_identity_count >= 0),
    duplicate_nonjob_invalid_count integer NOT NULL DEFAULT 0
        CHECK (duplicate_nonjob_invalid_count >= 0),
    detailed_final_count integer NOT NULL DEFAULT 0
        CHECK (detailed_final_count >= 0),
    assessment_status text NOT NULL DEFAULT 'COMPLETE',
    dimensions jsonb NOT NULL DEFAULT '{}'::jsonb,
    run_summary text,
    CHECK (preserved_count + newly_assessed_count = terminal_assessed_count),
    CHECK (declared_unique_count = terminal_assessed_count),
    CHECK (pending_count = 0),
    CHECK (failed_count = 0),
    CHECK (blocked_count = 0),
    CHECK (unresolved_identity_count = 0),
    CHECK (duplicate_nonjob_invalid_count = 0),
    CHECK (assessment_status = 'COMPLETE')
);

CREATE INDEX IF NOT EXISTS run_completion_ledgers_finalized_at_idx
    ON run_completion_ledgers (finalized_at);