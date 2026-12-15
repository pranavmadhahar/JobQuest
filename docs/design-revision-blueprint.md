CONSOLIDATED REVISED JOBQUEST BLUEPRINT — DESIGN ONLY

Status: Design-only. No source, prompt, configuration, documentation, database object, migration, PostgreSQL role/database, plugin-state, Google Sheets, Gmail, provider, Apify, URL-check, LLM, or external operation was performed. The uncommitted `_load_project_env` change in scripts/jobquest_cli.py remains exactly as found (36 added lines; only that file modified). No role/database was created.

Legend:
[E] = established decision or requirement from you.
[R] = technical recommendation.
[A] = genuinely open item requiring your explicit approval. I am not re-asking for approval of established decisions.

0. CHANGES FROM THE PREVIOUS BLUEPRINT AND WHY

1. Screening decision architecture [R]: The previous draft treated L1/L2 results and the final decision too loosely. The revised model separates `screening_l1_results`, `screening_l2_results`, and `screening_decisions`, with one current final decision per opportunity/candidate/policy and historical/superseded records. This prevents stage results from being mistaken for the consolidated decision and lets PostgreSQL enforce both stage history and one-current-decision uniqueness.

2. L2 exclusion authority [R/A]: The previous draft recommended L1-only Exclude. You asked to reconsider that. The revised design proposes L1 deterministic exclusions plus a tightly constrained L2 Exclude authority only for explicitly configured candidate requirements, with uncertainty forced to Defer. The final authority model remains an approval item because it changes exclusion risk and audit complexity.

3. Discovery/identity reconciliation [R]: The previous draft mentioned raw/opportunity/source separation but did not fully separate ambiguous and unidentified records from confirmed opportunities or define their coverage role. The revised model makes four explicit populations, separate coverage measures, and an accountability universe that unresolved identity work cannot escape.

4. Run completion semantics [R]: The previous draft allowed a recorded processing failure/pending evaluation to coexist with a run that might otherwise look complete. The revised semantics make Completed require all mandatory work, coverage, reconciliation, and quality checks; Partial is the normal state for material unfinished work; Failed is reserved for integrity/data-loss/unrecoverable errors. A recorded Defer is completed screening, not automatically Partial; a recorded pending/failed Retain evaluation is not Completed.

5. Preliminary/final evaluation [R]: The previous draft treated detailed evaluation as one stage after screening. The revised design adds a preliminary evaluation, triggered employer research/URL verification, and a final evaluation/recommendation, with explicit versioning, caching, resumption, and Sheets distinction. Exact taxonomies and the professional-versus-project distinction are preserved.

6. Experience/employer evidence mapping [R]: The previous draft mapped the old employer-flexibility and alternative-acceptance classifications to the new three-value flexibility in one place. The revised design keeps both evidence systems independently persisted and defines a precedence-aware derivation with conflict preservation, so contrary evidence is not overwritten by weaker supporting evidence.

7. LLM call reliability [R]: The previous draft treated idempotency as sufficient to prevent duplicate LLM calls. The revised design adds intent-before-call and response-after-receipt persistence, explicit interrupted/uncertain states, provider reconciliation where supported, conservative retry/approval policy, and unknown-cost handling. The same two-phase/uncertain-state approach applies to Sheets and Gmail; exactly-once is not promised unless the provider guarantees it.

8. Skill/reference loading [R]: The previous blueprint treated references as documentation to consult. The revised design adds an explicit Skill execution and dynamic reference-loading contract: SKILL.md as the manual, a versioned reference manifest, deterministic reference-pack assembly before LLM invocation, stage-specific packs, mandatory reference checks, version/hash recording, and reevaluation invalidation. It does not assume loading SKILL.md places every reference into LLM context.

9. Preservation [E/R]: All prior requirements remain: PostgreSQL preferred, raw/opportunity/source separation, incremental persistence, conservative identity, exact taxonomies, no scores/quotas, configurable policies, employer attribution/research, three URL statuses, cost/caching/idempotency, resumable checkpoints, additive Sheets v2, preserved 22/20 columns and user-managed fields, separate Sheets/Gmail validation, mandatory checklist, Gmail optional pilot, preserved assets/contracts, offline testing before live pilot.

1. OVERALL ARCHITECTURE AND COMPONENT RESPONSIBILITIES

1.1 Established workflow [E]
Discovery → Incremental Persistence → Normalization and Deduplication → Level 1 Rule-Based Screening → Level 2 Contextual LLM Screening → Preliminary Detailed Evaluation → Triggered Employer Research → URL Verification → Final Detailed Evaluation and Recommendation → Ranking → Reporting → Pre-submission Checklist.

1.2 Component responsibilities [R]

Discovery (existing, extended)
- Planner, adapters, and orchestrator own provider mechanics, task execution/resume, pagination, quotas, and result contracts.
- Add an optional persistence callback/repository so completed tasks/pages/batches write raw listings to PostgreSQL incrementally. Default in-memory behavior remains for existing tests/compatibility unless a persister is supplied.

Raw listings/identity (new, Python)
- Persist every received source record as an immutable raw listing with source IDs/URLs, retrieval timestamp, provider metadata, discovery task/run/query/location/role-family context, content hash, parse status, and payload_jsonb where useful.
- Consolidate high-confidence records into job-unique opportunities; retain every source relationship.
- Preserve ambiguous identity records and unidentified raw listings separately; never merge speculatively.

Deterministic screening (new, Python)
- L1 applies only explicitly configured hard rules, evaluated by actual responsibilities/configured evidence.
- L2 is Hermes-assisted contextual screening with Python validation/persistence.
- L1/L2 stage results are separate persisted records; the consolidated final decision is a separate record with exactly one current row per opportunity/candidate/policy version.

Contextual screening/evaluation (Hermes reasoning + Python orchestration/validation/persistence)
- Python prepares normalized inputs, policy/reference packets, input hashes, idempotency keys, and output schemas.
- Hermes returns structured decisions/evaluations with reasons, evidence, confidence, dimension categories, and attribution where applicable.
- Python validates schema/enums/configured rule IDs/prohibited reasons/evidence sufficiency, enforces one current final decision, derives final outcomes where rules require it, writes history, and rejects or requests correction of invalid responses.
- Python must not invent LLM judgments; Hermes must not encode deterministic exclusion rules or silently omit required references.

Detailed evaluation (Hermes reasoning + Python validation/persistence)
- Preliminary evaluation for Retain opportunities identifies technical alignment, experience eligibility, initial suitability, evidence gaps, and research triggers.
- Triggered employer research and URL verification enrich evidence.
- Final evaluation/recommendation is derived or updated using enriched evidence. Ranking uses the final persisted assessment.

Employer research (Hermes research + Python persistence)
- Triggered proportionately by uncertainty/gaps, not run for every employer.
- Records hiring company, recruitment agency, job-board publisher, end client, and unknown attribution.
- Preserves employer-flexibility evidence and experience-requirement alternative acceptance independently; derives experience flexibility with conflict awareness.

URL verification (Python, with optional browser/manual evidence)
- Records URL Accessibility Status, Listing Active Status, and Application Destination Status independently.
- Preserves original/canonical URLs, attempts, timestamps, methods, HTTP results, blockers/CAPTCHAs, and evidence.
- A blocked request/CAPTCHA/network guard/inusable method is inconclusive, not proof the listing is invalid.

Ranking/reporting (Python)
- Deterministic ranking from final persisted evaluations, ordinal categories and explicit basis, not numerical scores/quotas/hidden cutoffs.
- Sheets projection from PostgreSQL; Run History counts/status derived from complete pipeline state; separate Sheets and Gmail validation; mandatory checklist read-back.

Checklist (Python)
- Mandatory pre-submission checklist reads actual PostgreSQL records and, after writes, actual Sheets rows.
- Validates coverage/reconciliation, one-current-decision rules, Retain final-evaluation completeness, taxonomy validity, prohibited reasons, exclusion evidence, attribution, URL statuses, counts against PostgreSQL, user-managed field preservation, and separate Sheets/Gmail validation.
- Mandatory failures block Completed/submission and are recorded; no blind external retry.

Skill/Hermes/LLM/Python boundary [R]
- SKILL.md is Hermes' workflow manual and entry point.
- Reference files are authoritative domain methodology, rubrics, examples, and decision rules.
- Hermes orchestrates, discovers/loads the skill, builds/reads the reference pack, prepares tasks, and invokes the LLM.
- The LLM performs contextual reasoning and structured assessment.
- Python performs deterministic processing, validation, persistence, idempotency, recovery, and reporting.
- PostgreSQL is the durable source of truth.

1.3 What changes from the previous blueprint
- L1/L2/final separation is now a concrete persistence and constraint model, not just terminology.
- L2 may exclude under a proposed strict authority model, subject to approval.
- Four identity populations and separate coverage/reconciliation measures are explicit.
- Completed/Partial/Failed semantics are tightened; Defer is not automatically Partial; pending/failed Retain evaluation is not Completed.
- Preliminary/final evaluation, triggered research/verification, and final ranking are explicit stages.
- Two independent evidence systems and precedence-aware derivation are specified.
- LLM/Sheets/Gmail uncertain states and reconciliation are specified; exactly-once is not assumed.
- Skill execution and dynamic reference loading are a first-class contract.

2. POSTGRESQL DATA MODEL AND RELATIONSHIPS

