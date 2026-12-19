-- 0007_assessment_reconciliation_scope.sql
--
-- Add durable provenance to scoped work items and a distinct stage for
-- unresolved raw-listing identity reconciliation. RESOLVED closes reconciliation
-- work; it does not imply that the opportunity has a terminal assessment.

ALTER TABLE assessment_work_items
    ADD COLUMN IF NOT EXISTS raw_listing_ids jsonb NOT NULL DEFAULT '[]'::jsonb;

ALTER TABLE assessment_work_items
    DROP CONSTRAINT IF EXISTS assessment_work_items_stage_check;
ALTER TABLE assessment_work_items
    ADD CONSTRAINT assessment_work_items_stage_check
    CHECK (stage IN (
        'L2',
        'PRELIMINARY',
        'FINAL',
        'IDENTITY_RECONCILIATION'
    ));

ALTER TABLE assessment_work_items
    DROP CONSTRAINT IF EXISTS assessment_work_items_status_check;
ALTER TABLE assessment_work_items
    ADD CONSTRAINT assessment_work_items_status_check
    CHECK (status IN (
        'PENDING',
        'IN_PROGRESS',
        'ASSESSED',
        'RESOLVED',
        'PENDING_RESEARCH',
        'RETRYABLE',
        'FAILED',
        'BLOCKED',
        'UNRESOLVED_IDENTITY'
    ));

ALTER TABLE assessment_work_items
    ADD CONSTRAINT assessment_work_items_resolved_has_completion
    CHECK (status <> 'RESOLVED' OR completed_at IS NOT NULL);

ALTER TABLE assessment_work_items
    ADD CONSTRAINT assessment_work_items_raw_listing_ids_array
    CHECK (jsonb_typeof(raw_listing_ids) = 'array');
