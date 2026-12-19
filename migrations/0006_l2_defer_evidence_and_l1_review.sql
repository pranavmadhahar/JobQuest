-- 0006_l2_defer_evidence_and_l1_review.sql
--
-- Enforce the Commit 2 invariant at the persistence boundary:
--   * L1 HARD_EXCLUDED is a legacy review marker only and requires
--     review_required; new L1 validation results are PASSED/NOT_EVALUATED.
--   * L2 EXCLUDE and L2 DEFER require evidence. DEFER also requires a
--     processing reason and either missing_information or retryable=true.
--   * Under-evidenced legacy rows are marked review_required/retryable so
--     they cannot be silently treated as terminal.
--
-- This migration does not fabricate assessment evidence. It marks legacy rows
-- that lack the required fields as non-terminal review/retryable records.

ALTER TABLE screening_l1_results
    ADD COLUMN IF NOT EXISTS review_required boolean NOT NULL DEFAULT false;

UPDATE screening_l1_results
SET review_required = true
WHERE result = 'HARD_EXCLUDED';

ALTER TABLE screening_l1_results
    DROP CONSTRAINT IF EXISTS screening_l1_hard_excluded_requires_review;
ALTER TABLE screening_l1_results
    ADD CONSTRAINT screening_l1_hard_excluded_requires_review
    CHECK (result <> 'HARD_EXCLUDED' OR review_required);

ALTER TABLE screening_l2_results
    ADD COLUMN IF NOT EXISTS processing_reason text,
    ADD COLUMN IF NOT EXISTS missing_information jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS retryable boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS review_required boolean NOT NULL DEFAULT false;

-- Legacy DEFER rows without a processing reason, missing information, or
-- evidence are non-terminal review/retryable records.
UPDATE screening_l2_results
SET review_required = true,
    retryable = true
WHERE stage_outcome = 'DEFER'
  AND (
      NULLIF(BTRIM(processing_reason), '') IS NULL
      OR jsonb_array_length(missing_information) = 0
      OR jsonb_typeof(evidence) <> 'object'
      OR evidence = '{}'::jsonb
  );

-- Legacy EXCLUDE rows without a rule, reason codes, or evidence are
-- non-terminal review records.
UPDATE screening_l2_results
SET review_required = true
WHERE stage_outcome = 'EXCLUDE'
  AND (
      NULLIF(BTRIM(exclusion_rule_id), '') IS NULL
      OR cardinality(exclusion_reason_codes) = 0
      OR jsonb_typeof(evidence) <> 'object'
      OR evidence = '{}'::jsonb
      OR retryable
  );

-- Legacy NOT_EVALUATED rows without a processing reason are review records.
UPDATE screening_l2_results
SET review_required = true
WHERE stage_outcome = 'NOT_EVALUATED'
  AND processing_reason IS NULL;

ALTER TABLE screening_l2_results
    DROP CONSTRAINT IF EXISTS screening_l2_exclude_has_rule;
ALTER TABLE screening_l2_results
    ADD CONSTRAINT screening_l2_exclude_has_rule
    CHECK (
        stage_outcome <> 'EXCLUDE'
        OR review_required
        OR (
            NULLIF(BTRIM(exclusion_rule_id), '') IS NOT NULL
            AND cardinality(exclusion_reason_codes) > 0
        )
    );

ALTER TABLE screening_l2_results
    DROP CONSTRAINT IF EXISTS screening_l2_exclude_has_evidence;
ALTER TABLE screening_l2_results
    ADD CONSTRAINT screening_l2_exclude_has_evidence
    CHECK (
        stage_outcome <> 'EXCLUDE'
        OR review_required
        OR (
            NULLIF(BTRIM(exclusion_rule_id), '') IS NOT NULL
            AND cardinality(exclusion_reason_codes) > 0
            AND jsonb_typeof(evidence) = 'object'
            AND evidence <> '{}'::jsonb
            AND NOT retryable
        )
    );

ALTER TABLE screening_l2_results
    DROP CONSTRAINT IF EXISTS screening_l2_defer_has_evidence;
ALTER TABLE screening_l2_results
    ADD CONSTRAINT screening_l2_defer_has_evidence
    CHECK (
        stage_outcome <> 'DEFER'
        OR review_required
        OR (
            NULLIF(BTRIM(processing_reason), '') IS NOT NULL
            AND jsonb_typeof(evidence) = 'object'
            AND evidence <> '{}'::jsonb
            AND (retryable OR jsonb_array_length(missing_information) > 0)
        )
    );

ALTER TABLE screening_l2_results
    DROP CONSTRAINT IF EXISTS screening_l2_not_evaluated_has_reason;
ALTER TABLE screening_l2_results
    ADD CONSTRAINT screening_l2_not_evaluated_has_reason
    CHECK (
        stage_outcome <> 'NOT_EVALUATED'
        OR review_required
        OR processing_reason IS NOT NULL
    );