2.1 PostgreSQL architecture [R; PostgreSQL preference is E]
- Use the local PostgreSQL 17.12 server or an equivalent local installation. Create a dedicated jobquest database and least-privilege application role; do not use the postgres superuser for application queries. The current OS user `pranav` has no matching PostgreSQL role, so role/database creation is an implementation-time change requiring approval.
- Single-user deployment: one database, one schema (e.g., jobquest), one application role, one instance. No Redis, queue, cluster, or distributed service. Use Unix-socket/peer authentication locally; scram/TCP as appropriate for other access.
- Driver: psycopg 3 (psycopg), preferably `psycopg[binary]` for a simple local install. Add it to pyproject.toml with a compatible major-version range. Do not add psycopg2/asyncpg/SQLAlchemy/Alembic solely for this feature unless a demonstrated requirement appears. Use plain SQL plus a small repository/data-access layer. Use psycopg_pool only if a long-running process needs a pool; current short-lived CLI/plugin calls can use a connection per operation/transaction.
- Dependencies: one driver (and optionally a small pool). No server extension required for this model. Tests need the driver and isolated PostgreSQL databases.
- Connection/transactions: DSN or discrete settings from environment/secret configuration, never source control. Local ignored config or `~/.pgpass`/secret manager. Connection per operation/short transaction; explicit BEGIN/COMMIT/ROLLBACK; READ COMMITTED default; SERIALIZABLE only where needed with retry. Do not hold a transaction open during LLM calls, research, HTTP checks, or Sheets/Gmail calls. Persist intent/checkpoint, commit, perform external work, then persist results in a short transaction. Use idempotency keys/unique constraints; retry only transient/safe operations. Use an advisory lock or run-lease row to prevent concurrent pipeline runs for the same candidate/policy version. Enforce FKs/checks/partial unique indexes. Never delete audit/raw history as a side effect.
- Schema/indexes/constraints: surrogate integer keys internally; stable public IDs where useful. Append-oriented raw listings; consolidated current opportunities; source join records. Partial unique indexes for one current L1/L2/decision/evaluation per opportunity/candidate/policy. FKs with RESTRICT for history and cascade only for child join tables. Text + CHECK constraints for fixed taxonomies, or lookup tables if categories evolve. JSONB for payloads/evidence/findings; GIN indexes only when querying JSONB. Indexes on canonical/alias keys, opportunity_id, source IDs/URLs, ingest keys, run/stage/status, decision/evaluation status, timestamps. No numerical suitability score columns; rank, if stored, is ordering metadata with basis.
- Migrations/rollback: versioned SQL files + schema_migrations (version/name/checksum/applied_at/applied_by). Transactional DDL where possible; backup before migrations; additive first; forward-fix preferred; reviewed downgrades only for tested reversible changes; separate schema migration from data backfill. No migration now.
- Backup/restore: pg_dump custom/plain SQL; pg_basebackup if physical/cluster level needed; scheduled pre-migration/operational backups; off-host copy if sensitive; test restore into an isolated database; verify row counts/schema/version/checklist. Keep independent Sheets/plugin-state/provider-usage backups.
- Credentials/config: no committed credentials; env/secret manager/local ignored config; validate schema version at startup and fail closed on incompatibility; keep database settings as operational config, not candidate preference; never put credentials in CLI payloads/logs/plugin state.
- Testing: isolated temporary PostgreSQL databases per session/run from migrations; transaction rollbacks/fixture cleanup; separate pure unit tests from PostgreSQL integration tests; test migrations up/down, constraints, rollback, backup/restore, advisory locking; synthetic/anonymized fixtures; no production DB/real Sheets/Gmail; default offline suite no external calls; mark real-service tests integration/manual.
- Hermes/CLI compatibility: keep CLI v1 envelope, exit codes, existing operations; add additive operations; keep existing plugin discovery tools/PluginState for execution_state/observations during transition; new pipeline state in PostgreSQL; optional later migration of plugin-state task records into raw_listings with backup; keep the application testable without Hermes using a fake LLM.

2.2 PostgreSQL versus SQLite [R]
PostgreSQL strengths: client/server concurrency, mature transactions/constraints/partial indexes/FKs/advisory locks/JSONB/roles, strong backup/restore/PITR tooling, better fit for audit/history/coverage and multiple processes. Limits: server/role/database setup, credentials, backups, migration discipline, more operational overhead.
SQLite strengths: embedded file, no server, stdlib, simple backup, good for single-user low-write or quick tests. Limits: typically single-writer concurrency, weaker role/security granularity, less mature PITR/operational tooling, awkward multi-process/network access, and potential dialect divergence for PostgreSQL-specific features.
Conclusion: PostgreSQL is the system of record. SQLite is not recommended for production or end-to-end pipeline testing. If retained at all, limit it to isolated pure-function unit tests that do not exercise PostgreSQL-specific constraints/partial indexes/advisory locks/JSONB query behavior; do not silently substitute it or maintain two divergent persistence implementations.

2.3 Core data model [R]

Raw listings and identity
- raw_listings: raw_listing_id PK; ingest_key UNIQUE; source_id, source_job_id, source_url, canonical_url; raw title/company/location/description/employment_type/work_arrangement/advertised_experience/skills/salary/publication_date; payload_jsonb; provider_metadata_jsonb; content_hash; retrieved_at/first_seen_at/last_seen_at; discovery_run_id/task_id/ingest_batch_id/query_terms/searched_locations/role_family_id/discovery_dimension; parse_status/parse_errors; identity_status (unidentified/ambiguous/linked); linked_opportunity_id nullable; link_method/link_evidence_json. Preserve every original record; retries use ingest_key, genuine re-retrievals/new content can be new rows.
- opportunities: opportunity_id PK; canonical_key or opportunity_aliases; identity_method/status/evidence; normalized title/company/location; description_hash; first/last seen; ambiguity_flag; created/updated. Store legacy_dedup_key/legacy_count metadata for reconciliation; do not treat 1,138 as verified.
- opportunity_aliases: opportunity_id, alias_key, alias_type (canonical_url/source_id/combined), raw_listing_id nullable, is_current.
- opportunity_sources: opportunity_id, raw_listing_id; source_id/source_job_id/source_url; is_primary; first_seen_at/retrieved_at/task_id/run_id/discovery_dimension; link_status/evidence. Every raw listing has a provenance row or an explicit unresolved identity record; no first-wins dropping.
- identity_reviews: review_id, raw_listing_id, candidate_opportunity_id nullable, reason, status (open/resolved/rejected), timestamps, resolution_evidence. Ambiguous matches remain flagged/unresolved; unidentified listings remain raw listings with identity_status=unidentified. Report them separately from confirmed opportunities; never silently omit.

Screening: separate stage results and final decision
- screening_l1_results: l1_result_id PK; opportunity_id; candidate_version/policy_version; result_status (PASSED/HARD_EXCLUDED/NOT_EVALUATED); rule_code/rule_version; evidence_json; confidence; llm_call_id NULL (deterministic); is_current/superseded_by/created_at. Partial unique index for one current L1 result per opportunity/candidate/policy.
- screening_l2_results: l2_result_id PK; opportunity_id; candidate_version/policy_version; stage_status (SCREENED/NOT_EVALUATED); stage_outcome (RETAIN/EXCLUDE/DEFER/NOT_EVALUATED); exclusion_rule_id nullable; exclusion_reason_codes; dimension assessments (role relevance, technical relevance, experience compatibility, responsibilities, geographic eligibility); evidence_json; confidence; llm_call_id/model/prompt_version/input_hash/output_hash; is_current/superseded_by/created_at. Partial unique index for one current L2 result per opportunity/candidate/policy. L2 applies only when L1=PASSED; enforce via integrity trigger/application logic.
- screening_decisions: decision_id PK; opportunity_id; candidate_version/policy_version; final_outcome (RETAIN/EXCLUDE/DEFER/NOT_EVALUATED); l1_result_id FK; l2_result_id FK nullable; denormalized l1_status/l2_status for constraint checks; derivation_rule_code/derivation_evidence_json; reason_codes; confidence; is_current/superseded_by/created_at. Partial unique index for exactly one current final decision per opportunity/candidate/policy. CHECK constraints enforce:
  - L1=HARD_EXCLUDED -> final=EXCLUDE and no L2.
  - L1=NOT_EVALUATED -> final=NOT_EVALUATED and no L2.
  - L1=PASSED -> L2 present and final equals L2 stage_outcome.
  A trigger or transactional integrity function validates against the source stage tables; cross-table coverage is also checked by the mandatory checklist/coverage query.
- Derivation: L1 HARD_EXCLUDED -> final Exclude, no L2. L1 NOT_EVALUATED -> final Not Evaluated, no L2. L1 PASSED -> require current L2; if L2 is missing/pending, create/replace current final Not Evaluated with reason L2_PENDING/INTERRUPTED; when L2 completes, supersede it with L2 stage_outcome. L2 EXCLUDE -> final Exclude; RETAIN -> Retain; DEFER -> Defer; NOT_EVALUATED -> Not Evaluated. Historical L1/L2/decision rows remain with is_current=false and superseded_by links. Never delete.
- L2 exclusion authority: L2 may produce Exclude only when it references an explicitly configured contextual exclusion requirement/rule ID and evidence conclusively establishes incompatibility. Python validates the rule ID/config binding, evidence, reason codes, and confidence; rejects unlisted rules, unstated preferences, and prohibited reasons. If evidence is not conclusive, L2 must return Defer, not Exclude. The final L1-only vs L1+L2 authority model requires approval [A].

Detailed evaluation: preliminary and final
- detailed_evaluations: evaluation_id PK; opportunity_id; candidate_version/policy_version; screening_decision_id; stage (PRELIMINARY/FINAL); evaluation_version; is_current; is_final; finalization_status (NOT_REQUIRED/PENDING_RESEARCH/PENDING_VERIFICATION/BLOCKED/FINALIZED/NO_ENRICHMENT_NEEDED); supersedes_evaluation_id; technical_alignment/experience_eligibility/overall_suitability; experience_flexibility; employer_flexibility_evidence (five-value); contrary_evidence_flag; employer_attribution_json; recommendation (final or provisional, clearly labeled); confidence; evidence_json; gaps_json; professional_experience_summary; project_experience_summary; llm_call_id/model/prompt_version/input_hash/output_hash/reference_packet_id/research_version/verification_version; status (completed/pending/failed); timestamps.
  Partial unique indexes: one current preliminary and one current final per opportunity/candidate/policy. Final supersedes preliminary when created; preliminary remains historical/current preliminary with its stage label.
- evaluation_dimensions: evaluation_id, dimension_name (technical_alignment/experience_eligibility/overall_suitability), category, rationale, evidence_json, confidence; PK(evaluation_id, dimension_name). Preserves independent dimensions; Strong technical alignment does not automatically imply Strong overall suitability.
- Employer/attribution: employers (employer_id, name, normalized_name, website, entity_type direct_employer/recruitment_agency/job_board_publisher/end_client/unknown, evidence_json); opportunity_employers (opportunity_id, employer_id, role, is_primary, evidence_json); employer_research (research_id, opportunity_id, trigger, status not_required/completed/pending/failed, findings_json, sources_json, employer_flexibility_evidence five-value, experience_flexibility three-value, contrary_evidence_flag, limitations, timestamps). Keep the two evidence systems independent.
- URL verification: url_verifications (verification_id, opportunity_id/raw_listing_id, url, url_role original/canonical/application/company, accessibility_status, active_status, application_destination_status, http_status, method, checked_at, evidence_json); url_verification_attempts (attempt_id, verification_id, attempt_no, method http_head/http_get/browser/manual, request_url/final_url, http_status, blocked_reason, outcome, evidence_json, timestamps). Separate statuses; blocked/CAPTCHA is inconclusive, not invalid.

