-- JobQuest V1 initial PostgreSQL schema.
-- Applies the frozen design baseline. PostgreSQL 17 is required.
-- This migration is additive and does not ingest historical data.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version text PRIMARY KEY,
    name text NOT NULL,
    checksum text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now(),
    applied_by text NOT NULL DEFAULT current_user
);

CREATE TABLE IF NOT EXISTS raw_listings (
    raw_listing_id text PRIMARY KEY,
    ingest_key text NOT NULL UNIQUE,
    source_id text NOT NULL,
    source_posting_id text,
    canonical_url text NOT NULL,
    job_title text NOT NULL,
    company text NOT NULL,
    location text,
    description text,
    work_mode text,
    employment_type text,
    experience_required text,
    key_skills text[] NOT NULL DEFAULT '{}',
    salary text,
    provider_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    content_hash text NOT NULL,
    retrieved_at timestamptz,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    identity_status text NOT NULL DEFAULT 'unidentified'
        CHECK (identity_status IN ('linked', 'ambiguous', 'unidentified')),
    linked_opportunity_id text,
    CONSTRAINT raw_listings_linked_needs_opportunity
        CHECK (
            linked_opportunity_id IS NULL
            OR identity_status = 'linked'
        )
);

CREATE INDEX IF NOT EXISTS raw_listings_source_posting_idx
    ON raw_listings (source_id, source_posting_id);
CREATE INDEX IF NOT EXISTS raw_listings_canonical_url_idx
    ON raw_listings (canonical_url);
CREATE INDEX IF NOT EXISTS raw_listings_identity_status_idx
    ON raw_listings (identity_status);

CREATE TABLE IF NOT EXISTS opportunities (
    opportunity_id text PRIMARY KEY,
    canonical_url text,
    job_title text NOT NULL,
    company text NOT NULL,
    location text,
    description text,
    work_mode text,
    employment_type text,
    experience_required text,
    key_skills text[] NOT NULL DEFAULT '{}',
    salary text,
    identity_method text NOT NULL DEFAULT 'conservative_combined_key',
    identity_status text NOT NULL DEFAULT 'confirmed'
        CHECK (identity_status IN ('confirmed', 'ambiguous', 'unidentified')),
    ambiguity_flag boolean NOT NULL DEFAULT false,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    legacy_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT opportunities_ambiguity_flag
        CHECK (ambiguity_flag = false OR identity_status = 'ambiguous')
);

CREATE UNIQUE INDEX IF NOT EXISTS opportunities_canonical_url_uidx
    ON opportunities (canonical_url)
    WHERE canonical_url IS NOT NULL AND canonical_url <> '';

ALTER TABLE raw_listings
    ADD CONSTRAINT raw_listings_linked_opportunity_fk
    FOREIGN KEY (linked_opportunity_id)
    REFERENCES opportunities(opportunity_id)
    ON DELETE RESTRICT;

CREATE TABLE IF NOT EXISTS opportunity_aliases (
    alias_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    alias_type text NOT NULL
        CHECK (alias_type IN ('canonical_url', 'source_posting_id', 'combined_key')),
    alias_value text NOT NULL,
    is_current boolean NOT NULL DEFAULT true,
    raw_listing_id text REFERENCES raw_listings(raw_listing_id)
        ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT opportunity_aliases_value_not_blank
        CHECK (btrim(alias_value) <> '')
);

CREATE UNIQUE INDEX IF NOT EXISTS opportunity_aliases_current_uidx
    ON opportunity_aliases (opportunity_id, alias_type, alias_value)
    WHERE is_current;

CREATE TABLE IF NOT EXISTS opportunity_sources (
    provenance_id bigserial PRIMARY KEY,
    raw_listing_id text NOT NULL REFERENCES raw_listings(raw_listing_id)
        ON DELETE RESTRICT,
    opportunity_id text REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    source_id text NOT NULL,
    source_job_id text,
    source_url text,
    is_primary boolean NOT NULL DEFAULT false,
    link_status text NOT NULL
        CHECK (link_status IN ('linked', 'ambiguous', 'unidentified')),
    link_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT opportunity_sources_linked_needs_opportunity
        CHECK (
            opportunity_id IS NULL
            OR link_status = 'linked'
        )
);

