-- 0009_assessment_scope_revisions.sql
-- Append-only scope snapshots and a separately mutable active-revision pointer.
-- Existing reconciliation rows, opportunities, raw listings, and L1 rows are untouched.

CREATE TABLE IF NOT EXISTS assessment_scope_revisions (
    run_id text NOT NULL REFERENCES run_reconciliations(run_id) ON DELETE RESTRICT,
    revision integer NOT NULL CHECK (revision >= 0),
    revision_kind text NOT NULL CHECK (revision_kind IN ('ORIGINAL', 'CONTINUATION')),
    scope_id text NOT NULL,
    parent_scope_id text,
    raw_batch_fingerprint text NOT NULL,
    context_fingerprint text NOT NULL,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    raw_listing_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    opportunity_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    raw_listing_provenance jsonb NOT NULL DEFAULT '[]'::jsonb,
    raw_record_fingerprints jsonb NOT NULL DEFAULT '{}'::jsonb,
    l1_rows jsonb NOT NULL DEFAULT '[]'::jsonb,
    scope_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, revision),
    UNIQUE (run_id, scope_id),
    CONSTRAINT assessment_scope_revision_kind_parent
        CHECK (
            (revision = 0 AND revision_kind = 'ORIGINAL' AND parent_scope_id IS NULL)
            OR
            (revision > 0 AND revision_kind = 'CONTINUATION' AND parent_scope_id IS NOT NULL)
        ),
    CONSTRAINT assessment_scope_revision_raw_ids_array
        CHECK (jsonb_typeof(raw_listing_ids) = 'array'),
    CONSTRAINT assessment_scope_revision_opportunity_ids_array
        CHECK (jsonb_typeof(opportunity_ids) = 'array'),
    CONSTRAINT assessment_scope_revision_provenance_array
        CHECK (jsonb_typeof(raw_listing_provenance) = 'array'),
    CONSTRAINT assessment_scope_revision_l1_array
        CHECK (jsonb_typeof(l1_rows) = 'array'),
    CONSTRAINT assessment_scope_revision_fingerprints_object
        CHECK (jsonb_typeof(raw_record_fingerprints) = 'object'),
    CONSTRAINT assessment_scope_revision_snapshot_object
        CHECK (jsonb_typeof(scope_snapshot) = 'object'),
    CONSTRAINT assessment_scope_revision_reason_nonblank
        CHECK (btrim(reason) <> '')
);

CREATE TABLE IF NOT EXISTS assessment_scope_revision_heads (
    run_id text PRIMARY KEY REFERENCES run_reconciliations(run_id) ON DELETE RESTRICT,
    revision integer NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT assessment_scope_revision_head_fk
        FOREIGN KEY (run_id, revision)
        REFERENCES assessment_scope_revisions(run_id, revision)
        ON DELETE RESTRICT
);