LLM/cost/recovery
- llm_calls: call_id PK; run_id; stage (screening_l2/preliminary_evaluation/final_evaluation/employer_research/other); scope_type/scope_id; purpose; model; prompt_version; input_hash/output_hash; status (INTENT_PERSISTED/IN_FLIGHT/SUCCEEDED/FAILED_KNOWN/INTERRUPTED/UNCERTAIN/INVALID_OUTPUT/REJECTED/CACHED_REUSED); tokens_in/out; cost_amount/currency/cost_known; started/finished_at; error; idempotency_key UNIQUE. Unknown cost is NULL with cost_known=false, never zero.
- assessment_cache: cache_key PK; entity/scope; candidate_version/policy_version/prompt_version/reference_packet_id/section hashes/input_hash; result_ref; created_at/expires_at nullable. Reuse only valid current assessments with matching inputs.
- idempotency_keys: key PK, scope, entity_type/entity_id, run_id, result_ref, created_at.
- runs: run_id, run_type, started/finished_at, status (Completed/Partial/Failed), candidate/policy versions, config_hash, coverage/reconciliation summary, counts, errors, checklist_status, sheets_validation_status, gmail_validation_status, llm_call_count, cost_status, reference_packet/version summary.
- run_stages: run_id, stage, status, attempt, timestamps, error, checkpoint_json.
- checklist_results: check_id, run_id, stage, name, status (pass/fail/skip), message, details_json, checked_at.
- audit_log: audit_id, run_id, entity_type/entity_id, action, before_json, after_json, reason, actor, timestamp. Never overwrite history.
- schema_migrations: version, name, checksum, applied_at, applied_by.
- Optional raw-ingest batch/queue tables if ingestion is asynchronous; per-batch transactions may suffice for a single-user synchronous pipeline.

2.4 Constraints and coverage [R]
- Partial unique indexes permit historical L1/L2/decision rows while enforcing one current row per scope. FKs link stage results to opportunities/decisions. CHECK/trigger logic enforces L1/L2/final consistency. Cross-table coverage (100% L1, L2 required/completed, Retain final-evaluation completeness, one current decision) is enforced by transactional pipeline logic and the mandatory checklist/coverage query because PostgreSQL constraints alone do not express whole-workflow completeness.
- Coverage measures:
  - raw_listing_count; raw_linked_confirmed_count; raw_ambiguous_count; raw_unidentified_count.
  - confirmed_opportunity_count (screening denominator).
  - l1_resulted_confirmed_count; l2_required_confirmed_count (confirmed minus L1 hard-excluded); l2_completed_confirmed_count; final_decision_current_confirmed_count.
  - retain/exclude/defer/not_evaluated counts; retain_with_completed_final_evaluation_count; retain_with_pending_or_failed_count.
  - open_identity_review_count; ambiguous_record_count; unidentified_raw_count; unresolved_material_identity_count.
  - reconciliation check: raw listings account for linked/ambiguous/unidentified states; confirmed+ambiguous+unidentified relationships reconcile; no orphan raw listings without an explicit state.
- 100% screening coverage applies to confirmed_opportunity_count. Ambiguous and unidentified records are outside that screening denominator but inside the accountability universe and must remain visible. Any unresolved material identity work prevents Completed. It must not disappear from the denominator or be silently ignored.
- Historical 1,360 raw records: ingest all as raw listings, preserving source IDs/URLs/timestamps/task references/provider metadata. The unverified legacy 1,138 count is the old dedup output, not confirmed opportunities. Run the new identity algorithm and produce a reconciliation report: raw 1,360; old unique 1,138; new confirmed opportunities; merges/splits; ambiguous; unidentified; unresolved; records that cannot be classified. Keep legacy keys/counts for audit. The 30 Tracker evaluation records are a separate reporting population, not discovery raw listings; their contents were not verified and must not be inferred.

2.5 PostgreSQL operational notes [R]
- Use transactional DDL where possible; one migration per version; checksum; backup before; forward-fix; no destructive migration without approval.
- Backups/restore drills; credentials/secret management; schema-version startup check; least-privilege role; no superuser.
- Isolated PostgreSQL test databases; no SQLite substitution; optional SQLite only for pure unit tests if truly needed, clearly marked and not used for integration/e2e.

3. COMPLETE WORKFLOW AND STAGE TRANSITIONS

3.1 Stage behavior [R]
1. Discovery and incremental persistence
- Existing planner/adapters/orchestrator execute searches. For each completed task/page/batch, write raw_listings/task/run state in a short committed transaction. Do not wait for run end. Preserve partial results and failed/blocked tasks. Use ingest_key/idempotency to avoid duplicate raw rows. On crash, committed raw listings remain; resume re-ingests only missing/unprocessed work.
2. Normalization and identity reconciliation
- Normalize raw listings; derive canonical URLs/source IDs; resolve identity conservatively (canonical URL, source posting ID, combined evidence). Create/update opportunities, aliases, opportunity_sources. High-confidence links only. Ambiguous -> identity_reviews open; insufficient -> unidentified. Never merge speculatively. Run reconciliation/coverage after batches and at run end. Report raw/confirmed/ambiguous/unidentified counts.
3. Level 1 screening
- Every confirmed opportunity gets one current L1 result: PASSED, HARD_EXCLUDED, or NOT_EVALUATED. L1 only explicitly configured hard rules, actual responsibilities/configured evidence. HARD_EXCLUDED -> final Exclude, no L2. PASSED -> L2. NOT_EVALUATED -> final Not Evaluated with processing reason, not an exclusion. Prohibited reasons: experience mismatch, Senior/Lead/Architect title, missing technology/skill, missing salary, incomplete/ambiguous description. Encode/test.
4. Level 2 screening
- Python prepares non-hard-excluded opportunities with normalized data, policy/reference packet, input hash, idempotency key, output schema. Hermes performs contextual screening: role relevance, technical relevance, experience compatibility, responsibilities, geographic eligibility, evidence, confidence, stage outcome. L2 may produce Exclude only for an explicitly configured contextual exclusion rule with conclusive evidence; otherwise Retain/Defer/Not Evaluated. Uncertainty -> Defer. Python validates, persists one current L2, and derives/supersedes the final decision. L2 missing/pending -> final Not Evaluated with processing reason, not an exclusion. Every non-hard-excluded confirmed opportunity must receive L2 or an explicit Not Evaluated/processing record.
5. Preliminary detailed evaluation
- Only Retain proceeds. Python prepares the evaluation packet (candidate/policy/reference/ job evidence/prior L1/L2). Hermes performs preliminary evaluation using the exact dimensions/categories: Technical Alignment, Experience Eligibility, Overall Suitability, Experience Flexibility, plus employer flexibility evidence/attribution/gaps/triggers. It may include a provisional recommendation clearly labeled provisional. Python validates, persists the preliminary evaluation, and identifies research/verification triggers. Preliminary is not final.
6. Triggered employer research and URL verification
- Research only when triggers are present: experience gap/Weak, adjacent industry/transition, unclear employer/agency attribution, location/remote acceptance uncertainty, ambiguous mandatory requirement, missing description material to evaluation, contrary/uncertain flexibility evidence. Not every employer. Python persists findings/sources/attribution/old evidence/new flexibility/contrary/limitations.
- URL verification is attempted for required URLs per Retain; records three independent statuses and attempts. Blocked/CAPTCHA/network guard is inconclusive, not invalid. If no attempt is made, finalization is pending/Partial; if an attempt yields a valid inconclusive status, record it.
7. Final detailed evaluation and recommendation
- When enriched evidence is available (or research/verification is not required/not material), Hermes/Python derive or update the final evaluation using the exact taxonomies. Final supersedes preliminary. If triggered research/verification is pending/failed, final may be pending with finalization_status BLOCKED/PENDING and the preliminary remains clearly labeled; the run is Partial (or Failed if unrecoverable). If a confirmed barrier was found in preliminary, a final record may be derived with explicit finalization_basis=no_enrichment_needed/confirmed_barrier rather than skipping the two-stage record.
- Ranking uses final persisted assessments only. Deterministic ordinal ordering, rank/basis persisted; no scores/quotas/hidden cutoffs. Not Recommended is not ranked as an opportunity or is listed separately, never dropped.
8. Reporting and checklist
- Project final persisted data to Sheets v2 (base 22/20 preserved, append only). Derive Run Status from pipeline/coverage/reconciliation, not sync success. Validate counts against PostgreSQL. Run mandatory checklist against actual persisted records and post-write Sheets. Separate Sheets/Gmail validation. Only after passing checklist and complete pipeline state may the run be Completed; if Gmail is enabled, send only after checklist/authorization; otherwise record a distinct valid status.
9. Failure/idempotency/resume
- Persist run/stage checkpoints, idempotency keys, LLM call intents/responses, external submission intents. Resume without repeating completed work. Crash after L1 -> skip L1, complete missing L2. Crash after preliminary -> resume research/verification/final. Crash after Sheets write before Run History -> reconcile/read back, do not blind-retry; complete or record Partial. Repeat same run ID must not duplicate decisions/evaluations/rows; a new run may add a Run History record.

3.2 Run completion semantics [R]
- Completed: all mandatory processing, coverage, reconciliation, and quality checks passed. Specifically: confirmed population fully reconciled; no unresolved material identity work; 100% confirmed opportunities have current L1; every non-L1-hard-excluded confirmed opportunity has current L2 or a justified final Exclude; exactly one current final decision per confirmed opportunity/candidate/policy; every Retain has a completed final detailed evaluation (not merely pending/failed); triggered employer research completed; required URL verification attempts recorded (valid inconclusive statuses allowed, missing attempts not allowed); ranking complete for all evaluated/recommended/review work; checklist passes; Sheets validation passes; Gmail (if enabled) completed/authorized, or explicitly disabled/out of scope with a separate valid status.
- Partial: material work remains pending, deferred for processing, failed, unresolved, or otherwise incomplete. Includes any Retain pending/failed final evaluation, triggered research pending/failed, required URL verification not attempted, L2 Not Evaluated due to interruption, unresolved material identity, checklist failure that does not invalidate all results, partial Sheets write, or similar.
- Failed: fundamental integrity, data-loss, unrecoverable errors, missing required schema/references that prevent a trustworthy result, or security/credential failure affecting integrity. Not every transient error; those are Partial.
- A valid Defer with recorded evidence/reason/confidence is completed screening and does not automatically make the run Partial. It remains visible and is not evaluated. A completed decision to defer is different from unfinished processing. Not Evaluated/pending/failed processing is unfinished and prevents Completed. A recorded processing failure/pending evaluation for a Retain is not successful completion; it makes Partial, or Failed if unrecoverable/data-loss.
- Deferred/Not Evaluated remain visible in reporting. No full-completion claim when mandatory processing remains unfinished.