-- Every raw listing must have at least one provenance row, including an
-- explicit unresolved row. This is enforced in application transactions as
-- well; the partial unique index prevents duplicate provenance for one raw.
CREATE UNIQUE INDEX IF NOT EXISTS opportunity_sources_one_primary_uidx
    ON opportunity_sources (raw_listing_id)
    WHERE is_primary;

CREATE TABLE IF NOT EXISTS identity_reviews (
    review_id text PRIMARY KEY,
    raw_listing_id text NOT NULL REFERENCES raw_listings(raw_listing_id)
        ON DELETE RESTRICT,
    candidate_opportunity_id text REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    reason text NOT NULL,
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'resolved', 'rejected')),
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    resolution_evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    CONSTRAINT identity_reviews_resolved_has_time
        CHECK (status <> 'resolved' OR resolved_at IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS identity_reviews_open_uidx
    ON identity_reviews (raw_listing_id)
    WHERE status = 'open';

CREATE TABLE IF NOT EXISTS screening_l1_results (
    l1_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    result text NOT NULL
        CHECK (result IN ('PASSED', 'HARD_EXCLUDED', 'NOT_EVALUATED')),
    rule_code text,
    rule_version text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    confidence text
        CHECK (confidence IS NULL OR confidence IN ('High', 'Medium', 'Low')),
    processing_reason text,
    superseded_by bigserial REFERENCES screening_l1_results(l1_id)
        ON DELETE RESTRICT,
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT screening_l1_not_evaluated_has_reason
        CHECK (
            result <> 'NOT_EVALUATED'
            OR processing_reason IS NOT NULL
        )
);

CREATE UNIQUE INDEX IF NOT EXISTS screening_l1_current_uidx
    ON screening_l1_results (opportunity_id, candidate_id, policy_id)
    WHERE is_current;

CREATE TABLE IF NOT EXISTS screening_l2_results (
    l2_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    stage_outcome text NOT NULL
        CHECK (stage_outcome IN ('RETAIN', 'EXCLUDE', 'DEFER', 'NOT_EVALUATED')),
    exclusion_rule_id text,
    exclusion_reason_codes text[] NOT NULL DEFAULT '{}',
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    model text,
    prompt_version text,
    input_hash text,
    output_hash text,
    superseded_by bigserial REFERENCES screening_l2_results(l2_id)
        ON DELETE RESTRICT,
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT screening_l2_exclude_has_rule
        CHECK (
            stage_outcome <> 'EXCLUDE'
            OR (
                exclusion_rule_id IS NOT NULL
                AND cardinality(exclusion_reason_codes) > 0
            )
        )
);

CREATE UNIQUE INDEX IF NOT EXISTS screening_l2_current_uidx
    ON screening_l2_results (opportunity_id, candidate_id, policy_id)
    WHERE is_current;

CREATE TABLE IF NOT EXISTS screening_decisions (
    decision_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    final_outcome text NOT NULL
        CHECK (final_outcome IN ('RETAIN', 'EXCLUDE', 'DEFER', 'NOT_EVALUATED')),
    l1_id bigint REFERENCES screening_l1_results(l1_id) ON DELETE RESTRICT,
    l2_id bigint REFERENCES screening_l2_results(l2_id) ON DELETE RESTRICT,
    derivation_rule text NOT NULL,
    reason_codes text[] NOT NULL DEFAULT '{}',
    confidence text
        CHECK (confidence IS NULL OR confidence IN ('High', 'Medium', 'Low')),
    superseded_by bigserial REFERENCES screening_decisions(decision_id)
        ON DELETE RESTRICT,
    is_current boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS screening_decisions_current_uidx
    ON screening_decisions (opportunity_id, candidate_id, policy_id)
    WHERE is_current;

CREATE TABLE IF NOT EXISTS detailed_evaluations (
    evaluation_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    stage text NOT NULL CHECK (stage IN ('PRELIMINARY', 'FINAL')),
    version integer NOT NULL CHECK (version > 0),
    is_current boolean NOT NULL DEFAULT true,
    is_final boolean NOT NULL DEFAULT false,
    finalization_status text NOT NULL
        CHECK (finalization_status IN (
            'NOT_REQUIRED',
            'PENDING_RESEARCH',
            'PENDING_VERIFICATION',
            'BLOCKED',
            'FINALIZED',
            'NO_ENRICHMENT_NEEDED'
        )),
    supersedes_id bigint REFERENCES detailed_evaluations(evaluation_id)
        ON DELETE RESTRICT,
    overall_suitability text NOT NULL
        CHECK (overall_suitability IN (
            'Strong Match',
            'Potential Match',
            'Weak Match',
            'Insufficient Evidence',
            'Not Suitable'
        )),
    recommendation text NOT NULL
        CHECK (recommendation IN (
            'Recommended',
            'Further Review',
            'Not Recommended',
            'Not Established'
        )),
    confidence text NOT NULL
        CHECK (confidence IN ('High', 'Medium', 'Low')),
    technical_alignment text NOT NULL
        CHECK (technical_alignment IN (
            'Strong', 'Moderate', 'Weak', 'Insufficient Evidence'
        )),
    experience_eligibility text NOT NULL
        CHECK (experience_eligibility IN (
            'Strong', 'Moderate', 'Weak', 'Insufficient Evidence'
        )),
    experience_flexibility text NOT NULL
        CHECK (experience_flexibility IN (
            'Confirmed Flexible',
            'Potentially Flexible',
            'Not Established'
        )),
    employer_attribution text NOT NULL
        CHECK (employer_attribution IN (
            'Direct employer',
            'Recruitment agency',
            'Job-board publisher',
            'End client',
            'Unknown'
        )),
    professional_summary text,
    project_summary text,
    explanation text,
    key_gaps text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    dimensions jsonb NOT NULL DEFAULT '[]'::jsonb,
    research_version text,
    verification_version text,
    reference_version text,
    status text NOT NULL DEFAULT 'complete'
        CHECK (status IN ('complete', 'pending', 'failed')),
    evaluated_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT detailed_evaluations_final_has_final_status
        CHECK (stage <> 'FINAL' OR finalization_status = 'FINALIZED')
);

CREATE UNIQUE INDEX IF NOT EXISTS detailed_evaluations_current_stage_uidx
    ON detailed_evaluations (
        opportunity_id, candidate_id, policy_id, stage
    )
    WHERE is_current;

CREATE UNIQUE INDEX IF NOT EXISTS detailed_evaluations_current_final_uidx
    ON detailed_evaluations (opportunity_id, candidate_id, policy_id)
    WHERE is_current AND stage = 'FINAL';

CREATE TABLE IF NOT EXISTS evaluation_dimensions (
    evaluation_id bigint NOT NULL
        REFERENCES detailed_evaluations(evaluation_id) ON DELETE RESTRICT,
    dimension_name text NOT NULL,
    category text NOT NULL,
    rationale text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    confidence text
        CHECK (confidence IS NULL OR confidence IN ('High', 'Medium', 'Low')),
    PRIMARY KEY (evaluation_id, dimension_name)
);

CREATE TABLE IF NOT EXISTS employers (
    employer_id bigserial PRIMARY KEY,
    name text NOT NULL,
    entity_type text NOT NULL
        CHECK (entity_type IN (
            'Direct employer',
            'Recruitment agency',
            'Job-board publisher',
            'End client',
            'Unknown'
        )),
    website text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS opportunity_employers (
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    employer_id bigint NOT NULL REFERENCES employers(employer_id)
        ON DELETE RESTRICT,
    role text,
    is_primary boolean NOT NULL DEFAULT false,
    attribution_record_id text,
    PRIMARY KEY (opportunity_id, employer_id)
);

CREATE TABLE IF NOT EXISTS employer_research (
    research_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    trigger text NOT NULL,
    status text NOT NULL
        CHECK (status IN ('pending', 'running', 'completed', 'failed', 'blocked')),
    findings jsonb NOT NULL DEFAULT '{}'::jsonb,
    sources jsonb NOT NULL DEFAULT '[]'::jsonb,
    employer_flexibility_evidence text
        CHECK (employer_flexibility_evidence IS NULL OR employer_flexibility_evidence IN (
            'Explicit',
            'Supporting',
            'No evidence found',
            'Contrary',
            'Unclear'
        )),
    experience_alternatives_evidence text
        CHECK (experience_alternatives_evidence IS NULL OR experience_alternatives_evidence IN (
            'Flexible',
            'Equivalent accepted',
            'Context-dependent',
            'Unclear'
        )),
    contrary boolean NOT NULL DEFAULT false,
    limitations text,
    started_at timestamptz,
    completed_at timestamptz,
    error text
);

CREATE TABLE IF NOT EXISTS url_verifications (
    verification_id bigserial PRIMARY KEY,
    opportunity_id text NOT NULL REFERENCES opportunities(opportunity_id)
        ON DELETE RESTRICT,
    job_url text,
    accessibility text NOT NULL
        CHECK (accessibility IN (
            'not_provided', 'not_checked', 'reachable',
            'inaccessible', 'blocked_or_challenged', 'unknown'
        )),
    listing_activity text NOT NULL
        CHECK (listing_activity IN ('active', 'inactive', 'unknown')),
    application_destination text NOT NULL
        CHECK (application_destination IN (
            'verified_accepting',
            'not_accepting_or_closed',
            'not_provided',
            'not_checked',
            'unreachable_or_blocked',
            'unknown'
        )),
    status text NOT NULL DEFAULT 'current'
        CHECK (status IN ('current', 'superseded')),
    checked_at timestamptz,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    notes text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS url_verifications_current_uidx
    ON url_verifications (opportunity_id)
    WHERE status = 'current';

CREATE TABLE IF NOT EXISTS url_verification_attempts (
    attempt_id bigserial PRIMARY KEY,
    verification_id bigint NOT NULL
        REFERENCES url_verifications(verification_id) ON DELETE RESTRICT,
    dimension text NOT NULL
        CHECK (dimension IN (
            'accessibility',
            'listing_activity',
            'application_destination'
        )),
    attempted_at timestamptz NOT NULL DEFAULT now(),
    method text,
    url text,
    http_status integer,
    response_summary text,
    blocked_reason text,
    error_category text,
    outcome text NOT NULL,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS llm_calls (
    call_id text PRIMARY KEY,
    stage text NOT NULL,
    scope text NOT NULL,
    purpose text NOT NULL,
    model text,
    prompt_hash text NOT NULL,
    input_hash text NOT NULL,
    output_hash text,
    status text NOT NULL
        CHECK (status IN (
            'INTENT_PERSISTED',
            'IN_FLIGHT',
            'SUCCEEDED',
            'FAILED_KNOWN',
            'INTERRUPTED/UNCERTAIN',
            'INVALID_OUTPUT',
            'REJECTED',
            'CACHED_REUSED'
        )),
    tokens_input integer,
    tokens_output integer,
    cost numeric(18, 8),
    cost_known boolean NOT NULL DEFAULT false,
    error_category text,
    error_message text,
    idempotency_key text UNIQUE,
    started_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    request_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    response_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS assessment_cache (
    cache_key text PRIMARY KEY,
    result_reference text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    is_current boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    idempotency_key text PRIMARY KEY,
    scope text NOT NULL,
    entity_id text NOT NULL,
    run_id text,
    result_reference text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS runs (
    run_id text PRIMARY KEY,
    candidate_id text NOT NULL,
    policy_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('Completed', 'Partial', 'Failed')),
    current_stage text,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
    errors jsonb NOT NULL DEFAULT '[]'::jsonb,
    schema_version text
);

CREATE TABLE IF NOT EXISTS run_stages (
    run_id text NOT NULL REFERENCES runs(run_id) ON DELETE RESTRICT,
    stage text NOT NULL,
    attempt integer NOT NULL DEFAULT 1,
    status text NOT NULL
        CHECK (status IN ('pending', 'running', 'completed', 'failed', 'skipped')),
    started_at timestamptz,
    completed_at timestamptz,
    checkpoint jsonb NOT NULL DEFAULT '{}'::jsonb,
    error jsonb,
    PRIMARY KEY (run_id, stage, attempt)
);

CREATE TABLE IF NOT EXISTS checklist_results (
    run_id text NOT NULL REFERENCES runs(run_id) ON DELETE RESTRICT,
    check_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('pass', 'fail', 'skipped')),
    message text,
    details jsonb NOT NULL DEFAULT '{}'::jsonb,
    checked_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, check_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id bigserial PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    actor text,
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id text,
    before jsonb,
    after jsonb,
    reason text
);

CREATE TABLE IF NOT EXISTS reference_packs (
    reference_pack_id text PRIMARY KEY,
    stage text NOT NULL,
    manifest_version text NOT NULL,
    packet_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('built', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS reference_pack_sections (
    reference_pack_id text NOT NULL
        REFERENCES reference_packs(reference_pack_id) ON DELETE RESTRICT,
    section_id text NOT NULL,
    file_path text NOT NULL,
    heading text,
    content_hash text NOT NULL,
    ordinal integer NOT NULL,
    PRIMARY KEY (reference_pack_id, section_id)
);