4. LEVEL 1, LEVEL 2 AND FINAL SCREENING DECISION MODEL

4.1 Separation of records [E/R]
- L1 result: deterministic stage outcome and rule evidence. Persisted separately. One current L1 per opportunity/candidate/policy; historical L1 rows retained.
- L2 result: contextual stage outcome, dimension assessments, exclusion rule/evidence if any, LLM/model/prompt/input hashes. Persisted separately when applicable. One current L2 per opportunity/candidate/policy; historical retained. L2 only when L1=PASSED.
- Final decision: consolidated outcome per opportunity/candidate/policy, with references to the current L1/L2, derivation rule/evidence, reason codes, confidence, current/superseded flags. Exactly one current final decision per opportunity/candidate/policy.
- Do not use an L1 or L2 row as the final decision. Do not conflate stage status with final outcome. The final decision is the reporting/screening-of-record record.

4.2 Database constraints [R]
- Separate tables permit both L1 and L2 records. Partial unique indexes enforce one current L1 and one current L2 per opportunity/candidate/policy. The final decision table has a partial unique index for one current decision per same scope. FKs link decision -> L1 and optional L2. Denormalized l1_status/l2_status plus CHECK constraints enforce the derivation rules; a trigger/integrity function validates against the source tables. L2 insert/update is rejected if L1 is not PASSED. Final decision insert/update is rejected if required stage results are missing/inconsistent, except the explicit interim Not Evaluated decision for pending L2, which must carry a processing reason and be superseded when L2 completes. Cross-table coverage is checked by the pipeline/checklist.
- Historical rows: is_current=false, superseded_by, timestamps; never deleted. If candidate/policy version changes, a new decision version is created; the old version remains current for its version and historical for the new scope.

4.3 Derivation [R]
- L1 HARD_EXCLUDED -> final Exclude, no L2.
- L1 NOT_EVALUATED -> final Not Evaluated, no L2.
- L1 PASSED -> require L2. If L2 missing/pending/uncertain -> final Not Evaluated with reason L2_PENDING/INTERRUPTED/UNCERTAIN; when L2 completes, supersede with the L2 stage outcome.
- L2 EXCLUDE -> final Exclude, with L2 exclusion rule ID, evidence, reason codes, confidence.
- L2 RETAIN -> final Retain.
- L2 DEFER -> final Defer.
- L2 NOT_EVALUATED -> final Not Evaluated.
- The final decision must always be explainable from the current L1/L2 and derivation rule; no orphan decisions.

4.4 L2 exclusion authority and trade-offs [R/A]
Proposed approach:
- L1 performs deterministic exclusions exclusively from explicitly configured hard rules.
- L2 may produce Exclude only when contextual evidence conclusively establishes incompatibility with an explicitly configured candidate requirement. L2 must cite the configured requirement/rule ID, the evidence, reason codes, and confidence. It must not invent new hard constraints or unstated candidate preferences. If evidence is not conclusive, it must return Defer. Prohibited exclusion reasons remain prohibited. Every exclusion must be auditable.
Trade-offs:
- L1-only: simpler, deterministic, highly auditable; may defer explicit contextual requirements that need description/context reading, increasing Not Evaluated/Defer and potentially delaying evaluation.
- L1+L2 proposed: better captures explicit candidate requirements that require contextual judgment; but adds LLM-dependent exclusion risk, inconsistency, and potential over-exclusion. Mitigations: strict rule registry/config binding, evidence quotes, confidence, no unlisted rules, uncertainty->Defer, Python validation/rejection, prohibited-reason guardrails, optional deterministic re-check, full audit history.
- Alternative hybrid: a deterministic candidate-requirement engine extracts/configures explicit requirements and applies them before/within L2; L2 only interprets evidence. This may be safer but requires more config/schema.
- The final authority model (L1-only vs L1+L2 vs hybrid) requires your explicit approval [A]. The proposed default is L1+L2 with strict controls, but do not implement until approved.

4.5 Coverage and prohibited reasons [E]
- 100% L1 for confirmed opportunities; L2 for every non-L1-hard-excluded confirmed opportunity; one current final decision per confirmed opportunity/candidate/policy. Ambiguous/unidentified are outside the screening denominator but in the accountability universe; unresolved material identity blocks Completed.
- Prohibited exclusion reasons remain prohibited: advertised experience, Senior/Lead/Architect titles, missing technologies/skills, missing salary, incomplete/ambiguous descriptions. L2 exclusions must still comply.

5. PRELIMINARY AND FINAL DETAILED EVALUATION

5.1 Exact taxonomies [E]
Technical Alignment: Strong, Moderate, Weak, Insufficient Evidence.
Experience Eligibility: Strong, Moderate, Weak, Insufficient Evidence.
Overall Suitability: Strong Match, Potential Match, Weak Match, Insufficient Evidence, Not Suitable.
Experience Flexibility: Confirmed Flexible, Potentially Flexible, Not Established.
Final recommendation, separate: Recommended, Further Review, Not Recommended.
Maintain independent dimensions. Strong technical alignment must not automatically imply strong overall suitability. Preserve professional software engineering employment versus project-based, internship, or transferable experience; do not represent project work as professional software employment. No arbitrary numerical scores, recommendation quotas, or hidden cutoffs.

5.2 Two-stage process [R]
- Preliminary evaluation for Retain: uses the same exact categories, labeled stage=PRELIMINARY/is_final=false. Identifies technical alignment, experience eligibility, initial suitability, evidence gaps, employer/attribution status, flexibility evidence, and research/verification triggers. It may include a provisional recommendation using the exact recommendation categories, clearly marked provisional.
- Triggered employer research/URL verification enrich evidence. Not every employer.
- Final evaluation/recommendation: derived or updated using enriched evidence. Final supersedes preliminary. If no enrichment is required/not material, final can be derived from preliminary with explicit finalization_basis (e.g., NO_ENRICHMENT_NEEDED, CONFIRMED_BARRIER). If triggered work is pending/failed, final may be pending/BLOCKED; preliminary remains clearly labeled; run Partial (or Failed if unrecoverable).
- If preliminary finds a confirmed mandatory barrier/fundamental mismatch, a final record may be derived from it with an explicit basis rather than skipping the two-stage record. This preserves auditability.

5.3 Versioning, caching, resumption, Sheets [R]
- PostgreSQL: `detailed_evaluations` with stage=PRELIMINARY/FINAL, evaluation_version, is_current, is_final, finalization_status, supersedes_evaluation_id, input/output hashes, reference_packet_id, research_version, verification_version, llm_call/model/prompt, status, categories, recommendation, confidence, evidence/gaps. Partial unique indexes for one current preliminary and one current final per opportunity/candidate/policy. Final supersedes preliminary; preliminary remains historical/current preliminary with its stage label. Processing failure/pending is explicit.
- Caching: preliminary cache key includes base inputs/candidate/policy/reference/prompt/model. Final cache key includes preliminary evaluation ID/hash + research/verification versions + reference/policy/candidate/prompt/model + input hashes. Reuse only valid current assessments. Resume: preliminary exists and research pending -> resume research/verification; final exists and valid -> skip; final invalidated by new evidence -> supersede and rerun. No repeated LLM calls for unchanged inputs.
- Sheets: add Evaluation Stage/Finalization Status, Preliminary Version/Date, Final Version/Date, and Research/Verification status columns. Dimension/recommendation columns show the current authoritative assessment (final if available; otherwise clearly labeled preliminary via Evaluation Stage). This distinguishes preliminary vs final without duplicating every field. PostgreSQL remains the detailed two-row history.
- Derivation/recommendation: use the previously proposed matrix/mapping, subject to approval [A]: Strong+Strong -> Strong Match; Strong/Moderate combinations -> Potential Match; Weak combinations -> Weak Match or Not Suitable per approved rules; Insufficient Evidence -> Insufficient Evidence unless a confirmed barrier override applies. Final recommendation mapping: Strong Match -> Recommended; Potential Match -> Further Review; Weak Match -> Further Review (proposed); Insufficient Evidence -> Further Review; Not Suitable -> Not Recommended; confirmed barrier/mismatch -> Not Recommended. Weak Match -> Further Review and the matrix/override are [A] items.
- Employer flexibility evidence and alternative acceptance remain independently persisted and mapped as in section 6. Professional-versus-project evidence is recorded in both preliminary and final; project work is never represented as professional software employment.

5.4 Rules requiring approval [A]
- The exact derivation matrix, Weak+Weak -> Not Suitable cell, mandatory-barrier override, and recommendation mapping (especially Weak Match -> Further Review).
- Preliminary finalization rules: whether a confirmed preliminary barrier can produce a final record without enrichment, and how pending triggered work affects finalization.
- Whether preliminary may include a provisional recommendation or only preliminary suitability/inputs.

6. EMPLOYER RESEARCH AND URL VERIFICATION

6.1 Employer research [R/E]
- Triggered proportionately by identified uncertainty/evaluation gaps, not indiscriminately. Triggers: experience gap/Weak, adjacent industry/transition, unclear employer/agency attribution, location/remote acceptance uncertainty, ambiguous mandatory requirement, missing description material to evaluation, contrary/uncertain flexibility evidence.
- Distinguish hiring company, recruitment agency, job-board publisher, end client, and unknown wherever evidence permits. Unknown remains explicitly unknown.
- Record findings, sources/URLs, employer flexibility evidence (five-value), experience alternative acceptance (four-value), derived experience flexibility (three-value), contrary evidence, limitations, trigger/scope, and versions.
- Do not research every employer. If triggered research is pending/failed, final evaluation is blocked/Partial; if not triggered, record NOT_REQUIRED with rationale.

6.2 Two evidence systems, independently persisted [E/R]
A. Employer flexibility evidence: Explicit, Supporting, No evidence found, Contrary, Unclear.
B. Experience-requirement alternative acceptance: Flexible, Equivalent accepted, Context-dependent, Unclear.
Do not collapse these into one source field. Preserve original classifications, evidence, provenance, scope/aspect, and contrary evidence.
Precedence-aware derivation of Confirmed Flexible / Potentially Flexible / Not Established:
- Per requirement/aspect, gather both evidence systems with scope, source, directness, strength.
- If direct Contrary evidence applies to the same aspect/requirement as the candidate's relied-on evidence -> Not Established with contrary_evidence=true/conflict=true; preserve all other evidence. Do not let weaker Supporting, or generic Explicit for a different aspect, overwrite it for that aspect.
- If no contrary and direct Explicit acceptance applies to the relied-on aspect -> Confirmed Flexible.
- If no contrary/explicit and Supporting applies -> Potentially Flexible.
- If only Context-dependent, Unclear, or No evidence -> Not Established, with basis.
- If evidence conflicts across aspects, derive per aspect and store an overall result plus conflict details. Do not hide the conflict. If the candidate relies on multiple paths, the overall result should reflect the most restrictive applicable path unless a specific path is clearly sufficient; record the basis. (The exact conflict-resolution rule may need approval [A].)
- Map old employer flexibility: Explicit -> Confirmed Flexible; Supporting -> Potentially Flexible; No evidence/Unclear -> Not Established; Contrary -> Not Established + contrary flag.
- Map old alternative acceptance: Flexible/Equivalent accepted -> Confirmed Flexible with subtype; Context-dependent -> Potentially Flexible with basis=context_dependent_not_explicit; Unclear -> Not Established.
- Store both original classifications and the derived three-value result. Never overwrite originals.

6.3 URL verification [E/R]
- Three independent statuses: URL Accessibility Status, Listing Active Status, Application Destination Status.
- Preserve original and canonical URLs, attempts, timestamps, methods, HTTP results, blockers/CAPTCHAs, evidence. Separate attempt rows.
- Blocked request/CAPTCHA/network guard/inusable verification method is inconclusive, not proof the listing is invalid. HTTP 200 alone is not proof of active status or application acceptance.
- Attempt required for required URLs per Retain; missing attempt -> finalization pending/Partial. Valid inconclusive status -> record, not invalid. No fabricated active/accepting status.

7. SKILL EXECUTION AND DYNAMIC REFERENCE-LOADING CONTRACT

7.1 Principles [E/R]
- SKILL.md is Hermes' main workflow manual and entry point. Reference files are authoritative domain methodology, rubrics, examples, and decision rules.
- Hermes orchestrates, loads the skill, reads/ assembles references, prepares tasks, and invokes the LLM. The LLM reasons structured assessments. Python deterministically validates/persists/reports. PostgreSQL is the source of truth.
- Do not assume that loading SKILL.md automatically places every reference into LLM context. Do not rely on the model to discover files through unrestricted tool calls.
- Prefer a deterministic reference-pack builder that Hermes invokes before each LLM reasoning task. The builder reads actual reference content, selects stage-relevant material, validates required references, and returns a versioned packet. The LLM receives the packet content (or a stable packet ID plus content) as part of its context. External research tools may be used for evidence, but not for reference discovery.

7.2 Skill discovery and loading [R]
- Hermes skill registry/loader identifies the jobquest skill and root `.agents/skills/jobquest/`. SKILL.md is the manual.
- Add/extend a versioned reference manifest (e.g., `references.manifest.yaml` or JSON) listing skill version, reference files, SHA-256, section anchors, stage applicability, mandatory flags, and loading mode (full file/section). This is an addition to, not a replacement for, the existing references. If Hermes already provides a manifest, adapt it; do not duplicate conflicting authority.
- SKILL.md contains the workflow stages, stage-to-reference map, reference-loading rules, context-assembly rules, output contracts, Python/Hermes boundaries, safety/approval rules, and a clear instruction that references must be read through the reference pack. It should not duplicate the full content of references.
- The reference-pack builder validates: skill exists; manifest valid; required files exist/readable; hashes match expected/current versions; required sections/anchors present; no missing mandatory reference. On failure, fail closed: no LLM call, record packet status invalid/missing, run Partial/Failed depending integrity. Hermes cannot silently omit a required reference.

7.3 Stage-to-reference loading [R]
- L2 screening: SKILL.md + discovery-workflow.md (screening/normalization/identity/coverage as relevant) + job-evaluation.md (experience requirements, alternative acceptance, employer flexibility, incomplete information) + configuration.md (policy loading/precedence/location/screening) + opportunity-discovery.md (duplication/identity if needed) + safety-and-approvals.md. Not reporting.md or resume-intelligence.md unless the task explicitly needs them.
- Preliminary evaluation: SKILL.md + job-evaluation.md (rubric, experience, professional vs project, employer flexibility, incomplete information) + employer-research.md (attribution/flexibility evidence) + configuration.md + discovery-workflow.md (evaluation stage) + safety-and-approvals.md.
- Final evaluation: same as preliminary plus research/verification records and any changed references; reporting.md only if output mapping is needed (better handled by Python).
- Employer research: SKILL.md + employer-research.md + job-evaluation.md (requirement context) + configuration.md + safety-and-approvals.md.
- URL verification: primarily Python; if LLM interpretation of evidence is needed, a small packet with employer-research.md/safety-and-approvals.md and the specific evidence. Otherwise no LLM.
- The manifest/stage map should be explicit and testable. If a stage needs a reference, the builder must include it; no silent omission.

7.4 How Hermes actually reads references and supplies them [R]
- Before each LLM call, Hermes invokes a deterministic reference-pack builder (Python/CLI or plugin tool) with stage, candidate/policy versions, scope IDs, and output schema. The builder:
  - loads/validates SKILL.md and the manifest;
  - selects stage-specific references/sections using the map and mandatory flags;
  - reads actual file content (not filenames);
  - assembles a ReferencePacket with skill instructions, reference content, section IDs/versions/hashes, included/excluded list, manifest hash, and a mandatory-rules completeness check;
  - returns the packet or a stable packet ID plus content.
- The LLM receives the packet content in its context, clearly delimited. The model does not need to browse for references. For employer research, Hermes may use web/research tools for evidence, but reference content is preloaded.
- Context assembly order: (1) skill/workflow instructions and boundaries; (2) task-specific instructions (stage, versions, scope, exact output schema, reason codes, prohibited reasons, what not to do, determinism/idempotency); (3) reference content (only relevant references/sections, with IDs/versions/hashes); (4) candidate profile/preferences/policy relevant data (filtered; full profile in DB/config, with hashes); (5) job evidence (normalized listing/description, source provenance, prior L1/L2/preliminary/final results, research/verification findings); (6) prior/superseded decisions if needed for continuity/contradiction checks; (7) output JSON schema/validation rules.
- Different stages receive different packs. Do not load every reference into every request. Use section-level extraction; if section extraction cannot prove completeness, include the full relevant file. A mandatory-rules digest may be included as an index/checklist, not as a replacement for the full relevant text. Record packet size/hash.

7.5 Required-reference checks, versions, and reevaluation [R]
- Manifest includes reference version/hash and section hashes. Every assessment records skill_version, reference_packet_id, reference_manifest_hash, included reference IDs/versions/section hashes, policy_version, candidate_version, prompt_version, model, input_hash, output_hash.
- If a referenced section relevant to an assessment changes, mark dependent assessments stale/reeval_required; do not silently reuse. If a change is outside the used sections and the packet hash is unchanged, reuse may be valid; if in doubt, invalidate. Cache keys include reference packet/section hashes. Keep history; do not delete.
- L2: packet for screening; L2 result records packet/versions. Preliminary evaluation: packet for evaluation; preliminary records it. Employer research: packet for research; findings record it. Final evaluation: new packet including preliminary + research/verification + any reference changes; final records it and supersedes preliminary. If references changed, final must use the new packet; preliminary remains historical.
- Reference changes trigger an impact analysis: which decisions/evaluations/caches depend on the changed sections; mark stale/reeval_required; do not silently reuse. This supports auditability and consistency.

7.6 Distinguishing instruction layers [R]
- Skill workflow instructions: how to run JobQuest, stage gates, tool/Python boundaries, safety/approval, reporting/checklist expectations.
- Task-specific instructions: this run/stage/opportunity/candidate/policy, output schema, constraints, reason codes, prohibited reasons, determinism/idempotency, what not to do.
- Reference content: domain methodology, rubrics, examples, decision rules, evidence standards.
- The LLM receives all three, clearly labeled. Task-specific instructions govern the current task within the skill's policies; reference content is authoritative for domain rules; Python is authoritative for deterministic validation/persistence. Do not put deterministic exclusion rules only in the prompt.

8. LLM PROMPT/CONTEXT CONSTRUCTION AND OUTPUT-VALIDATION PROTOCOL [R]

8.1 Prompt/context construction
- Use the reference-pack and context assembly in section 7. Include only relevant, redacted/limited data; full profiles/payloads remain in PostgreSQL/config. Include stable IDs/hashes and a clear data/provenance section.
- Provide the exact output schema (JSON), enums/categories, reason-code catalog, configured exclusion rule IDs, prohibited reasons, required evidence fields, confidence semantics, professional-vs-project distinction, and instructions not to invent facts, new constraints, or unstated preferences.
- For L2, include L1 result and policy; for preliminary, include L1/L2 and candidate/policy/reference/job evidence; for final, include preliminary, research/verification findings, and any prior final/superseded records; for employer research, include requirement/attribution context and evidence boundaries.
- Do not include unrelated references or entire raw payloads unless needed; if needed, justify and record.

8.2 Output validation and persistence [R]
- Python validates: schema/types, exact enums/categories, required fields, reason-code validity, configured L2 exclusion rule IDs, prohibited reasons absent, evidence sufficiency for Exclude, confidence present, no numeric scores/quotas, no invented facts, source/provenance references, professional-vs-project distinction, employer attribution/URL fields where required, and one-current-decision constraints.
- L1/L2/final derivation: Python applies the derivation rules; if the LLM output conflicts with deterministic rules, Python rejects/corrects rather than persisting an invalid result.
- Invalid output: do not persist as valid; record INVALID_OUTPUT. Make one focused correction attempt with a new call ID and explicit reason, or mark Not Evaluated/Partial and require review. Do not blind-retry indefinitely. If the correction call is uncertain, apply the uncertain-call policy.
- Uncertain/interrupted calls: persist intent before invocation, response immediately after receipt; distinguish known success, known failure, interrupted, uncertain. Reconcile where the provider supports it; do not blindly retry where the previous call may have succeeded; apply explicit retry/approval policy; never treat unknown cost as zero. Apply equivalent principles to Sheets/Gmail external operations; do not promise exactly-once unless the provider guarantees it.
- Persist every LLM call and assessment cache entry with model/prompt/reference/input/output hashes, tokens/cost where available, status, and timestamps.

9. CONFIGURATION AND POLICY STRUCTURE [R; illustrative]

Existing keys and precedence remain. Add optional blocks; do not hardcode India or other country/eligibility rules in the engine.

```
database:
  backend: postgres
  dsn_env: JOBQUEST_DATABASE_URL
  schema: jobquest
  statement_timeout_ms: ...
  lock_timeout_ms: ...

location_policy:
  version: 1
  india: {eligible: true, remote: true, onsite: true, hybrid: true}
  international_remote:
    require_explicit_india_acceptance: true
    acceptance_sources: [job_description, employer_research]
    no_explicit_acceptance: defer
    explicit_non_acceptance: exclude
  relocation: {assumed: false, if_required: defer}
  unclear: {outcome: defer, reason: LOC_UNCLEAR}
  countries: {india: ["IN"]}
  remote_indicators: [...]

screening:
  enabled: true
  level1:
    hard_exclusions:
      role_profiles: []
      skills: []
      industries: []
      employment_types: []
    evaluate_actual_responsibilities: true
    prohibited_exclusion_reasons:
      - experience_mismatch
      - senior_title
      - missing_technology
      - missing_salary
      - incomplete_description
  level2:
    enabled: true
    exclude_authority: configured_contextual_requirements   # proposed; [A]
    contextual_exclusions: []   # explicit rule IDs/requirement text/evidence expectations
    dimensions: [role_relevance, technical_relevance, experience_compatibility, responsibilities, geographic_eligibility]
    outcomes: [Retain, Exclude, Defer, Not Evaluated]
    uncertainty_outcome: Defer

evaluation:
  dimensions: [technical_alignment, experience_eligibility, overall_suitability]
  technical_alignment: [Strong, Moderate, Weak, Insufficient Evidence]
  experience_eligibility: [Strong, Moderate, Weak, Insufficient Evidence]
  overall_suitability: [Strong Match, Potential Match, Weak Match, Insufficient Evidence, Not Suitable]
  experience_flexibility: [Confirmed Flexible, Potentially Flexible, Not Established]
  employer_flexibility_evidence: [Explicit, Supporting, No evidence found, Contrary, Unclear]
  alternative_acceptance: [Flexible, Equivalent accepted, Context-dependent, Unclear]
  recommendation_categories: [Recommended, Further Review, Not Recommended]
  derivation_version: 1
  require_professional_vs_project: true
  preliminary_final: {enabled: true, research_triggers: [...], verification_required: true}

employer_research:
  enabled: true
  triggers: [...]
  max_per_run: ...
  require_sources: true

url_verification:
  required_for: retain
  accessibility_status: [reachable, unreachable, blocked_or_challenged, not_checked, unknown]
  active_status: [active, closed, expired, unknown, not_checked]
  application_destination_status: [accepting_applications, not_accepting_or_closed, unreachable_or_blocked, not_provided, not_checked, unknown]
  blocked_is_invalid: false

reporting:
  schema_version: 2
  tracker_base_columns: 22
  run_history_base_columns: 20
  append_only_new_columns: true
  checklist_required: true
  sheets_validation_separate: true
  gmail_validation_separate: true
  gmail:
    enabled: true_for_initial_pilot
    max_runs: 3
    recipient: ...
    authorization_per_run: true

persistence:
  backend: postgres
  schema_version: 1
  backup_before_migration: true

llm:
  model: ...
  prompt_version: ...
  budget_calls: ...
  budget_cost: null
  unknown_cost_policy: stop_or_approve
  uncertain_call_policy: reconcile_then_approve_or_explicit_retry

references:
  manifest: .agents/skills/jobquest/references.manifest.yaml
  validation: fail_closed
  stage_map: ...
  section_hashing: true
  reevaluation_on_change: true
```

These are proposed keys/defaults, not existing configuration. Exact values and the Gmail pilot count need confirmation where noted. The existing configuration keys/precedence remain.

10. COST, CACHING, IDEMPOTENCY AND RECOVERY [R]

10.1 LLM calls
- Persist call intent before invocation with idempotency key, scope, stage, model, prompt version, input hash, and budget reservation if applicable. Then invoke.
- Persist response immediately after receipt: output hash, tokens, cost where available, status, timestamps. Use short transactions; do not hold DB transactions during external calls.
- States: INTENT_PERSISTED, IN_FLIGHT, SUCCEEDED, FAILED_KNOWN, INTERRUPTED, UNCERTAIN, INVALID_OUTPUT, REJECTED, CACHED_REUSED. Known failure = provider explicit rejection/error before/without processing. Interrupted/uncertain = crash/timeout/ambiguous network; the provider may have processed it.
- Reconcile uncertain calls where the provider supports idempotency keys/request lookup. If processed, retrieve/persist the result; if not, mark not processed and allow an explicit retry. If reconciliation is unavailable, do not blind-retry; require approval or an explicit policy, and record the uncertainty/cost risk.
- Retry policy: no blind automatic retry for uncertain calls. Use the same idempotency key if the provider supports it; otherwise treat as a potentially duplicate call/cost and require explicit approval. Known failures may be retried per policy if safe/idempotent. Invalid output is a known response but not a valid result; one focused correction attempt or escalate.
- Cost: unknown cost is NULL with cost_known=false; never zero. Budgets are configurable; treat uncertain cost conservatively (reserve/unknown -> stop/approve when budget is tight). Record actual/estimated cost and provenance; do not report estimates as actual charges.

10.2 Caching/idempotency
- Cache key includes entity/opportunity, candidate/policy/prompt/reference versions, relevant input hashes, and stage. Reuse only valid current assessments. L1 deterministic needs no LLM cache. L2/preliminary/final/research use cache/unique records. Resume suppresses unchanged calls. Same-run duplicates counted once.
- Idempotency keys for raw ingestion, LLM calls, decision/evaluation persistence, and external submissions where applicable. Unique constraints/partial indexes enforce one current decision/evaluation per scope.

10.3 Run recovery
- Persist run/stage status, attempts, checkpoints, pending/failed/blocked work, and external submission intents. Resume without repeating completed work. Crash after L1 -> skip L1; after preliminary -> resume research/verification/final; after Sheets write before Run History -> reconcile/read back, do not blind-retry; complete or record Partial. Repeat same run ID must not duplicate records/calls; a new run may add a Run History record.

10.4 External Sheets/Gmail uncertainty [R]
- Persist submission intent/idempotency key before API call; record response immediately. If interrupted/uncertain, reconcile via provider read-back/list where supported (Sheets read-back; Gmail thread/search lookup if available). Do not promise exactly-once unless the provider guarantees it. Sheets upserts are naturally idempotent by job ID/URL; Run History needs a run-ID guard; Gmail send needs dedupe/read-back and explicit retry/approval. If uncertain, mark the operation UNCERTAIN, require reconciliation/manual approval, and do not report success.

11. GOOGLE SHEETS SCHEMA V2 AND MIGRATION STRATEGY

11.1 Established constraints [E]
- Preserve all existing 22 Tracker columns and 20 Run History columns, including order. Append approved new columns only. Preserve Application Status and Notes as user-managed; do not overwrite. Maintain separate Sheets and Gmail validation results. Run the pre-submission checklist against actual persisted records. Derive Run Status from complete pipeline state, not merely successful Sheets sync. Validate reporting counts against PostgreSQL. Do not add a third worksheet unless a compelling reason is presented and approved. Historical unrecoverable values remain Unknown, Not Evaluated, or Not Established; never invent historical assessments. The 30 existing Tracker records must be preserved; their contents were not verified, so do not assume historical evaluation details. Gmail remains optional; initial rollout is enabled for the initial few daily runs to observe the workflow, then potentially disabled while retaining implementation/configuration. Google Sheets remains the primary tracker.

11.2 Proposed appended Tracker columns [R; exact list needs approval]
After the existing 22:
23 Screening Decision
24 Screening Reason Codes
25 Level 1 Result
26 Level 2 Result / Exclusion Rule
27 Technical Alignment
28 Experience Eligibility
29 Overall Suitability
30 Experience Flexibility
31 Employer Flexibility Evidence
32 Recommendation
33 Employer Attribution
34 Employer Research Status
35 URL Accessibility Status
36 Listing Active Status
37 Application Destination Status
38 Evaluation Stage / Finalization Status
39 Preliminary Evaluation Version/Date
40 Final Evaluation Version/Date
41 Rank
42 Rank Basis

Proposed appended Run History columns after the existing 20:
21 Pipeline Status
22 Coverage/Reconciliation Summary
23 Screening Counts
24 Evaluation Counts (preliminary/final)
25 Recommendation Counts
26 Pre-submission Checklist Status
27 Sheets Validation Status
28 Gmail Validation Status
29 Checklist Failures / Limitations
30 LLM/Cost/Reference Status

These are proposed; the additive v2 approach and base preservation are established.

11.3 Migration/backfill [R]
- Before any live change: export/backup Tracker/Run History, plugin state, provider usage, and PostgreSQL if applicable. Freeze/coordinate writes as appropriate.
- Add schema version 2 and append columns only. Do not reorder/rewrite/clear existing columns. Implement an explicit upgrade/verification path that accepts base 22/20 plus approved v2 headers; do not use exact full-header equality that rejects additive columns.
- Existing 30 rows: preserve; new fields NULL or explicit Unknown/Not Evaluated/Not Established where appropriate. Do not infer evaluations, flexibility, URL statuses, recommendations, or final/preliminary stage. Preserve existing free-text content. If historical details exist in free text, retain them; structured new fields remain unknown.
- Validate row counts, headers, user-managed fields, URL preservation, duplicate/job IDs before/after. Rollback: restore backup or drop only approved added columns if authorized; never delete historical rows; prefer forward-fix/new version. Run checklist after upgrade; failure -> Partial/Failed, no full-completion claim.
- Run History is append-only; no updates/deletes of prior records. Add one record per complete sync/run with accurate counts/status, or a Partial/Failed record on failure as appropriate.

11.4 Run Status/counts/checklist [R]
- Derive Run Status from pipeline/coverage/reconciliation/quality checks, not tracker cleanliness. Completed only per section 3.2. Partial for material unfinished work. Failed for integrity/data-loss/unrecoverable. Counts from PostgreSQL: confirmed opportunities, L1/L2 required/completed, final decision counts, Retain/Exclude/Defer/Not Evaluated, Retain with completed/pending/failed final evaluation, recommendation counts, unresolved identity/ambiguous/unidentified, reference/LLM/cost status.
- Checklist reads actual PostgreSQL and post-write Sheets; validates coverage/reconciliation, one-current-decision, L1/L2/final consistency, Retain final-evaluation completeness, taxonomy/prohibited reasons/exclusion evidence, attribution, URL statuses, counts vs PostgreSQL, user-managed fields, URL discrepancies, ambiguous matches, schema/base compatibility, separate Sheets/Gmail validation, and reference/LLM/cost status. Mandatory failure blocks Completed/submission and is recorded. No blind external retry.

12. FILE-BY-FILE IMPLEMENTATION PLAN [R]

12.1 New components
- scripts/jobquest_db.py or scripts/db.py: connection/transactions/health/schema-version/timeouts/advisory run lock.
- migrations/0001_init.sql and scripts/migrate.py: versioned migrations, schema_migrations, backup hooks, forward-fix/downgrade policy.
- scripts/normalization.py: canonical URLs, raw normalization, employer/agency attribution, experience/skills extraction with provenance, source refs, identity keys.
- scripts/opportunity_repository.py or pipeline_repository.py: raw/opportunity/alias/source/identity-review upserts, incremental persistence, coverage/reconciliation queries.
- scripts/screening.py: L1 rules, L2 input/output validation, contextual exclusion rule binding, decision persistence/history, one-current-final enforcement, derivation.
- scripts/evaluation.py: exact category schema, preliminary/final evaluation, dimension table, flexibility/evidence mapping, professional-vs-project rules, derivation/recommendation, ranking, processing failure/pending.
- scripts/verification.py: three URL statuses/attempts, blocked/inconclusive handling, employer research triggers/records.
- scripts/reference_pack.py or scripts/references.py: manifest validation, stage-specific section selection, actual file reads, packet assembly/hashing, mandatory-reference checks, reevaluation impact.
- scripts/llm_context.py or prompt builder: context assembly, output schema, redaction/size limits, packet injection.
- scripts/llm_calls.py or pipeline call ledger: intent/response persistence, uncertain/interrupted states, reconciliation, retry/approval, cost/tokens.
- scripts/pipeline.py or pipeline_controller.py: run state machine, stage checkpoints, idempotency, cache/budget orchestration, coverage reconciliation, checklist orchestration.
- scripts/reporting.py or extensions in jobquest_sheets.py: PostgreSQL-to-Sheets projection, schema v2, counts/status derivation, separate Sheets/Gmail validation, checklist read-back.
- references.manifest.yaml (new, alongside existing references): skill/reference versions, hashes, section anchors, stage applicability, mandatory flags.
- tests/test_postgres_persistence.py, test_normalization_identity.py, test_screening_decision_model.py, test_evaluation_preliminary_final.py, test_verification_research.py, test_reference_loading.py, test_llm_context_validation.py, test_llm_uncertain_calls.py, test_pipeline_resume.py, test_reporting_checklist.py, test_cost_idempotency.py.

12.2 Extend/modify existing files
- pyproject.toml: add psycopg (and optionally psycopg_pool); keep existing dependencies/console script/package layout.
- scripts/jobquest_cli.py: additive operations; preserve existing operations/envelope/exit codes/error behavior; preserve `_load_project_env` exactly.
- scripts/discovery_orchestrator.py: optional persistence callback for incremental raw-listing writes; keep default in-memory behavior/tests compatible. Do not redesign adapters/planner.
- scripts/jobquest_sheets.py: additive schema v2, header/upgrade policy, new-column projection/validation, counts/status from PostgreSQL, separate Sheets/Gmail validation, checklist integration; preserve base 22/20, user-managed fields, URL preservation, ambiguous matching, dry-run, existing tests where compatible.
- plugins/hermes/tools.py, schemas.py, plugin.yaml: add reference-pack/tool or pipeline/status/validation tools only if needed; preserve existing jobquest_search/resume/expand and CLI bridge. Alternatively Hermes calls the CLI directly.
- .agents/skills/jobquest/SKILL.md: add a reference-loading/execution section, stage-to-reference map, context-assembly/validation rules, and links; keep it the entry point; do not duplicate detailed reference content. Extend, do not replace.
- .agents/skills/jobquest/references/*.md: extend affected files with new screening/L1-L2/final/preliminary-final, exact taxonomies, flexibility/evidence mapping, URL statuses, attribution, reference-version/reevaluation rules, and reporting/checklist changes. Preserve existing requirements/examples unless demonstrably obsolete/contradictory. Add the manifest rather than replacing files.
- config/local/preferences.yaml and config/examples/preferences.example.yaml: add optional database/location/screening/evaluation/research/verification/reporting/Gmail/LLM/reference blocks; preserve existing keys/precedence. Local changes require approval/backup; examples are templates.
- config/examples/candidate.example.yaml and config/examples/sheets.example.json: extend only as needed for new optional fields; preserve existing contracts.
- scripts/test_persistent_spreadsheet.py: add/update tests for v2 additive headers, checklist, counts from PostgreSQL, separate validation, 30-row preservation/backfill, preliminary/final distinction. Preserve existing append/update/URL/ambiguous/dry-run/run-history tests.
- Documentation: docs/cli-contract.md (additive operations, preserve v1), docs/source-adapter-contracts.md (raw listing vs opportunity/normalization/incremental persistence if needed), and any other affected reference. Do not rewrite unaffected sections.

12.3 Remain untouched unless a demonstrated dependency requires change
- Provider adapters (Jooble, Naukri, Indeed, Adzuna), Apify client, provider HTTP, provider quota, planner, planner config adapter. They own provider mechanics/quotas; the persistence/normalization layer consumes their contracts.
- Existing CLI operations planner.initial/planner.expand/discovery.execute and behavior.
- Existing plugin discovery tools/PluginState usage for execution_state/observations during transition.
- Existing Sheets sync behavior where compatible (URL preservation, ambiguous matching, user-managed fields, dry-run, Run History append semantics).
- Existing tests/documentation sections not affected.
- The uncommitted `_load_project_env` change, exactly.

Why: no demonstrated dependency requires redesigning providers, planner, plugin discovery, or existing sync behavior. The smallest path is a persistence/identity layer, two-stage evaluation, reference-pack/prompt/validation services, additive reporting, and tests, preserving existing assets/contracts.

13. REVISED IMPLEMENTATION PHASES, DEPENDENCIES, EXIT CRITERIA [R]

Phase 0 — Design approval
- Approve this final blueprint, L2 exclusion authority model, derivation/recommendation rules, ambiguous/material identity treatment, schema v2 column list/migration/backfill, LLM model/budget/uncertain-call policy, reference-pack mechanism, and Gmail pilot specifics.
- Exit: explicit approval and frozen design/config key list. Dependency: none.

Phase 1 — Foundation: PostgreSQL, normalization, identity, incremental persistence, reference manifest/loading contract
- Create/apply schema/migrations; connection/transaction helpers; raw_listings, opportunities, aliases, opportunity_sources, identity_reviews, runs/stages, llm_calls/cache/idempotency, audit/migrations; optional discovery persister hook; reference manifest and pack-builder skeleton.
- Ingest existing plugin-state/backup records as raw listings; produce new identity/reconciliation report; do not treat 1,138 as verified. Test migrations up/down, constraints, rollback, backup/restore, canonical URLs, source refs, ambiguous/unidentified preservation, 1,360 raw records, new count/reconciliation, reference manifest validation. Existing 433 tests pass.
- Dependency: Phase 0.

Phase 2 — Level 1 screening
- Configured hard rules only, actual-responsibility evaluation, prohibited-reason guardrails, reason codes, L1 result persistence/history, one-current-L1, derivation to final/not-evaluated, idempotency. Every confirmed opportunity gets L1; hard-excluded -> Exclude; passed -> L2; not evaluated -> Not Evaluated.
- Tests: all L1 outcomes, prohibited reasons never exclude, one current L1, invalid/duplicate, coverage 100% L1, idempotency.
- Dependency: Phase 1.

Phase 3 — Level 2 contextual LLM screening
- Prepare/persist protocol, Hermes integration, reference pack, schema/evidence/rule validation, L2 results, final decision derivation/supersession, cost/call ledger/uncertain states, cache/idempotency. Every non-hard-excluded confirmed opportunity gets L2 or explicit Not Evaluated/processing record. L2 exclude only with configured rule/conclusive evidence; uncertainty -> Defer (under the proposed authority model, subject to approval).
- Tests: fake LLM success/invalid/duplicate/out-of-order, missing reasons/evidence, invalid rule IDs, one current L2/final, no L2 for L1-excluded, coverage, uncertain calls, resume/no repeats, cost unknown.
- Dependency: Phase 2.

Phase 4 — Preliminary evaluation, triggered employer research, URL verification
- Preliminary evaluation with exact taxonomies, dimension table, flexibility/evidence mapping, professional-vs-project, attribution/gaps/triggers. Triggered research/URL verification (not every employer) with persistence, three independent URL statuses, blocked/inconclusive handling, old/new evidence systems. Versioning/caching/resumption.
- Tests: Retain-only, exact categories, dimension independence, professional vs project, mandatory professional employment with/without accepted alternatives, unclear alternatives, contrary evidence, attribution, separate URL statuses, blocked not invalid, research triggers/max, preliminary vs final versioning, resume/no repeats.
- Dependency: Phase 3.

Phase 5 — Final evaluation and ranking
- Final evaluation/recommendation derived/updated with enriched evidence; supersede preliminary; pending/failed triggered work handling; derivation matrix/recommendation; deterministic ranking from final persisted assessments; no scores/quotas.
- Tests: final supersedes preliminary, pending research/verification -> pending/Partial, confirmed barrier finalization, derivation/mapping, ranking determinism/tie-breaks, no scores/quotas, resume/no repeated calls.
- Dependency: Phase 4.

Phase 6 — Reporting v2, migration/backfill, checklist
- Additive Sheets schema, projection from PostgreSQL, counts/status derivation, separate Sheets/Gmail validation, checklist read-back, 30-row preservation/backfill with Unknown/Not Evaluated/Not Established, no third worksheet unless approved.
- Tests: v2/base compatibility, 30 rows preserved, user-managed fields, URL discrepancies, ambiguous matches, dry-run no writes, sync-success-not-completion, checklist blocks, separate Gmail out-of-scope, counts equal PostgreSQL, preliminary/final distinction in Sheets.
- Dependency: Phases 1–5; explicit migration approval/backup.

Phase 7 — Offline end-to-end acceptance on existing dataset
- Full pipeline with deterministic fake LLM/Sheets/HTTP, reference packs, uncertain-call/external-operation simulations, crash/resume, idempotency, cost limits, partial sources, checklist failures, sync-only success. Existing dataset 1,360 raw/1,138 legacy; new identity/reconciliation. All existing/new tests. No live calls/writes.
- Exit: all acceptance criteria in section 14, including four-population coverage, 100% L1, L2 for all non-hard-excluded, one current final, Retain final-evaluation completeness, preliminary/final versioning, counts reconciled, no duplicate calls/records, correct Completed/Partial/Failed, explicit unknown/historical values.
- Dependency: Phases 1–6.

Phase 8 — Separately authorized live pilot
- Only after offline acceptance and explicit live approval. Small monitored runs; backups/rollback; optional Gmail initial few daily runs if enabled; compare behavior; no automatic applications/contact actions.
- Exit: operational acceptance and explicit continue/adjust/disable-Gmail decision. Dependency: Phase 7 + separate live authorization.

14. OFFLINE TEST AND ACCEPTANCE STRATEGY [R]

14.1 Fixtures/execution
- Use existing plugin state as primary fixture: 119 tasks, 1,360 Jooble records, 1,138 current-key unique; backup 85 tasks/0 records. Copy to temp; do not modify live. Treat 1,138 as legacy, not verified. Include synthetic cases: URL variants, same source ID, same title/company/location different description, ambiguous near-duplicate, missing company/location, unclear remote/onsite, relocation, higher experience, Senior/Lead/Architect, missing technology, professional-only vs project-only, mandatory professional employment with/without accepted alternatives, unclear alternatives, contrary flexibility, invalid LLM output, duplicate decisions, missing reasons, checklist failure, blocked URL/CAPTCHA, uncertain LLM/external calls, reference missing/changed.
- Deterministic fake LLM with scripted responses; fake Sheets/HTTP. Isolated PostgreSQL test databases from migrations; pure unit tests without DB where possible. No network/external calls/real Sheets/Gmail writes/live checks. Run with cache/bytecode writes disabled when workspace must remain unchanged.
- Reference-pack tests: skill/manifest discovery, stage-specific selection, actual file reads, missing/changed reference fail-closed, mandatory-section completeness, packet hash/versions, no all-references loading, context assembly order, token/size limits.

14.2 Required coverage
- Screening: all outcomes/reasons; L1 for every confirmed; L2 for every non-hard-excluded; L1+L2/exclusion authority (test both proposed models or the approved one); hard exclusion by actual responsibilities vs title; location matrix; no exclusion for experience/Senior-title/missing tech/missing salary/incomplete description; one current final; invalid/duplicate decisions; L2 pending -> Not Evaluated; historical decisions; ambiguous/unidentified separate.
- Identity/dedup/provenance: canonical URLs, source IDs, cross-source same job, ambiguous not merged, unidentified preserved, all source refs, 1,360 raw/1,138 legacy reconciliation, four populations/coverage measures, unresolved material identity blocks Completed.
- Evaluation: exact taxonomies; preliminary/final separation/versioning; dimension independence; Strong tech + Weak experience not Strong Match; professional vs project/internship/transferable; mandatory professional employment with/without accepted alternatives; unclear alternatives; flexibility/evidence mapping and contrary precedence; recommendation derivation; employer/agency attribution; separate URL statuses; confidence separate; no scores/quotas; ranking from final.
- Failure handling: adapter/task failures, partial results, invalid/duplicate LLM responses, missing evidence, dimension/recommendation inconsistency, LLM uncertain/interrupted, Sheets/Gmail uncertain writes, read-back failures, Run History append failure, checklist failure; correct Partial/Failed, no duplicate writes, guarded retries, no silent success.
- Idempotency/resume: repeat run no duplicate decisions/evaluations/rows/LLM calls; crash after L1/preliminary/research/final/Sheets-before-Run History resumes without repeats; same-run duplicates once; partial sources preserve pending/coverage gaps; uncertain external operations reconcile or require approval.
- Accurate status: sync success with incomplete evaluation -> Partial, not Completed; pending/failed Retain evaluation -> Partial/Failed, not Completed; valid Defer with evidence does not automatically Partial; Not Evaluated/pending does; failed check -> Partial/Failed; Gmail out of scope separate non-OK; deferred/Not Evaluated visible; counts from PostgreSQL; no Completed when mandatory work remains.
- Reporting validation: schema v2/base compatibility, 30-row preservation/backfill, user-managed fields, URL discrepancy, ambiguous match, dry-run no writes, Run History counts equal PostgreSQL, separate Sheets/Gmail validation, checklist reads actual records, preliminary/final distinction.
- Cost/LLM avoidance: screening-first; evaluation only for Retain without valid current final; cache keys include entity/candidate/policy/prompt/reference/input hashes; resume suppresses unchanged calls; research only triggered; budget guard; dry-run zero calls; unknown cost not zero; uncertain calls not blindly retried; assert no duplicate/repeated calls where avoidable.

14.3 Acceptance criteria
- All new offline tests pass; all 433 existing tests pass; no network/external calls in default suite.
- Four-population reconciliation: raw listings account for confirmed/ambiguous/unidentified states; confirmed denominator has 100% L1; every non-hard-excluded has L2; exactly one current final decision per confirmed opportunity/candidate/policy; counts reconcile.
- Every Retain has a completed final detailed evaluation or an explicit pending/failed record; pending/failed prevents Completed. Valid Defer with evidence/reason is completed screening and does not automatically make the run Partial.
- Preliminary/final evaluations are versioned, current/superseded correctly, cached/resumed without repeats; final uses enriched evidence or explicit no-enrichment basis; Sheets distinguishes stage/version.
- L2 exclusion (if approved) requires configured rule/conclusive evidence; uncertainty -> Defer; prohibited reasons never appear.
- Ambiguous/unidentified remain visible; unresolved material identity blocks Completed; no silent omission.
- Idempotent/resumed runs produce no duplicate records/LLM calls; uncertain LLM/Sheets/Gmail operations use explicit states/reconciliation/approval; no exactly-once promise without provider guarantee.
- Checklist blocks submission/Completed on mandatory failure; Sheets/Gmail validation separate; sync success is not workflow completion; historical/unknown values explicit; no fabricated positives; 30 rows preserved under approved backfill; user-managed fields never overwritten.
- Documentation matches behavior; no parallel architecture; existing contracts/assets preserved; no live run until offline acceptance and explicit live approval.

15. RESOLVED DECISIONS / CLOSED OPEN ITEMS

The following items were recorded as APPROVED in the design addendum and final design corrections. They are listed here only to close the blueprint's open-items section; they are not re-asked and introduce no new design behavior.

1. L2 Exclusion Authority — APPROVED (Approval 1). L2 is LLM-based contextual screening orchestrated and validated by Python. L2 may return `Exclude` only when the requirement is explicitly configured as exclusion-eligible, the available evidence conclusively establishes that the requirement is unmet, the decision follows the configured policy and documented evidence, and Python validation confirms the decision is permitted. Uncertainty, ambiguity, insufficient evidence, or unsupported inference must result in `Defer`, not `Exclude`. L2 must not invent mandatory requirements or exclusion criteria; a numerical experience mismatch alone is not sufficient. L1 remains the deterministic hard-exclusion stage, and every L1 `PASSED` opportunity must proceed to L2 and receive a completed L2 result. An L2 `Exclude` is a completed L2 result; it does not bypass L2.
2. Evaluation Matrix and Not Suitable Basis — APPROVED (Approval 2). The approved matrix maps Weak Technical Alignment + Weak Experience Eligibility to `Weak Match`, not `Not Suitable`; `Weak Match` maps to `Further Review`; `Insufficient Evidence` remains distinct and missing information alone must never produce `Not Suitable`. The primary V1 `Not Suitable` route is a conclusive mandatory eligibility barrier under §3.2. The independent fundamental-mismatch/substantial-conflict route is deferred for V1 and is not silently enabled. Final recommendations remain: Strong Match → `Recommended`; Potential Match → `Further Review`; Weak Match → `Further Review`; Insufficient Evidence → `Further Review`; Not Suitable → `Not Recommended`. There are no quotas or recommendation targets.
3. Identity Closure and Material Unresolved Records — APPROVED (Approval 3). Every raw listing has one disposition: linked to a confirmed opportunity, ambiguous, or unidentified. A raw listing may be closed without linking only with a documented closure reason (confirmed duplicate, confirmed irrelevant/out of scope, invalid/non-job record, or explicitly withdrawn/no longer a job). Potentially relevant ambiguous or unidentified listings remain unresolved until reliably resolved or validly closed; source unavailability alone must not close them. Material unresolved records remain visible and prevent a run from being marked `Completed`; irrelevant, invalid, confirmed duplicate, and out-of-scope records may be closed with documented reasons and do not block completion. Raw counts, confirmed opportunities, open identity reviews, and material unresolved records must not be conflated.
4. Schema v2 and Historical Backfill — APPROVED (Approval 4). Tracker has 32 columns total: original columns 1–22 retained verbatim in their existing positions, with appended columns 23–32 as Record Source, Screening Outcome, Screening Note, Technical Alignment, Experience Eligibility, Overall Suitability, Experience Flexibility, Recommendation, Employer Attribution, and Evaluation Status. Run History has 24 columns total: original columns 1–20 retained verbatim, with appended columns 21–24 as Record State, Coverage Summary, Screening Counts, and Recommendation Counts. Column 28 is authoritative for assessment; column 14 is legacy compatibility and not a strict one-to-one mirror. Column 30 is final-only; column 32 governs preliminary versus final authority. Historical rows receive the approved sentinels; new records use `JobQuest`/`Current v2` and `Not Established`/`Not Evaluated` before final data. Migration safety is additive columns only, with backup, protected-field/base-hash verification, idempotent audit manifests, no destructive rollback, and separate authorization for local PostgreSQL migrations and live Google Sheets changes.
5. LLM/Reference Operational Policy — APPROVED. The reference-pack mechanism uses deterministic CLI/tool invocation with mandatory-reference validation, hashing, stage-specific selection, and fail-closed behavior. Preliminary/final evaluation, versioning/supersession, cache/cost/idempotency, and uncertain-call handling follow the approved design. This item is resolved; no separate approval remains.
6. Gmail Pilot — APPROVED (Approval 5). Pilot period: the first 3 live JobQuest runs. Recipient: the single approved recipient only, configured via `JOBQUEST_GMAIL_APPROVED_RECIPIENT` and validated when sending is enabled. Authorization: one bounded authorization covering a maximum of 3 reports. Frequency: maximum one report per live run. Before each send, validate recipient and report contents. Do not send reports for `Failed` runs or reports containing unexpected or sensitive information without review. After the third pilot report is sent or the third live pilot attempt is consumed, automatically disable Gmail sending while retaining implementation/configuration for future reactivation under a new bounded authorization. Google Sheets remains the primary opportunity tracker. If fewer than 3 reports are sent within the pilot period, Gmail remains bounded by the 3-report cap and any further send requires explicit review; the pilot does not expand.

No approval items remain. This section is design history and an alignment record; implementation, configuration, database objects/migrations, Sheets changes, Gmail activation, and live operations remain separately governed by the implementation authorization and its six operational boundaries.

What was not changed by this alignment: no material design change was made. The open-items list above is closed from design-only to approved/resolved. This blueprint remains a design document; it does not itself authorize implementation, database objects, migrations, Google Sheets changes, Gmail configuration/sending, provider/LLM/URL/research calls, or live JobQuest runs. The uncommitted `_load_project_env` change in `scripts/jobquest_cli.py` remains exactly as found.
