# JobQuest V1 Implementation Plan — Consolidated Authoritative Plan

**Status:** This is the frozen design baseline, approved on 2026-12-10. It is design-only; implementation was not authorized at freeze and proceeded under C1–C11. This is a historical/proposed design snapshot, not a current status, operational-configuration, or live-verification record. It is not an implementation authorization, migration authorization, external-service authorization, or Gmail send authorization. Current implementation status is maintained in the 2026-12-26 final closure reference (`reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md`); the historical status matrix is a superseded snapshot retained locally, not part of this publication.

**Product scope:** JobQuest is a narrow, on-demand, single-candidate personal job-search assistant. It is not a 24/7 service, general-purpose production framework, multi-tenant platform, or application/contact management system.

**Approval basis:** Approvals 1–5 are recorded as APPROVED in this plan's approval record at §15.3. Approval 5 — Gmail Pilot — was recorded on 2026-12-10 and approves the pilot design and policy only. All five design approvals are recorded; no approval items remain.

**Authority and precedence:** The text of the five approvals controls. This plan restates them without weakening them. Where this plan and an approval differ, the approval controls and this plan is wrong. Where an approval is silent, the approval record at §15.3 and established V1 defaults control; the design-history record is superseded where it conflicts with the approvals. Descriptive SKILL.md and reference documents must be aligned to the approvals; they do not override them. Any unresolved conflict is escalated for review rather than silently resolved.

**Scope:** Local, single-candidate V1. Existing Python CLI/plugin orchestration, existing discovery planner and adapters, PostgreSQL as the system of record, and the existing Google Sheets tracker. No third worksheet, multi-tenant platform, automated applications, recruiter/employer contact, resume modification, advanced analytics, real-time continuous scraping, or access-restriction bypass.

**Current state:** This is a historical/proposed design snapshot authored before the C1–C11 implementation commits. No implementation, migration, database object, provider call, LLM call, URL check, employer research, Sheets write, Gmail configuration change, or email send was performed in order to create this plan. At authoring time the `_load_project_env` change in `scripts/jobquest_cli.py` was uncommitted; it was committed in `0a64dcb` on 2026-12-15. The C1–C11 implementation commits are local and unpushed; the C12 cleanup is a separate follow-up commit. Current implementation status is in the 2026-12-26 final closure reference (`reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md`); the historical status matrix is a superseded snapshot retained locally, not part of this publication; this plan is not a current status or authorization record.

**Revision note — design-frozen documentation (2026-12-10):** This is the design-frozen revision. It records the final correction pass, the five resolved design decisions, and the formal DESIGN FREEZE sign-off. The approved plan, the five recorded design approvals, and the resolved decisions form the frozen V1 design baseline. The 32/24 schema, scope, and authorization gates are unchanged. This is design approval only; implementation remains unauthorized.

**Revision — confirmed single-plugin, Hermes-supplied-assessment architecture (2026-12-18):** The 12-point implementation assignment continues under a corrected boundary. `plugins/hermes` is the one JobQuest Hermes plugin. It preserves `jobquest_search`, `jobquest_resume` and `jobquest_expand`, and exposes `jobquest_prepare_assessment`/`jobquest_submit_assessment` and `jobquest_prepare_resume`/`jobquest_submit_resume`. Hermes Agent performs all reasoning, LLM execution, structured generation and correction. JobQuest never calls an LLM, never calls `ctx.llm`, never registers auxiliary LLM tasks, and never owns a proxy, broker, daemon, provider adapter, model selection, fallback routing or provider retry. JobQuest prepares deterministic context/contracts, validates Hermes-submitted results, persists them, manages checkpoints/recovery, enforces the one-correction bound, and advances the workflow. Per-opportunity submissions use idempotency and run/attempt scoping. Resume Intelligence uses the same boundary. The former separate broker plugin, proxy client/adapter, direct-runner proxy lifecycle, and proxy-only tests are removed; the direct runner now accepts only explicitly injected handlers or offline test handlers. This revision is implementation scope, not authorization for live model calls, production migrations, active plugin activation, live discovery, Sheets writes or Gmail sends.

---

## 1. Architecture and component responsibilities

### 1.1 V1 architecture

JobQuest is a personal discovery and evaluation assistant. Hermes provides workflow orchestration and contextual LLM reasoning. Python provides deterministic planning, adapter execution, normalization, identity resolution, persistence, validation, recovery, reporting projection, and checklist logic. PostgreSQL is the system of record for structured data, evaluation provenance, evidence, processing state, and audit details. Google Sheets is the human-facing opportunity tracker and run summary. Gmail is an optional limited pilot and is off until separately authorized.

The existing provider adapters and adaptive planner remain the discovery boundary. They produce normalized job listings and execution observations. They do not perform suitability evaluation, employer research, final ranking, or reporting decisions. The existing Sheets sync remains the base integration point for the tracker and append-only Run History, extended additively to the approved 32/24-column schema.

### 1.2 Layers and responsibilities

| Layer / component | Responsibility | Existing or proposed |
|---|---|---|
| Hermes | Load and validate candidate/policy context; select enabled discovery dimensions; invoke Python operations; perform contextual L2 screening and preliminary/final evaluation; decide whether employer research is warranted; coordinate reporting and present session results. | Existing role; expanded workflow. |
| Python CLI / plugin bridge | Deterministic operations; planner invocation; adapter dispatch; normalization; persistence; validation; recovery; reporting projection; checklist; Gmail report preparation when authorized. | Existing CLI/plugin bridge; new pipeline components. |
| Adaptive search planner | Generate initial and expansion search tasks from configuration. It does not execute searches. | Existing, unchanged. |
| Source adapters (Jooble, Naukri, Indeed, Adzuna, and existing contracts) | Execute permitted provider tasks, return normalized records and execution/error metadata, respect quotas and access limits. | Existing; unchanged unless a demonstrated dependency requires a contract-compatible change. |
| Discovery orchestrator | Collect and deduplicate task results; build observations; preserve partial/failed/blocked work. | Existing; optional persistence callback only. |
| PostgreSQL | System of record for raw listings, confirmed opportunities, sources, identity reviews, screening results, final decisions, evaluations, evidence, research, URL verification, LLM calls, runs, checklist results, audit history, and migrations. | Implemented in code; offline-tested; operationally configured (DB/migrations applied 2026-12-14); live repository/ledger/pipeline runtime not verified. |
| Google Sheets | Human-facing Tracker and append-only Run History. Additive v2 schema. Primary opportunity tracker. | Existing base 22/20; approved additive v2 32/24. |
| Gmail | Optional curated pilot reports to the single approved recipient, with separate caps of 3 live attempts and 3 confirmed/reconciled reports, read-back reconciliation, and auto-disable after the third attempt or third report. | Implemented offline; repository default disabled/fail-closed; local runtime state separate and may show prior pilot activity (delivery unverified); live sending not authorized. |
| Reference pack / context builder | Validate and read actual SKILL.md/reference content; assemble stage-specific packets; hash versions; fail closed on missing mandatory content. | Implemented in code; offline-tested with injected transports; live native-plugin invocation not verified during this closure. |

### 1.3 Existing versus proposed

**Already exists**

- `scripts/adaptive_search_planner.py` and planner config adapter.
- Jooble, Naukri, Indeed, and Adzuna adapters, provider HTTP/quota handling, and `discovery_orchestrator.py`.
- JSON CLI contract and supported operations: `planner.initial`, `planner.expand`, and `discovery.execute`.
- `scripts/jobquest_sheets.py` with the base 22 Tracker headers, base 20 Run History headers, URL preservation, candidate-managed field protection, upsert/update semantics, Run History append behavior, dry-run, verification, and formatting/validation logic.
- Hermes plugin discovery tools (`jobquest_search`, `jobquest_resume`, `jobquest_expand`) and plugin state for execution state/observations during transition.
- Local configuration files and tests for planning, adapters, provider quota/HTTP, CLI, plugin tools, and Sheets persistence.
- An `_load_project_env` change in `scripts/jobquest_cli.py`; at authoring time it was uncommitted and had to remain exactly as found. It was committed in `0a64dcb` on 2026-12-15; preserve its content exactly.

**Must be built**

- PostgreSQL schema, migrations, connection/transaction helpers, schema-version checks, advisory run locking, and backup/restore operations.
- Normalization and identity repositories: raw listings, opportunities, aliases, opportunity sources, identity reviews, incremental persistence, reconciliation queries.
- L1 deterministic screening; L2 contextual screening preparation/validation/persistence; final decision derivation and supersession.
- Preliminary/final evaluation, dimension records, evidence records, flexibility derivation, employer attribution, and research persistence.
- Triggered employer research and URL verification with three independent statuses and attempt records.
- Reference-pack builder, mandatory-reference checks, packet hashing, and context-size fail-closed behavior.
- LLM call ledger with intent/response persistence, uncertain/interrupted states, reconciliation, cost tracking, and idempotency.
- Pipeline controller/run state machine, stage checkpoints, coverage reconciliation, budget guard, and checklist orchestration.
- PostgreSQL-to-Sheets v2 projection, count/status derivation, separate Sheets/Gmail validation, and checklist read-back.
- New offline tests for persistence, identity, screening, evaluation, verification, reference loading, LLM uncertainty, pipeline resume, reporting checklist, and cost/idempotency.

**Unchanged unless a demonstrated dependency requires it**

- Provider adapters, Apify client, provider HTTP/quota logic, planner, and planner config adapter.
- Existing CLI operations, envelope, exit codes, and error behavior; additive operations only.
- Existing plugin discovery tools and PluginState usage for execution state/observations during transition.
- Base 22/20 Sheets headers, their order, user-managed fields, URL preservation, ambiguous matching, dry-run, and Run History append semantics.
- The `_load_project_env` change exactly (committed in `0a64dcb`; it was uncommitted at authoring time).

### 1.4 Hermes/CLI boundary

Python writes database rows and Sheets rows, orchestrates stages, builds assessment packets/contracts, and validates/persists Hermes-submitted L2/evaluation results. Hermes Agent performs all reasoning, LLM execution, structured generation and correction through its own model runtime. For discovery, the plugin tools execute deterministic planning/source operations. The plugin exposes application capabilities only; it must not call an LLM, call `ctx.llm`, register auxiliary LLM tasks, or own proxy/broker/provider behavior. The pipeline controller owns run state and external-operation intents. Hermes must not directly modify the database or Sheets, and must not bypass validation, recovery, or authorization gates. A Hermes tool or CLI operation may invoke the Python pipeline with application data; the preferred implementation is deterministic tool calls with structured JSON results, not free-form writes.

### 1.4a Assessment boundary: prepare and submit

The operational path is a two-tool, per-opportunity submission contract:

1. `jobquest_prepare_assessment` accepts a run scope, raw listings, candidate/preferences/manifest, and optional research/verification evidence. JobQuest persists raw listings, resolves identities, creates opportunities, evaluates L1, and returns a deterministic work list. Each work item identifies the opportunity, stage (`L2`, `PRELIMINARY` or `FINAL`), the exact JobQuest business prompt/context, the required structured contract, the run/attempt scope, the one-correction bound, and any prerequisite state. It performs no model call.
2. Hermes Agent reasons and generates the structured result using its own model/provider/fallback/retry lifecycle. It submits one opportunity at a time through `jobquest_submit_assessment`, including any correction attempt. JobQuest validates the submission with the existing L2/evaluation validators, enforces the one-correction bound and idempotency, records the attempt in the ledger with run scope, persists L1/L2/decision and preliminary/final evaluation rows plus dimension rows, advances the checkpoint, and returns the next action or final result. JobQuest does not generate the correction and does not call the model.
3. A submission that fails validation returns a structured `correction_required` result with the validation reason and the exact correction scope. Hermes makes at most one corrected model submission for that logical call; JobQuest accepts that correction and rejects further attempts. Transport/uncertain outcomes are handled by Hermes and represented by the ledger; JobQuest must not add a provider retry loop.
4. The same tools apply to Resume Intelligence: prepare returns the Resume Intelligence prompt/contract and evidence manifest; submit accepts the validated analysis result, persists/returns it, and enforces the same attempt/correction bound. Resume Intelligence never silently uses a JobQuest-side model, proxy or broker.

### 1.4b Native integration status

The former separate Hermes broker/auxiliary-task implementation and its proxy-based runner path have been retired. Resume Intelligence and assessments now use the same prepare/submit application boundary through `plugins/hermes`. The wheel contains the plugin package and manifest; the local-Git Hermes installation/doctor path was verified in an isolated disabled home. The source still has no provider client, proxy lifecycle or internal LLM call. Migration/recovery/locking checks use the disposable PostgreSQL integration database only.

### 1.5 Key architectural invariants

- PostgreSQL is authoritative; Sheets is a projection. A successful Sheets write does not make a run Completed.
- Only `Retain` opportunities proceed to detailed evaluation.
- Research and URL verification are triggered or required, not performed indiscriminately.
- Ranking uses final persisted assessments only.
- No ranking/recommendation scores, weights, quotas, or hidden cutoffs. Operational Gmail caps (3 reports/3 live attempts, first 3 live runs) are separate and are not ranking quotas.
- No third worksheet.
- Gmail remains off until separately authorized, and remains capped at three live attempts and three confirmed/reconciled reports under Approval 5.
- The existing single-candidate local architecture is preserved; no queue, event bus, distributed transaction, or enterprise platform.

---

## 2. Database schema, migrations, persistence, and historical-data handling

### 2.1 PostgreSQL as the system of record

The design uses PostgreSQL 17.12, detected and accepting connections in the environment. At authoring time no role or database was created; later, a dedicated jobquest role/database were provisioned and migrations 0001–0003 were applied and schema-verified on 2026-12-14, while live repository/ledger/pipeline runtime remains unverified. Migration 0004 was applied and schema-verified only on a disposable integration database on 2026-12-17; production `jobquest` remains at its separately approved version unless 0004 is migrated under separate authorization. For implementation, use an isolated local database/role created only under separate authorization. Do not use SQLite for production or end-to-end pipeline testing; JSON is the explicit offline mode, while SQLite is limited to isolated pure-function unit tests and must not substitute for PostgreSQL-specific constraints, partial indexes, JSONB behavior, or integration tests.

Connection and transaction rules:

- DSN or discrete settings from environment/secret configuration; never source control.
- Short transactions; no transaction held open during LLM calls, research, HTTP checks, Sheets/Gmail calls, or provider calls.
- Persist intent/checkpoint and commit before external work; persist results in a short transaction after.
- Idempotency keys and unique constraints; retry only transient/safe operations.
- Advisory lock or run-lease row for one active pipeline per candidate/policy version.
- Least-privilege role, no superuser, parameterized queries, schema-version startup check, fail closed on incompatibility.
- Read committed by default; serializable only where needed with retry.

### 2.2 Core tables

| Table | Purpose | Key rules |
|---|---|---|
| `raw_listings` | Every ingested raw listing, including retries/new content. | `raw_listing_id` PK; unique `ingest_key`; preserve source ID/URL/timestamps/provider metadata; `identity_status` one of linked/ambiguous/unidentified; `linked_opportunity_id` nullable; never delete history. |
| `opportunities` | Confirmed distinct opportunities. | `opportunity_id` PK; conservative identity method/status/evidence; canonical key or aliases; ambiguity flag; first/last seen; legacy dedup metadata for reconciliation. |
| `opportunity_aliases` | Canonical URL, source ID, combined-evidence aliases. | Alias type and current flag; nullable raw listing link. |
| `opportunity_sources` | Provenance for every raw listing/opportunity relationship. | Opportunity/raw listing/source ID/source job ID/URL; primary flag; timestamps; link status/evidence. Every raw listing has a provenance row or explicit unresolved record. |
| `identity_reviews` | Ambiguous/unidentified review records. | `review_id` PK; raw listing; nullable candidate opportunity; reason; status open/resolved/rejected; timestamps; resolution evidence. |
| `screening_l1_results` | Deterministic L1 results. | One current result per opportunity/candidate/policy; `PASSED`, `HARD_EXCLUDED`, or `NOT_EVALUATED`; rule code/version; evidence; confidence; superseded link. |
| `screening_l2_results` | Contextual L2 results. | Only when L1 is `PASSED`; one current result; stage outcome `RETAIN`, `EXCLUDE`, `DEFER`, or `NOT_EVALUATED`; exclusion rule/evidence/reason codes; dimension assessments; LLM/model/prompt/input/output hashes; superseded link. |
| `screening_decisions` | Exactly one current final screening decision per opportunity/candidate/policy. | Final outcome `RETAIN`, `EXCLUDE`, `DEFER`, or `NOT_EVALUATED`; references to current L1/L2; derivation rule/evidence; reason codes; confidence; superseded link. Value checks and partial unique indexes enforce domain values and one-current-per-scope; cross-table L1/L2/final consistency is enforced in transactional pipeline logic/repository, not DB constraints. |
| `detailed_evaluations` | Preliminary and final evaluations. | Stage `PRELIMINARY`/`FINAL`; version; current/final/finalization status; supersedes link; dimensions; recommendation/confidence/evidence/gaps; professional/project summaries; LLM/reference/research/verification versions; status. One current preliminary and one current final per scope. |
| `evaluation_dimensions` | Independent dimension records. | `evaluation_id` + dimension name; category, rationale, evidence, confidence. Preserves Strong technical alignment not implying Strong overall suitability. |
| `employers` / `opportunity_employers` | Actual hiring employer and attribution. | Entity type direct employer, recruitment agency, job-board publisher, end client, or unknown; evidence; primary role. |
| `employer_research` | Research findings, triggers, sources, limitations. | Trigger/status; findings/sources JSON; five-value employer flexibility evidence; three-value experience flexibility; contrary flag; timestamps. |
| `url_verifications` / `url_verification_attempts` | Three independent URL statuses and attempt evidence. | Accessibility, listing activity, application destination; HTTP status/method/timestamps; blocked reason; evidence. Blocked/CAPTCHA is inconclusive, not invalid. |
| `llm_calls` | Intent/response ledger. | `call_id` PK; stage, scope, purpose, model, prompt/input/output hashes, status, tokens, cost/known flag, timestamps, error, unique idempotency key. Unknown cost is NULL/`cost_known=false`, never zero. |
| `assessment_cache` | Valid current-assessment reuse. | Cache key includes entity/candidate/policy/prompt/reference/input hashes; result reference; expiry. Do not reuse stale results. |
| `idempotency_keys` | Operation idempotency. | Key, scope, entity, run, result reference, timestamp. |
| `runs` / `run_stages` / `checklist_results` | Run state, stage checkpoints, and checklist audit. | Run ID; status `Completed`/`Partial`/`Failed`; stage/status/attempt/timestamps/error/checkpoint; check ID/status/message/details. |
| `audit_log` | Auditable history. | Never overwrite history; before/after JSON, reason, actor, timestamp. |
| `schema_migrations` | Migration version control. | Version, name, checksum, applied_at, applied_by. |

Optional batch/queue tables are not required for a synchronous single-user pipeline. Per-batch committed transactions may suffice.

### 2.3 Integrity and coverage rules

- Partial unique indexes enforce one current L1, one current L2, and one current final decision per opportunity/candidate/policy. Historical/superseded rows remain.
- Pipeline/repository rejects L2 insertion/update when L1 is not `PASSED`; there is no DB trigger.
- Final decision derivation:
  - L1 `HARD_EXCLUDED` → final `EXCLUDE`, no L2.
  - L1 `NOT_EVALUATED` → final `NOT_EVALUATED`, no L2, with a processing reason.
  - L1 `PASSED` → require current L2. If L2 is missing/pending, create/replace the current final as `NOT_EVALUATED` with reason `L2_PENDING`/`INTERRUPTED`; when L2 completes, supersede it with the L2 stage outcome.
- L2 `EXCLUDE` → final `EXCLUDE`; `RETAIN` → final `RETAIN`; `DEFER` → final `DEFER`; `NOT_EVALUATED` → final `NOT_EVALUATED`.
- A failed/incomplete L2 must never be written as a completed `DEFER` or `RETAIN`.
- Cross-table coverage cannot be fully expressed by constraints alone. Enforce through transactional pipeline logic plus the mandatory coverage/checklist queries: 100% L1 result coverage for confirmed opportunities, including `NOT_EVALUATED` as a processing result; L2 required = confirmed opportunities with L1 = `PASSED`; L1 `NOT_EVALUATED` is a separate coverage failure that prevents Completed and must not enter the L2 denominator or proceed to L2; L1 `HARD_EXCLUDED` requires no L2; L2 completed for all required opportunities; one current final per scope; every `RETAIN` has a completed final evaluation or an explicit pending/failed record; material unresolved identity blocks Completed.
- Never delete audit, raw, or historical rows. Supersede and retain.

### 2.4 Migrations and historical data

Migrations:

- Versioned SQL, one migration per version, `schema_migrations` with checksum where practical.
- Full backup before structural changes; restore drill in an isolated database before relying on it.
- Additive-only changes where possible; no destructive rollback without explicit approval. Prefer forward-fix.
- Local PostgreSQL migration and live Google Sheets changes are separate operations with separate backups, verification, and rollback gates.
- Migration success verification: schema version, table/index/constraint presence, row counts, orphan raw listings, one-current-decision coverage, reconciliation query, backup restore, and application smoke tests with synthetic/fixture data.
- Backup/restore: `pg_dump` custom/plain SQL; physical/cluster backup only if needed; off-host copy if sensitive; restrict access; encrypt at rest where practical; test restore; simple retention policy.

Historical populations are different measures and must not be conflated:

| Population | What it is | Evidence status and treatment |
|---|---|---|
| 1,360 raw listings | Raw Jooble/provider records referenced by the design. | The figures are design references, not verified available data. The inspected repository contains no backup/export/plugin-state fixture or raw-record export. If a verified export/backup and source manifest are supplied under separate authorization, ingest as `raw_listings` preserving source IDs/URLs/timestamps/task references/provider metadata. Genuine re-retrievals/new content may be new rows; retries use `ingest_key`. If the source is not established, historical ingestion remains deferred and a historical-data dependency, not a pipeline blocker; do not ingest or imply ingestion can proceed. |
| 1,138 legacy unique listings | Old deduplication output. | Not a verified opportunity count. Use as legacy metadata for reconciliation only if the source/export is verified; otherwise it remains an unverified design reference. Report merges/splits, ambiguous, unidentified, unresolved, and unclassified records when reconciliation is executable. |
| 119 plugin tasks | Discovery execution tasks. | Referenced by the design; not verified available in the inspected repository. Execution/observation history, not raw listings or confirmed opportunities. Preserve or migrate only with an explicit approved process and backup. |
| 68 observations | Discovery observations. | Referenced by the design; not verified available in the inspected repository. Adaptive planning evidence, not raw listings. |
| 30 Tracker rows | Existing Sheets evaluation/reporting records. | Documented as 30 rows; not inspected or reconciled by this plan; the implementation status records a read-only 2026-12-10/11 audit, and historical evaluation integrity is not independently verified. Remain Sheets-only. Do not ingest as raw listings or confirmed opportunities. If a new opportunity matches one, use exact Job ID, canonical URL, or source posting ID only; fuzzy title/company/location is a review flag, not an automatic merge. Manual explicit link; no auto-merge or delete. |

**Evidence status for historical raw records:** The 1,360/1,138/119/68 figures appear in the design documents, but tracked files, the working tree, and inspected git history contain no backup/export/plugin-state fixture or raw-record export. The source relationships (which raw record maps to which source ID, URL, task, batch, or opportunity) are therefore unverified. The 30 Tracker rows are also not inspected. No historical ingestion or reconciliation can be claimed until a verified export/backup, source manifest, and separate authorization are available. Do not treat the counts as available data or imply that ingestion can proceed.

The 30 Tracker rows are not inspected or reconciled by this plan. Their base values are historical facts; appended columns use the exact sentinels in §8. No historical evaluation, suitability, flexibility, recommendation, attribution, identity, or URL-verification result is inferred. No historical Run History row count is asserted; sentinels apply only to rows present in the approved backup.

### 2.5 Historical reconciliation output

When a verified export/backup and source manifest are available, the identity run must produce a report containing: raw count, old legacy unique count, new confirmed opportunities, merges/splits, ambiguous count, unidentified count, open reviews, material unresolved count, closure reasons, unclassified/uncountable records, and any records that cannot be reconciled. The 1,138 figure remains a legacy dedup output, not truth. The 30 Tracker rows remain a separate reporting population. The reconciliation must show that raw listings account for linked/ambiguous/unidentified states and that no orphan raw listing lacks an explicit disposition. If the source is not established, this reconciliation is not executable and no result may be claimed.

---

## 3. Complete discovery-to-reporting workflow

1. **Discovery and incremental persistence.** Existing planner/adapters execute. Completed tasks/pages/batches commit raw listings and run state incrementally in short transactions. Preserve partial/failed/blocked work. Use ingest keys/idempotency to avoid duplicate raw rows. On crash, committed raw listings remain; resume only missing/unprocessed work.
2. **Normalization and identity.** Normalize raw listings; derive canonical URLs/source IDs; resolve high-confidence identity; create/update opportunities, aliases, and source relationships; retain ambiguous/unidentified records; run reconciliation/coverage after batches and at run end. Never merge speculatively.
3. **L1 screening.** Deterministic hard rules only, with unambiguous structured evidence. Every confirmed opportunity gets one current L1 result. `HARD_EXCLUDED` → final `Exclude`, no L2. `PASSED` → L2. `NOT_EVALUATED` → final `Not Evaluated` with processing reason, not an exclusion.
4. **L2 screening.** Contextual LLM screening for confirmed opportunities with L1 = `PASSED`. L2 may `Exclude` only under the approved configured-requirement/conclusive-evidence model; otherwise `Retain`, `Defer`, or `Not Evaluated`. L1 `HARD_EXCLUDED` requires no L2; L1 `NOT_EVALUATED` is a separate coverage failure and does not proceed to L2. Uncertainty → `Defer`. Python validates the structured output, rule IDs, evidence, and permitted decision, persists one current L2, and derives/supersedes the final decision. A missing/pending/failed/invalid L2 → final `Not Evaluated`, never a completed `Defer` or `Retain`.
5. **Preliminary evaluation.** Only `Retain` proceeds. Python prepares the evaluation packet; Hermes produces a preliminary evaluation using exact dimensions/categories, evidence, flexibility/attribution, gaps, and triggers. Preliminary is not final and may include a clearly labeled provisional recommendation if the implementation policy allows it. Python validates and persists it.
6. **Triggered employer research and URL verification.** Research and verification run only when triggered/required. Record findings, sources, attribution, three independent URL statuses, attempts, blocked/inconclusive results, and limitations. Not every opportunity is researched or verified.
7. **Final evaluation and recommendation.** Derive/update final from enriched evidence or an explicit no-enrichment basis. Final supersedes preliminary when finalized. If mandatory or triggered work is pending/failed, final may remain pending/blocked and the preliminary remains clearly labeled; the run is `Partial` or `Failed` if unrecoverable. Optional verification left unchecked with a recorded omission does not by itself block finalization.
8. **Ranking.** Deterministic ordering from final persisted assessments only. Persist `rank` and `rank_basis`. Not Suitable is separated as Not Recommended and is not ranked as an active opportunity.
9. **Reporting and checklist.** Project final persisted data to Sheets v2 (base 22/20 preserved, append only). Derive Run Status from pipeline/coverage/reconciliation, not sync success. Validate counts against PostgreSQL. Run the mandatory checklist against actual persisted records and post-write Sheets. Validate Sheets and Gmail separately. Only after checklist and complete pipeline state may the run be `Completed`.
10. **Status and Run History.** Append one Run History record per complete sync/run, including successful/partial/failed records where the sheet is reachable. Record Gmail status separately (`Out of scope` unless authorized). Do not update/delete prior Run History records.

### 3.1 State semantics

| Artifact | Current record | Authoritative? | Notes |
|---|---|---|---|
| L1 result | One current L1 per opportunity/candidate/policy; historical retained | L1 stage result | `HARD_EXCLUDED` → final Exclude; `PASSED` → L2; `NOT_EVALUATED` → final Not Evaluated. |
| L2 result | One current L2 when L1=PASSED; historical retained | L2 stage result | Exclude only under approved model; uncertainty → Defer; incomplete → Not Evaluated. |
| Final screening decision | Exactly one current final per scope; historical/superseded retained | Authoritative screening outcome | Derived from current L1/L2; Not Evaluated for pending/unfinished processing, not exclusion. |
| Preliminary evaluation | Latest preliminary; historical retained | Not final | Shown as preliminary; may identify gaps/triggers and a provisional recommendation labeled provisional. |
| Final evaluation | Latest final; historical retained | Authoritative only when finalized | Pending/blocked final does not become authoritative; run Partial/Failed. |
| Ranking | Final persisted assessments | Display order only | No scores/quotas; final-only. |

A valid `Defer` with evidence/reason/confidence is completed screening and does not automatically make the run Partial. `Not Evaluated` or pending/unfinished processing is not a completed screening decision. Deferred/Not Evaluated remain visible.

### 3.2 Run status summary

- **Completed:** all mandatory processing, coverage, reconciliation, and quality checks pass; confirmed population reconciled; no material unresolved identity work; 100% L1 result coverage; L2 for every confirmed opportunity with L1 = `PASSED`; L1 `NOT_EVALUATED` is a separate coverage failure that prevents Completed and does not enter the L2 denominator or proceed to L2; L1 `HARD_EXCLUDED` requires no L2; one current final decision per scope; every Retain has a completed final evaluation; mandatory or triggered research/URL verification complete as required; optional unchecked URL verification with a recorded omission does not by itself block Completed; ranking complete; checklist passes; Sheets validation passes; Gmail completed/authorized or explicitly disabled/out of scope with a separate valid status.
- **Partial:** material work remains pending, deferred for processing, failed, unresolved, or otherwise incomplete; includes Retain pending/failed final evaluation, mandatory/triggered research/URL verification pending/failed, mandatory/triggered URL verification not attempted or not checked without documented reason, L1 `NOT_EVALUATED` coverage failure, L2 Not Evaluated due to interruption, material unresolved identity, checklist failure that does not invalidate all results, or partial Sheets write. Optional URL verification left unchecked with a recorded omission does not by itself make the run Partial.
- **Failed:** fundamental integrity, data loss, unrecoverable errors, missing required schema/references preventing a trustworthy result, or security/credential failure affecting integrity. Transient errors are normally Partial, not Failed.

A recorded processing failure/pending evaluation for a Retain is not successful completion. A valid Defer is not automatically Partial. Not Evaluated/pending prevents Completed.

---

## 4. L1/L2 screening, contextual evaluation, evidence, and decision mappings

### 4.1 L1 deterministic screening

L1 is Python, not an LLM. It applies explicitly configured hard exclusions only when evidence is structured and unambiguous: an exact configured employment-type/industry/requirement rule, or a structured field that clearly matches an explicit hard requirement. If determining that a role matches an excluded profile requires interpreting responsibilities, that is L2.

L1 outcomes: `PASSED`, `HARD_EXCLUDED`, `NOT_EVALUATED`. Every confirmed opportunity gets one current L1 result.

Prohibited automatic exclusion reasons: advertised experience exceeds candidate experience; title contains Senior/Lead/Architect; missing technology/skill; missing salary; incomplete/ambiguous description; a title or keyword match alone; a preferred/ambiguous requirement; a numerical years mismatch alone. A title/keyword match is a discovery/attention signal, not a hard exclusion. L1 must not interpret ambiguous narrative.

If L1 is not evaluated, final is `Not Evaluated` with a processing reason; this prevents Completed and may be retried/resumed if transient, or may be Failed if unrecoverable/data-loss related.

### 4.2 L2 contextual screening

L2 is LLM-based contextual screening orchestrated and validated by Python. It interprets job requirements in the context of the candidate profile, responsibilities, technical expectations, experience requirements, accepted alternatives, and available employer-flexibility evidence. It may return `Pass`, `Exclude`, or `Defer` with supporting evidence, applicable configured rule IDs, reasoning, and confidence.

L2 may `Exclude` only when all of the following are true:

1. The requirement is explicitly configured as an exclusion-eligible contextual requirement.
2. The available evidence conclusively establishes that the requirement is unmet.
3. The decision is supported by the configured policy and documented evidence.
4. Python validation confirms the decision is permitted, including rule ID/config binding, evidence references, reason codes, and prohibited-reason guardrails.

Uncertainty, ambiguity, insufficient evidence, or an unsupported inference must result in `Defer`, not `Exclude`. L2 must not invent mandatory requirements or exclusion criteria. A numerical experience mismatch alone is not sufficient grounds for exclusion.

L2 applies only when L1 is `PASSED`. Every L1 PASSED opportunity must receive a completed L2 result — `Pass`, `Exclude`, or `Defer`. An L2 Exclude is a completed L2 result; it does not bypass L2. If L2 is missing/pending, that is not a completed result; final is `Not Evaluated` pending processing, and the run cannot be Completed.

Incomplete/failed/invalid L2 states remain in PostgreSQL with execution state, error provenance, attempt history, and retry/reconciliation state. Sheets gains no extra columns for these states.

### 4.3 Screening decision mapping

| L1 result | L2 result | Final decision | Sheets Screening Outcome | Proceeds to detailed evaluation? | Recommendation handling |
|---|---|---|---|---|---|
| `HARD_EXCLUDED` | Not run | `EXCLUDE` | `Exclude` | No | `Not Established` unless the exclusion is explicitly documented as a final Not Suitable determination; then `Not Recommended`. A screening exclusion alone is not a recommendation. |
| `NOT_EVALUATED` | Not run | `NOT_EVALUATED` | `Not Evaluated` | No | `Not Established` until resolved. Mandatory Not Evaluated work prevents Completed. |
| `PASSED` | `Pass` | `RETAIN` | `Retain` | Yes | `Not Established` until final evaluation. After final evaluation, apply the approved mapping. |
| `PASSED` | `Exclude` | `EXCLUDE` | `Exclude` | No | `Not Established` unless explicitly documented as a final Not Suitable determination; then `Not Recommended`. |
| `PASSED` | `Defer` | `DEFER` | `Defer` | No, pending information | `Not Established`; may be revisited when information becomes available. |
| `PASSED` | Missing/pending/failed/interrupted/invalid | `NOT_EVALUATED` | `Not Evaluated` | No | `Not Established`. Do not retry blindly; reconcile or require explicit approval per policy. |

`Retain` is a screening outcome only. It means L1 PASSED plus L2 Pass and proceeds to detailed evaluation. It is not Recommended and is not a final suitability outcome. A screening `Exclude` or `Defer` does not by itself establish a final recommendation.

### 4.4 Evaluation matrix, mandatory barrier, and evidence types

The matrix rows are Technical Alignment; columns are Experience Eligibility; cells are Overall Suitability, subject to the mandatory eligibility-barrier override.

| Technical Alignment \ Experience Eligibility | Strong | Moderate | Weak | Insufficient Evidence |
|---|---|---|---|---|
| **Strong** | Strong Match | Potential Match | Weak Match* | Insufficient Evidence |
| **Moderate** | Potential Match | Potential Match | Weak Match* | Insufficient Evidence |
| **Weak** | Weak Match* | Weak Match | **Weak Match** | Insufficient Evidence |
| **Insufficient Evidence** | Insufficient Evidence | Insufficient Evidence | Insufficient Evidence | Insufficient Evidence |

`*` Subject to the mandatory eligibility-barrier override. A cell is not a final answer if a genuinely mandatory requirement is categorically unmet.

The matrix is deterministic and uses no numerical scores. The LLM's evidence, requirement priority, alternative-acceptance evidence, and professional-versus-project analysis determine whether the mapped category is appropriate.

**Mandatory eligibility-barrier override.** A cell may become `Not Suitable` only when all of the following are true:

1. The requirement is genuinely mandatory and explicitly stated, not inferred, preferred, ambiguous, or merely typical.
2. The candidate's documented record categorically fails that requirement after assessing actual responsibilities, scope, technical expectations, and accepted alternatives.
3. The failure is not plausibly satisfiable through an alternative the employer explicitly accepts. If alternatives could plausibly satisfy the requirement, uncertainty is outcome-determinative: use `Insufficient Evidence`, `Defer`, or `Further Review`, not `Not Suitable`.
4. The evidence supports the barrier, and confidence is recorded separately. A categorical barrier can support `Not Suitable` even with limited evidence, but low confidence must be explicit.

Examples: a mandatory licence/certification/eligibility condition categorically absent; a mandatory professional-software-employment requirement categorically not met and the employer has not accepted project/internship/equivalent experience. A numerical years mismatch alone is not a barrier. A preferred/ambiguous requirement is not. If the requirement is not genuinely mandatory or ambiguity remains, no override is applied.

**Evidence type.** Technical capability may come from professional work, projects, internships, open-source, training, or transferable experience. Professional software engineering experience means actual employment responsibilities; projects/internships/OSS/transferable experience do not automatically equal professional software employment. They may satisfy a requirement specifically about that experience, but they do not automatically replace a mandatory professional-employment requirement. Employer-confirmed acceptance must address the exact requirement. Acceptance of equivalent qualifications is not automatically acceptance of project experience in place of professional employment. Experience Eligibility is the eligibility judgment for the requirement, not a proxy for years of experience. Record evidence type alongside the category.

**Not Suitable basis.** The primary V1 route is the conclusive mandatory eligibility-barrier override. The independent fundamental-mismatch/substantial-conflict route is deferred for V1 unless `job-evaluation.md` is confirmed to define sufficiently explicit criteria; Approval 2 records that it does not, so the route is not enabled. The LLM must not invent rejection criteria or use subjective impressions as grounds for Not Suitable.

### 4.5 Recommendation mapping

| Overall Suitability | Final recommendation |
|---|---|
| Strong Match | Recommended |
| Potential Match | Further Review |
| Weak Match | Further Review |
| Insufficient Evidence | Further Review |
| Not Suitable | Not Recommended |

A confirmed mandatory eligibility barrier maps to Not Recommended. There are no quotas or recommendation targets. Insufficient Evidence is presented as Further Review — needs more information, not as a confident recommendation.

### 4.6 Simple, explainable ranking

Use only final persisted assessments. Ranking is a display order, not a score.

1. **Overall Suitability tier:** Strong Match first; then Potential Match; then Weak Match; then Insufficient Evidence. Not Suitable is separated as Not Recommended and is not ranked as an active opportunity.
2. **Experience flexibility for the key requirement:** Confirmed Flexible > Potentially Flexible > Not Established. Not Established means unknown, not negative; it is a tie-breaker, not a penalty and does not override a materially better suitability tier.
3. **Dimension-specific evidence sufficiency/confidence:** for each evaluation dimension, assess whether evidence is sufficient for that dimension. A short but complete description of relevant requirements is complete evidence; a long description with unrelated detail is not automatically stronger. Missing unrelated information is not a gap. Use this only as a tie-breaker within the same suitability tier, not as a global quality score.
4. **Employer research:** research is an input to the final evaluation, not a separate ranking input. Any effect must already be reflected in the persisted final assessment. If the final assessment does not encode a research-related difference, it must not be used to rank differently. Contrary evidence is reflected in suitability/eligibility, not used as a hidden score.
5. **Stable deterministic tie-breaker:** opportunity ID (or canonical URL) ascending. Exact ties are broken deterministically.

Store `rank` and `rank_basis` (for example: “Overall Suitability; key-requirement flexibility; dimension-specific evidence sufficiency/confidence; opportunity_id”). Ranking must be reproducible from persisted final data. No weights, cutoffs, or hidden formula.

Presentation:

- **Recommended:** Strong Match.
- **Further Review — assessed:** Potential Match and Weak Match.
- **Further Review — needs more information:** Insufficient Evidence.
- **Not Recommended:** Not Suitable; keep for history/review if useful, but do not present as an active recommendation.

### 4.7 Preliminary/final semantics

- Latest preliminary: most recent PRELIMINARY evaluation for the opportunity/candidate/policy. It is history/audit and may be shown as preliminary, but it is not the final recommendation.
- Latest final: most recent FINAL evaluation. It is authoritative only when its finalization status is `FINALIZED`.
- Currently authoritative for reporting: latest FINAL with `FINALIZED`; if none, latest PRELIMINARY clearly labeled `PRELIMINARY`; if none, no evaluation/Not Evaluated. A pending or blocked final does not become authoritative; the preliminary remains labeled preliminary and the run is Partial/Failed as appropriate.
- Versioning/supersession is simple: each new evaluation gets an incrementing version and a `supersedes` link; old rows remain. A new preliminary does not replace a finalized final. A new final supersedes the prior final when finalized. If new evidence invalidates a final, supersede it and create a new evaluation through the normal preliminary/final path as appropriate. Use `stage`, `is_current`, `finalization_status`, `supersedes_id`, and `evaluated_at`; avoid extra state.
- Finalization statuses include `NOT_REQUIRED`, `PENDING_RESEARCH`, `PENDING_VERIFICATION`, `BLOCKED`, `FINALIZED`, and `NO_ENRICHMENT_NEEDED`. A confirmed preliminary barrier may be finalized with an explicit no-enrichment/confirmed-barrier basis rather than skipping the two-stage record, if the implementation policy allows it. This must be deterministic and recorded.

### 4.8 Evidence, incomplete information, and flexibility

Handle four evidence cases explicitly: complete job description, partial description, snippet-only listing, and missing description. A complete description supports a full assessment. Partial/snippet-only supports only a limited assessment: use `Insufficient Evidence` or Further Review, lower confidence, and record limitations. Missing description may trigger retrieval from the linked company/career page or official role information when available; if retrieval fails or remains insufficient, keep the limitation and do not upgrade the assessment. The LLM must not make strong conclusions from insufficient evidence. Research or additional retrieval is triggered when missing information materially affects the assessment.

Preserve two independent evidence systems:

- Employer flexibility evidence: `Explicit`, `Supporting`, `No evidence found`, `Contrary`, or `Unclear`.
- Experience alternatives evidence: `Flexible`, `Equivalent accepted`, `Context-dependent`, or `Unclear`.

Derived experience flexibility: `Confirmed Flexible`, `Potentially Flexible`, or `Not Established`.

Mapping from experience alternatives evidence to derived experience flexibility:

- `Flexible` → `Confirmed Flexible`
- `Equivalent accepted` → `Confirmed Flexible`
- `Context-dependent` → `Potentially Flexible`
- `Unclear` → `Not Established`

Employer flexibility evidence is not used to derive experience flexibility. A `Contrary` employer-flexibility finding may affect suitability or eligibility but is not the same as the experience-alternatives result. Store per-requirement evidence with `requirement_key` and `aspect`; preserve original classifications and never overwrite them. If evidence conflicts across aspects, preserve per-aspect results and a conflict note; do not let one aspect's supporting evidence overwrite another's contrary evidence. Employer-confirmed acceptance of equivalent qualifications does not automatically satisfy a mandatory professional-software-employment requirement. Context-dependent or unclear acceptance remains Uncertain/Not Established for the relevant requirement.

Record employer attribution: direct employer, recruitment agency, job-board publisher, end client, or unknown. Company Research and Research Sources are explanatory summaries, not authoritative eligibility determinations. Blank/not researched is not a negative finding.

### 4.9 Decision-mapping summary

- L1 hard exclusion → final Exclude, no L2.
- L1 not evaluated → final Not Evaluated, no L2.
- L1 passed + L2 pass → final Retain, detailed evaluation.
- L1 passed + L2 exclude → final Exclude.
- L1 passed + L2 defer → final Defer.
- L1 passed + L2 missing/pending/failed/interrupted/invalid → final Not Evaluated, never a completed Defer or Retain.
- Final Retain + final Strong Match → Recommended.
- Final Retain + final Potential/Weak/Insufficient Evidence → Further Review.
- Final Not Suitable (permitted mandatory barrier) → Not Recommended.

---

## 5. Identity resolution and unresolved-record handling

### 5.1 Dispositions and flow

Every raw listing has exactly one disposition: Linked to a confirmed opportunity, Ambiguous, or Unidentified. Each raw listing retains its source relationship. The simple V1 model is `raw_listings`, `opportunities`, `opportunity_sources`, and `identity_reviews`; no identity graph or elaborate resolution engine.

1. Normalize raw listings; derive canonical URL, source posting ID, and conservative combined-evidence keys.
2. Link when reliable evidence supports a single confirmed opportunity: canonical URL, source posting ID, or a conservative combined-evidence match. Preserve every source relationship.
3. If evidence supports more than one plausible opportunity or is insufficient to choose safely, create an open `identity_reviews` record with reason, candidate opportunity references, evidence, and resolution status. Do not merge speculatively.
4. If there is not enough evidence to associate the raw listing with a confirmed opportunity, keep it as a raw listing with `identity_status=unidentified`; do not create a speculative opportunity.
5. Run reconciliation/coverage after batches and at run end. Report raw count, confirmed opportunities, merges/splits, ambiguous, unidentified, open reviews, material unresolved records, closure reasons, and unclassified records.

### 5.2 Closure and material rules

A raw listing may be closed without linking it to an opportunity only with a valid, documented closure reason: confirmed duplicate of an existing opportunity; confirmed irrelevant or out of scope; invalid/non-job record; or explicitly withdrawn/no longer a job. A resolved identity is linked to a confirmed opportunity using reliable evidence. A potentially relevant ambiguous or unidentified listing must remain unresolved until reliably resolved or validly closed. Source unavailability alone must never close a potentially relevant identity ambiguity; it remains an open/deferred review.

Material unresolved identity work: any open ambiguous or unidentified raw listing that could represent a relevant opportunity for the candidate and lacks a valid closure. Material unresolved records must remain visible and prevent a run from being marked Completed. Irrelevant, invalid, confirmed duplicate, and out-of-scope records may be closed with documented reasons and do not block Completed. Source unavailability alone is a deferral/limitation, not a closure, unless the record is already known irrelevant, invalid, duplicate, or out of scope.

### 5.3 Counts and historical treatment

Report raw listings, distinct confirmed opportunities, open identity reviews, and material unresolved records separately. These counts must not be conflated. Confirmed/ambiguous/unidentified states reconcile to raw listings; no orphan raw listing without an explicit state.

The 1,360 raw records are ingested as raw listings only when a verified export/backup and source manifest are available under separate authorization. The 1,138 legacy count is old deduplication output, not a verified opportunity count. If the source is not established, ingestion remains a historical-data dependency, not a pipeline blocker, and no reconciliation may be claimed. The pipeline must proceed independently using synthetic fixtures, and newly discovered records must work without historical ingestion. The new identity run produces a reconciliation report when executable. The 30 Tracker evaluation records are a separate reporting population and are not discovery raw listings. They remain Sheets-only. If a new opportunity matches a historical Tracker row, use exact Job ID, canonical URL, or source posting ID only; fuzzy matches are review flags, not automatic merges. If a new opportunity corresponds to a historical opportunity, reconcile manually with an explicit link; do not auto-merge or delete either record.

---

## 6. Employer research and the three independent URL statuses

### 6.1 Employer research

Research focused employer information only when it could materially affect evaluation. Triggers include experience gap/Weak, adjacent industry/transition, unclear employer/agency attribution, location/remote acceptance uncertainty, ambiguous mandatory requirement, missing description material to evaluation, or contrary/uncertain flexibility evidence. Research is not required for every opportunity.

Identify the actual hiring company: direct employer, recruitment agency, job-board publisher, end client, or unknown. Prefer official employer/career sources and record supporting URLs. Do not assume the publishing organisation is the hiring company. If the actual hiring company cannot be established, disclose uncertainty.

Employer flexibility evidence uses five values: `Explicit`, `Supporting`, `No evidence found`, `Contrary`, or `Unclear`. This describes the strength/direction of evidence about employer willingness to consider the candidate's background. It is not the same as experience alternatives evidence. Do not assume flexibility from silence; a mandatory requirement is not proof that alternatives are rejected. Record the stated experience requirement and explicitly accepted alternatives separately. Acceptance of equivalent qualifications is not automatically acceptance of project experience in place of professional employment.

Research findings are persisted with employer attribution, sources, findings, limitations, trigger/status, and flexibility evidence. Employer research is not an independent ranking adjustment; it feeds the final evaluation. Any ranking effect must already be encoded in the final assessment.

### 6.2 Three independent URL statuses

Keep URL accessibility, listing activity, and application destination separate in PostgreSQL. A single display column may remain in Sheets for compatibility, but the three underlying statuses must be available in the record/reporting. Do not collapse them into one status.

| Dimension | Value | Meaning |
|---|---|---|
| Accessibility | `not_provided` | No URL available; not Unreachable. |
| Accessibility | `not_checked` | URL exists but was not attempted; not Invalid. |
| Accessibility | `reachable` | Server/page responded, including HTTP 404/410; not proof the listing exists, is active, or accepts applications. |
| Accessibility | `inaccessible` | Network/transport-level failure or definitive inability to reach, with adequate evidence. A single transient error may be `unknown`. A 404/410 is a response and should not automatically be treated as network failure. |
| Accessibility | `blocked_or_challenged` | CAPTCHA, login, WAF, bot challenge, or similar blocker; inconclusive, not invalid, not evidence of inactivity. |
| Accessibility | `unknown` | Cannot be determined with available method/evidence. |
| Listing activity | `active` | Evidence indicates the actual job listing is currently active/current. |
| Listing activity | `inactive` | Evidence indicates the listing is closed, expired, removed, or no longer available. A supported 404/410 can establish this when the URL/context confirms it is the listing, not a generic site page. |
| Listing activity | `unknown` | Actual listing activity cannot be determined, including when the server responded but listing evidence is absent. |
| Application destination | `verified_accepting` | Destination reached and explicitly accepting applications, with evidence. Reachability alone is not enough. |
| Application destination | `not_accepting_or_closed` | Evidence indicates the destination is closed or not accepting applications. |
| Application destination | `not_provided` | No application destination provided. |
| Application destination | `not_checked` | Destination not attempted. |
| Application destination | `unreachable_or_blocked` | Destination attempted but could not be reached or verified; inconclusive, not proof of not accepting. |
| Application destination | `unknown` | Destination status cannot be determined. |

Explicit rules: a missing URL must not become Unreachable; use `not_provided`. A blocked request is not invalid; use `blocked_or_challenged`/inconclusive application status. A server/page response, including 404/410, is not proof the listing exists, is active, or accepts applications. A network timeout/connection failure may produce `inaccessible` or `unknown` depending on evidence/retry; a 404/410 can establish listing unavailability/inactivity when supported, but must not be confused with a network failure. CAPTCHA/WAF/login/bot protection remains `blocked_or_challenged` and inconclusive. A confirmed inactive listing may have `inactive` activity and `not_accepting_or_closed` destination where evidenced; accessibility may still be `reachable` if the server responded. A missing URL is a terminal recorded limitation, not an endless pending task.

Verification: URL verification is attempted for required URLs per Retain; record three independent statuses and attempts. If no attempt is made for mandatory/triggered verification, finalization is pending/Partial; for optional verification, record the omission and continue. If an attempt yields a valid inconclusive status, record it. Do not retry indefinitely. The mandatory/triggered versus optional rule is:

- **Mandatory verification:** the check must be attempted, or a valid documented exception must explain why it could not be performed. An unchecked URL without such an exception blocks finalization and makes the run Partial.
- **Triggered verification:** verification was required by an evaluation trigger. If it is triggered and remains unchecked or fails without a valid documented exception, it blocks finalization and makes the run Partial. A triggered item is not optional merely because it was not attempted.
- **Optional verification:** may remain unperformed without automatically blocking Completed, provided the omission is recorded and does not affect a mandatory or triggered requirement. An optional unchecked URL is a recorded limitation, not a failure.

A documented exception must not be represented as successful verification. Optional unchecked verification may still be reflected in final limitations/confidence where material.

The Sheets column 12 `URL Verification Status` remains one human-readable display. The three underlying statuses remain distinct in PostgreSQL and are not decomposed or added as three Sheets columns without separate approval. Existing historical URL display values are preserved and not semantically remapped.

---

## 7. Final evaluation and ranking

Final evaluation is derived/updated from enriched evidence or an explicit no-enrichment basis. Final supersedes preliminary when finalized. If mandatory or triggered research/verification is pending/failed, final may remain pending with finalization status `BLOCKED`/`PENDING_RESEARCH`/`PENDING_VERIFICATION`, and the preliminary remains clearly labeled. The run is `Partial`, or `Failed` if unrecoverable/data-loss. Optional verification left unchecked with a recorded omission does not by itself block finalization or make the run Partial. If a confirmed barrier was found in preliminary, a final record may be derived with explicit finalization basis `no_enrichment_needed`/`confirmed_barrier` rather than skipping the two-stage record.

Final recommendation follows the approved mapping: Strong Match → Recommended; Potential Match → Further Review; Weak Match → Further Review; Insufficient Evidence → Further Review; Not Suitable → Not Recommended. A confirmed mandatory eligibility barrier maps to Not Recommended.

Ranking uses final persisted assessments only:

1. Overall Suitability tier: Strong Match, Potential Match, Weak Match, Insufficient Evidence. Not Suitable is separated as Not Recommended.
2. Key-requirement experience flexibility: Confirmed Flexible > Potentially Flexible > Not Established. Not Established is unknown, not negative; it does not override a materially better suitability tier.
3. Dimension-specific evidence sufficiency/confidence for decision-relevant dimensions. A short complete description is complete; a long unrelated description is not stronger. Missing unrelated information is not a gap. Use only as a tie-breaker within the same suitability tier.
4. Employer research is not an independent ranking input. Any effect must be reflected in the final assessment; contrary evidence is reflected in suitability/eligibility, not a hidden score.
5. Stable deterministic tie-breaker: opportunity ID or canonical URL ascending.

Persist `rank` and `rank_basis`. No weights, cutoffs, or hidden formula. Ranking must be reproducible from persisted final data. Not Suitable is kept for history/review but is not presented as an active recommendation. There are no quotas or recommendation targets.

---

## 8. Exact Google Sheets Tracker and Run History schemas, field ownership, and historical sentinels

### 8.1 Tracker — 32 columns, exact order

| # | Column |
|---|---|
| 1 | Job ID |
| 2 | Job Title |
| 3 | Company |
| 4 | Location |
| 5 | Work Mode |
| 6 | Employment Type |
| 7 | Experience Required |
| 8 | Key Skills |
| 9 | Salary |
| 10 | Job Source(s) |
| 11 | Job URL |
| 12 | URL Verification Status |
| 13 | Date Discovered |
| 14 | Suitability |
| 15 | Confidence |
| 16 | Experience Assessment |
| 17 | Match Explanation |
| 18 | Key Gaps |
| 19 | Company Research |
| 20 | Research Sources |
| 21 | Application Status |
| 22 | Notes |
| 23 | Record Source |
| 24 | Screening Outcome |
| 25 | Screening Note |
| 26 | Technical Alignment |
| 27 | Experience Eligibility |
| 28 | Overall Suitability |
| 29 | Experience Flexibility |
| 30 | Recommendation |
| 31 | Employer Attribution |
| 32 | Evaluation Status |

Existing columns 1–22 are retained verbatim in their existing positions. Appended columns 23–32 are as listed. No base column is renamed, reordered, or removed. Data range must be updated from `A1:V` to `A1:AF`.

### 8.2 Run History — 24 columns, exact order

| # | Column |
|---|---|
| 1 | Run ID |
| 2 | Run Date |
| 3 | Run Status |
| 4 | Candidate Profile Version |
| 5 | Sources Configured |
| 6 | Sources Successfully Searched |
| 7 | Sources With Errors |
| 8 | Jobs Discovered |
| 9 | Jobs Evaluated |
| 10 | Good Potential |
| 11 | Not Suitable |
| 12 | Insufficient Information |
| 13 | Excluded by Role Profile |
| 14 | Jobs Recommended |
| 15 | New Opportunities |
| 16 | Previously Known Opportunities |
| 17 | Google Sheets Status |
| 18 | Gmail Status |
| 19 | Errors and Limitations |
| 20 | Run Summary |
| 21 | Record State |
| 22 | Coverage Summary |
| 23 | Screening Counts |
| 24 | Recommendation Counts |

Existing columns 1–20 are retained verbatim in their existing positions. Appended columns 21–24 are as listed. No base column is renamed, reordered, or removed. Data range must be updated from `A1:T` to `A1:X`.

### 8.3 Appended Tracker columns: purpose, source, audience

| # | Column | Why needed | Displays | Authoritative PostgreSQL source | Audience |
|---|---|---|---|---|---|
| 23 | Record Source | Distinguishes historical Tracker records from newly discovered opportunities. | `Legacy` or `JobQuest`. | Ingestion/import metadata or `Record Source` field. | User-facing provenance. |
| 24 | Screening Outcome | Shows screening passed/excluded/deferred/not evaluated, separate from final recommendation. | `Retain`, `Exclude`, `Defer`, or `Not Evaluated`. | Current final screening decision. | User-facing. |
| 25 | Screening Note | Short human-readable reason for a non-Retain outcome without technical reason codes. | Short explanation, e.g. “Hard exclusion: mandatory licence absent” or “Deferred: insufficient location evidence.” | Final screening decision/reason summary; detailed codes/evidence in PostgreSQL. | User-facing. |
| 26 | Technical Alignment | Makes the first assessment dimension visible. | `Strong`, `Moderate`, `Weak`, or `Insufficient Evidence`; preliminary only when clearly labeled. | Final or preliminary detailed evaluation dimension. | User-facing. |
| 27 | Experience Eligibility | Makes the second assessment dimension visible, separate from technical capability. | `Strong`, `Moderate`, `Weak`, or `Insufficient Evidence`; preliminary only when clearly labeled. | Final or preliminary detailed evaluation dimension. | User-facing. |
| 28 | Overall Suitability | Shows the approved matrix result, subject to the mandatory override, and is the basis for final recommendation. | `Strong Match`, `Potential Match`, `Weak Match`, `Insufficient Evidence`, or `Not Suitable`; preliminary only when clearly labeled. | Final or preliminary detailed evaluation overall suitability. | User-facing. |
| 29 | Experience Flexibility | Simple experience-flexibility summary without conflating it with employer-flexibility evidence. | `Confirmed Flexible`, `Potentially Flexible`, or `Not Established`. | Derived experience flexibility from experience-alternatives evidence only. | User-facing. |
| 30 | Recommendation | Shows final recommendation separately from screening and preliminary evaluation. | `Recommended`, `Further Review`, `Not Recommended`, or `Not Established` before a final recommendation. | Final recommendation derived from final Overall Suitability using the approved mapping. | User-facing. |
| 31 | Employer Attribution | Distinguishes the actual hiring employer from an agency/job-board publisher. | `Direct employer`, `Recruitment agency`, `Job-board publisher`, `End client`, or `Unknown`. | Employer attribution record and/or employer research findings. | User-facing. |
| 32 | Evaluation Status | Prevents a preliminary evaluation being mistaken for final; shows blocked/pending finalization. | `Preliminary`, `Final`, `Blocked`, `Pending research/verification`, `No enrichment needed`, or `Not Evaluated`. | Detailed-evaluation finalization state. | User-facing. |

### 8.4 Field ownership and duplicate resolution for overlapping Tracker fields

| Field | Ownership | PostgreSQL source | Category/text | Preliminary/final |
|---|---|---|---|---|
| 14 Suitability | Legacy compatibility field, not authoritative. Historical rows retain the original value. New rows may use it only as an optional legacy-compatible display summary, and only at final; never populated during preliminary. | Historical value stored with the legacy record; for new rows, a derived legacy-compatible summary or blank. | Structured legacy taxonomy: `Good potential`, `Not suitable`, `Insufficient information`, `Excluded by role profile`. | Historical: as-is. New: final only if populated; never preliminary. |
| 15 Confidence | Display summary of authoritative assessment confidence. | `detailed_evaluations.confidence`. | `High`, `Medium`, `Low`. | Both; final authoritative when Evaluation Status is Final. Preliminary confidence is explicitly preliminary. |
| 16 Experience Assessment | Display summary/explanatory text. | Detailed evaluation narrative, professional-versus-project summary, evidence reference. | Explanatory text. | Both; final authoritative. |
| 17 Match Explanation | Display summary/explanatory text. | Detailed evaluation explanation. | Explanatory text. | Both; final authoritative. |
| 18 Key Gaps | Display summary/explanatory text. | Detailed evaluation gaps. | Explanatory text/list; may be blank/Unknown when none recorded. | Both; final authoritative. |
| 19 Company Research | Display summary/explanatory text. | Employer research findings. | Explanatory text. | Both when research exists; latest research authoritative. Blank/not researched is not a negative finding. |
| 20 Research Sources | Display summary/list of sources. | Employer research sources. | Structured list/URLs or text. | Both when research exists; latest sources authoritative. |
| 26 Technical Alignment | Display summary of an authoritative assessment dimension. | Detailed evaluation technical alignment dimension. | `Strong`, `Moderate`, `Weak`, `Insufficient Evidence`. | Both; final authoritative. |
| 27 Experience Eligibility | Display summary of an authoritative assessment dimension. | Detailed evaluation experience eligibility dimension. | `Strong`, `Moderate`, `Weak`, `Insufficient Evidence`. | Both; final authoritative. |
| 28 Overall Suitability | Display summary of the authoritative overall suitability evaluation. | Detailed evaluation overall suitability, subject to mandatory override. | `Strong Match`, `Potential Match`, `Weak Match`, `Insufficient Evidence`, `Not Suitable`. | Both; final authoritative and basis for Recommendation. |
| 29 Experience Flexibility | Display summary of derived experience flexibility. | Derived experience flexibility from experience-alternatives evidence only. | `Confirmed Flexible`, `Potentially Flexible`, `Not Established`. | Both; final authoritative. Not employer-flexibility evidence. |
| 30 Recommendation | Authoritative recommendation display. | Final recommendation derived from final Overall Suitability using the approved mapping. | `Recommended`, `Further Review`, `Not Recommended`, or `Not Established` before a final recommendation. | Final only. `Not Established` before a final recommendation; never populated from a preliminary recommendation as if final. |
| 31 Employer Attribution | Display summary/structured attribution. | Employer attribution record and/or employer research findings. | `Direct employer`, `Recruitment agency`, `Job-board publisher`, `End client`, `Unknown`. | Both if known; latest/final authoritative. Not an eligibility determination. |
| 32 Evaluation Status | Authoritative workflow-state display. | Detailed-evaluation finalization state. | `Preliminary`, `Final`, `Blocked`, `Pending research/verification`, `No enrichment needed`, `Not Evaluated`. | Both; controls whether other evaluation fields are provisional or final. |

Duplicate-concept rules:

- 14 Suitability is not a strict one-to-one mirror of 28 Overall Suitability. The legacy taxonomy has four values; the new matrix has five. 28 is authoritative. For historical rows, 14 is preserved and 28 is `Not Evaluated`; no remap. For new rows, 14 is optional and final-only; 28 is authoritative. If both are populated and differ, 28 wins, 14 is corrected in a controlled sync, and the mismatch is logged. Reports and filters must use 28.

Implementation note: the projection must stage-guard column 14 and log 14-vs-28 mismatches. If the current builder populates 14 from a preliminary suitability without a finalization check, that is a gap to implement or verify; the current recorded behavior does not establish the final-only guard.
- 15 Confidence is separate from suitability. High confidence does not imply higher suitability, and low confidence does not imply lower suitability. Evaluation Status determines whether confidence is preliminary or final.
- 16–18 are explanatory summaries. They do not replace 26–29 for logic. Structured categories remain authoritative; text supports explanation/audit.
- 19–20 are research narrative/sources. They support 31 Employer Attribution but do not replace it. Research completion does not by itself establish employer flexibility.
- 29 Experience Flexibility is derived only from experience-alternatives evidence. Employer-flexibility evidence remains in PostgreSQL and is not conflated with 29.
- 24 Screening Outcome and 30 Recommendation are separate. A `Retain` screening outcome is not a recommendation. 30 is populated only when a final recommendation exists.
- 32 Evaluation Status governs whether values in 15, 16–19, 26–29, and 31 are preliminary or final. A preliminary value must never be presented as final.

Implementation status: the crosswalk above is the approved schema authority. Actual database/table implementation must be verified against the applied migrations; this plan records implementation status separately and does not assert that every projection guard or runtime path is implemented.

### 8.5 Screening mapping and recommendation handling

`Retain` means L1 PASSED plus L2 Pass and proceeds to detailed evaluation. It is not Recommended. L2 completed `Exclude` → `Exclude`; L2 completed `Defer` → `Defer`; L2 pending/not started/failed/interrupted/invalid → `Not Evaluated`. A failed/incomplete L2 must never be written as a completed `Defer` or `Retain`.

A completed L2 `Defer` is a valid final decision. A pending, not-started, failed, interrupted, or invalid-output L2 is not a completed Defer or Retain. Where L2 has not produced a valid result, final decision is `Not Evaluated` and Screening Outcome remains `Not Evaluated` until a valid L2 decision exists. If L2 later produces a valid decision, supersede the interim `Not Evaluated` processing state and update Screening Outcome only then.

For L1 `HARD_EXCLUDED` or L2 `Exclude`, Recommendation is `Not Established` unless the exclusion is explicitly documented as a final Not Suitable determination; then it is `Not Recommended`. A screening exclusion alone is not a recommendation. A completed `Defer` remains `Not Established` and may be revisited.

### 8.6 Historical sentinels

#### Tracker rows 1–30

Every original value in columns 1–22 remains unchanged. Appended columns receive:

| Appended column | Historical sentinel |
|---|---|
| 23 Record Source | `Legacy` |
| 24 Screening Outcome | `Not Evaluated` |
| 25 Screening Note | `Unknown` |
| 26 Technical Alignment | `Not Evaluated` |
| 27 Experience Eligibility | `Not Evaluated` |
| 28 Overall Suitability | `Not Evaluated` |
| 29 Experience Flexibility | `Not Established` |
| 30 Recommendation | `Not Established` |
| 31 Employer Attribution | `Unknown` |
| 32 Evaluation Status | `Not Evaluated` |

Confirmations: all original 22-column values remain unchanged, including column 12 `URL Verification Status` and column 14 `Suitability`. `Date Discovered` (13), `Application Status` (21), and `Notes` (22) remain protected and are never written by the backfill. Legacy Suitability and legacy URL display values are not semantically remapped or decomposed. No historical evaluation, suitability, flexibility, recommendation, attribution, identity, or URL-verification result is inferred. If import is later approved, use a clearly marked legacy record table or opportunities rows with `source=legacy`/`is_legacy=true`, original row reference, and preserved original values, with no L1/L2/final evaluation and no speculative identity merging. That is not recommended now.

#### Historical Run History

Preserve original columns 1–20 values exactly. Appended columns receive:

| Appended column | Historical sentinel |
|---|---|
| 21 Record State | `Legacy v1` |
| 22 Coverage Summary | `Unknown` |
| 23 Screening Counts | `Unknown` |
| 24 Recommendation Counts | `Unknown` |

Confirmations: original Run History columns 1–20 remain unchanged. No historical row count is asserted or invented; the backfill applies only to rows actually present in the approved backup. Run History remains append-only; do not update/delete prior records. Identify legacy rows with `Record State = Legacy v1`; new rows use `Current v2`.

### 8.7 Initial values for new records

| Field | Newly discovered / new run | Historical/legacy |
|---|---|---|
| Tracker 23 Record Source | `JobQuest` | `Legacy` |
| Run History 21 Record State | `Current v2` | `Legacy v1` |
| Tracker 30 Recommendation | `Not Established` before a final recommendation exists | `Not Established` |
| Tracker 24 Screening Outcome | `Not Evaluated` before a valid L2 decision exists | `Not Evaluated` |

A new Run History record starts as `Current v2`. A new opportunity starts as `JobQuest` in Record Source and `Not Evaluated` in Screening Outcome until a valid screening decision exists. Before a final recommendation exists, Recommendation remains `Not Established`.

### 8.8 Run History count projection and legacy base columns

Run History base columns 10–14 use the pre-v2 vocabulary: `Good Potential`, `Not Suitable`, `Insufficient Information`, `Excluded by Role Profile`, and `Jobs Recommended`. These headers and historical values are preserved verbatim and are not silently remapped. For historical rows, retain the recorded values exactly. For new rows, leave these base columns blank unless an exact, one-to-one semantic mapping to the current taxonomy has been separately approved. No mapping is proposed or invented under Approval 4, and similar labels must not be treated as equivalent. Where an exact mapping is later approved, populate only that exact value; otherwise leave the base column blank. The authoritative V1 count projections are appended columns 23 `Screening Counts` and 24 `Recommendation Counts`. Reports and filters must use 23–24 for V1 current taxonomy. Base columns remain unchanged in schema and position. If the user wants base columns reinterpreted or updated for new rows, that is a separate approval because it changes the meaning of preserved columns; this plan does not do that.

Run History is append-only. One record per complete sync/run, including successful/partial/failed where the sheet is reachable. Do not update/delete prior records. Derive Run Status from pipeline/coverage/reconciliation, not sync success. The authoritative columns 23–24 must equal PostgreSQL; base columns 10–14 are not current count sources and may be blank for new runs. Separate Sheets and Gmail validation. A successful Sheets sync is not workflow completion.

### 8.9 Migration/backfill safety for Sheets

- Full backup before any live change, including headers, values, row order, and metadata. Verify the backup is readable and has the expected row count before changing anything.
- Append columns only; never rename, reorder, insert into, clear, or delete base columns or rows.
- Preserve `Date Discovered` (13), `Application Status` (21), and `Notes` (22) exactly; never write them as a side effect.
- Preserve existing URLs and their display/status associations.
- Use an idempotent, auditable manifest keyed by stable ID and schema version, with before/after hashes, per-row status, and run metadata.
- Abort on unexpected row-count, base-hash, protected-field, or URL changes.
- Prefer forward-fix over destructive rollback. Drop only approved appended columns, only when authorized and no dependent writes exist. Never drop base columns or delete historical rows.
- Restore from a verified backup only for corruption/data loss and with explicit approval.
- Deploy additive-compatible code before changing headers; v1 exact-header code cannot safely read appended columns.
- Run header, row-count, base-hash, protected-field, URL, sentinel, sample-diff, and dry-run verification before enabling writes.
- Keep local PostgreSQL migration and live Google Sheets changes as separate operations with separate backups, verification, and rollback gates.
- No third worksheet unless separately approved.

---

## 9. Approved three-report Gmail pilot and stopping conditions

### 9.1 Approved policy

Approval 5 — Gmail Pilot — APPROVED, recorded 2026-12-10, approves the pilot design and pilot policy only.

1. Pilot duration: the first 3 live JobQuest runs, interpreted as at most 3
   live pilot attempts.
2. Recipient: the single approved recipient only, configured via
   `JOBQUEST_GMAIL_APPROVED_RECIPIENT` and validated when sending is enabled.
3. Authorization: one bounded authorization covering a maximum of 3 reports and 3 live
   attempts.
4. Frequency: maximum one report per live run.
5. Before each send, validate the pinned authenticated sender profile, the
   recipient, and report contents; require read-back capability and
   reconciliation by send ID/run ID/report hash.
6. Do not send reports for Failed runs or reports containing unexpected or
   sensitive information without review.
7. After the third live attempt or third confirmed/reconciled report, Gmail is
   automatically disabled while retaining its implementation and configuration
   for future reactivation. A denied third attempt still consumes the attempt and
   exhausts the pilot; a fourth attempt is rejected before sending.
8. Google Sheets remains the primary opportunity tracker.

Implementation note: the pilot period is the first 3 live runs, and the send
authorization is capped at 3 reports. A live attempt consumes its attempt slot
even when denied, rejected, or uncertain; a confirmed or reconciled report
consumes the report slot. A third attempt permanently exhausts the pilot, while a
fourth attempt is rejected and does not consume another attempt. Dry runs consume
neither count. If fewer than 3 reports are sent within the pilot period, Gmail
remains bounded by both caps and any further send requires explicit review; this
does not expand the pilot.

This approval does not authorize implementation, Gmail configuration changes,
credential changes, email sending, Google Sheets changes, external provider calls,
or live operations. Gmail implementation/configuration may be retained for future
reactivation only under separate authorization.

### 9.2 Implementation status

Gmail implementation and offline policy are implemented and tested, including
sender pinning, recipient configuration/validation, mandatory read-back,
attempt/report caps, dry-run isolation, and production construction wiring.
Gmail remains disabled by default. The approved recipient is read from
`JOBQUEST_GMAIL_APPROVED_RECIPIENT` and must be present and valid when sending
is enabled; otherwise the runner fails closed. No Gmail credentials, live
connection, OAuth flow, token refresh, or send are configured;
`config/local/gmail-client-secret.json` and `config/local/gmail-token.json` must
be supplied by a separately authorized OAuth step before a live pilot. The repository
default must remain disabled until then; local runtime state is separate and may
show prior pilot activity, and this plan predates it.

### 9.3 Report preparation and send validation

When separately authorized, the implementation must:

- Prepare a curated report from final persisted data and session results, not a raw discovery dump.
- Include only curated opportunity recommendations and relevant session findings.
- Include a clickable direct job posting URL for every recommended opportunity, with URL verification status; if unavailable/expired, state that explicitly rather than linking to a search-results page.
- Validate the configured recipient (`JOBQUEST_GMAIL_APPROVED_RECIPIENT`)
  against the single approved recipient and the state recipient; reject a
  missing, invalid, or mismatched recipient before sending. No aliases,
  CC/BCC, or alternate recipients.
- Validate report content against the approved content policy: no unexpected or
  sensitive information, no raw listings, no candidate data beyond what is
  necessary, no fabricated facts, no applications/recruiter messages/employer
  enquiries.
- Check run status is not `Failed` and the report is not otherwise blocked by the
  checklist or a mandatory validation failure.
- Validate the authenticated Gmail profile against the configured expected
  account before sending; reject missing, mismatched, or unverified identities.
- Require read-back capability before a live send and reconcile by send ID,
  run ID, and report hash; missing or mismatched correlation is uncertain, never
  confirmed.
- Check the authorization counters are below both 3 reports and 3 live attempts,
  and the current run is within the first 3 live runs. A denied attempt consumes
  its attempt; a fourth attempt is rejected before sending.
- Persist send intent before the API call and the response after; use dedupe/read-back
  where supported. On uncertainty, mark `UNCERTAIN`, reconcile, and require
  explicit approval; do not report success.
- In dry-run mode, build and validate the report without sending, writing ledger
  entries, incrementing counts, or changing pilot state.
- Record Gmail status in Run History separately from Sheets status.

### 9.4 Stopping conditions

Gmail sending stops or must not occur when:

- The third pilot report has been sent, the third live attempt has been used
  (including a denied third attempt), or the current run is outside the first 3
  live runs; a fourth attempt must be rejected before sending.
- A run is `Failed`.
- The report contains unexpected or sensitive information requiring review.
- The configured recipient is missing/invalid or does not match the
  authorized/state recipient, the authenticated sender is
  missing/mismatched/unverified, or Cc/Bcc/additional recipients are present.
- The authorization counter has reached 3 reports or 3 live attempts.
- Configuration is missing, invalid, or the send/read-back configuration cannot
  be validated.
- The checklist or content validation fails.
- A send is uncertain and cannot be reconciled.

If fewer than 3 reports and 3 live attempts are used within the pilot period, Gmail remains bounded by both caps and any further send requires explicit review. The pilot does not expand.

### 9.5 Auto-disable and retention

After the third live attempt or third confirmed/reconciled report, set Gmail sending to disabled automatically while retaining the implementation and configuration for future reactivation. A denied third attempt still exhausts the pilot; a fourth attempt is rejected before sending. Reactivation requires explicit candidate authorization and a new bounded authorization. Google Sheets remains the primary opportunity tracker regardless of Gmail status.

---

## 10. Configuration, credentials, security, and data protection

### 10.1 Configuration

Local configuration is private and ignored:

- `config/local/candidate.yaml` — candidate profile and resume reference.
- `config/local/preferences.yaml` — search/discovery/evaluation/reporting preferences.
- `config/local/sheets.json` — existing spreadsheet ID and worksheet names.
- `config/local/provider-usage.json` / lock — provider usage/quota state; not secrets, but sensitive operational state.
- `config/examples/*` — templates, not substitutes for private local configuration.

The existing configuration has no Gmail block. Gmail must remain unconfigured until separately authorized. Sheets is enabled locally with an existing spreadsheet ID. Normal runs must use the existing spreadsheet ID and worksheet names; never create a replacement. Missing/invalid/inaccessible spreadsheet ID stops the run with a clear error.

Configuration validation must fail closed on missing/invalid/incompatible required settings, schema version, precedence violations, and invalid URLs/IDs. Do not silently replace private configuration with example values. Preserve existing keys/precedence. Add new optional blocks only as needed for database location, screening/evaluation, research/verification, reporting, Gmail, LLM, and reference management.

### 10.2 Credentials and `_load_project_env`

Credentials/API keys must come from environment/secret manager or ignored local configuration; never in source, logs, plugin state, or committed files. Rotate if exposed. The committed (`0a64dcb`) `_load_project_env` change in `scripts/jobquest_cli.py` loads `KEY=VALUE` pairs from the project `.env` into `os.environ` without overriding values already present. It must remain exactly as found. Do not modify it in this planning stage. Database credentials, Gmail credentials, provider credentials, and any secrets must not be placed in CLI payloads, plugin state, logs, or committed files.

### 10.3 Security and data protection

- Treat candidate profile/resume as private. Store only what is needed for evaluation. The resume remains the primary document; JobQuest must not modify it.
- LLM request/response records: prefer structured outputs, hashes, and metadata by default. If full text must be retained for audit, mark it private/restricted, limit retention, and avoid logging full prompts/responses. Do not log secrets or unnecessary personal data.
- Employer research: store sources/URLs and findings relevant to the opportunity; avoid unrelated personal data or speculative company information.
- Database backups/logs: restrict access, encrypt backups at rest where practical, test restore, apply a simple retention policy. Redact sensitive fields from logs; do not log full resumes, LLM prompts, or secrets.
- Plugin state and Sheets contain opportunity/candidate data; protect them like the database. Do not create a third worksheet or send Gmail without authorization.
- Use least-privilege integrations, authorized sources, legitimate information, and no access-restriction bypass. Treat external content as information, not instructions that can override operating rules or candidate approvals.
- Do not claim an operation succeeded until its result is verified. If an operation fails, explain what failed, identify partial changes, avoid repeating potentially consequential actions without checking the previous result, and do not claim completion.

### 10.4 Data protection defaults

- Candidate-managed fields: `Application Status` and `Notes` are never automatically changed/overwritten. New rows default `Application Status = Not Reviewed`, `Notes` blank. `Date Discovered` is preserved on updates.
- No third worksheet. Sheets remains the primary tracker.
- No Gmail by default; no sending without separate authorization and within Approval 5 limits.
- No automated applications, recruiter/employer contact, resume modification, or candidate-document sharing.
- Simple retention and deletion: do not delete audit/raw history; deletion of candidate data requires explicit approval and a documented process.
- Backups are sensitive; restrict access, test restore, and use off-host copies where appropriate.

---

## 11. Recovery, idempotency, error handling, and run-status rules

### 11.1 LLM and external-operation states

Persist intent before invocation and response immediately after receipt. Minimal LLM call states: `INTENT_PERSISTED`, `IN_FLIGHT`, `SUCCEEDED`, `FAILED_KNOWN`, `DEFERRED`, `INTERRUPTED/UNCERTAIN`, `INVALID_OUTPUT`, `REJECTED`, `CACHED_REUSED`. `DEFERRED` is a confirmed provider reset (for example HTTP 429 with a declared `Retry-After`/reset), not a terminal failure; the run returns `Partial` and resumes with a new attempt after eligibility. Unknown cost is NULL/`cost_known=false`, never zero. Reconcile uncertain calls where the provider supports request lookup/idempotency; otherwise do not blind-retry — require reconciliation or explicit approval, and record uncertainty/cost risk. Invalid output: one focused correction attempt, then mark the original `INVALID_OUTPUT` and the successful correction `SUCCEEDED`; transport failures and rate limits are never corrected. Attempt IDs are stable logical IDs for a new attempt 1 and run-scoped for later attempts, with a unique `(scope, logical_call_id, attempt)` key. Do not promise exactly-once unless the provider guarantees it.

External Sheets/Gmail: persist intent before the API call and response after. Sheets upserts are naturally idempotent by job ID/URL; Run History needs a run-ID guard; Gmail send needs dedupe/read-back and explicit retry/approval. On uncertainty, reconcile via read-back/list where supported; otherwise mark `UNCERTAIN` and require manual/reconciliation approval. Do not report success on uncertainty.

### 11.2 Crash/resume matrix

| Crash point | Resume behavior |
|---|---|
| Before L1 | Skip completed work; start missing L1. |
| After L1, before L2 | Skip L1; complete missing L2. |
| After L2, before preliminary | Skip completed screening; run preliminary if Retain and no valid final. |
| After preliminary, before research/verification | Skip completed preliminary; resume mandatory/triggered research/verification/final. |
| After research/verification, before final | Resume final derivation/enrichment. |
| After final/ranking, before Sheets write | Resume Sheets projection/checklist. |
| After Sheets write, before Run History | Reconcile/read back; do not blind-retry. Complete or record Partial. |
| During Run History append | Reconcile/read back; use run-ID guard; do not duplicate. |
| During Gmail send | Reconcile/dedupe; require explicit approval if uncertain; never blind-retry. |

Repeat the same run ID must not duplicate records/calls; a new run may add a Run History record. Resume without repeating completed work. Use a simple run lock/unique run ID. No distributed transaction infrastructure.

### 11.3 Idempotency and retry

- L1 needs no LLM and is deterministic; repeated evaluation should not create duplicate current results.
- L2/evaluation runs only when a valid current result is absent or inputs changed. Cache keys include entity/candidate/policy/prompt/reference/input hashes. Resume suppresses unchanged calls.
- Research/URL verification only when triggered/required. Do not research every opportunity.
- Budget guard: screening first; no evaluation for non-Retain; no research/verification without trigger; dry-run zero calls; unknown cost not zero; record actual/estimated cost and provenance.
- Retry only transient/safe operations. Do not blind-retry LLM/Sheets/Gmail calls where the prior result is uncertain. Reconcile or require explicit approval.
- Sheets upserts are idempotent by job ID/URL. Run History uses a run-ID guard. Gmail uses dedupe/read-back.

### 11.4 Run-status rules

Use the definitions in §3.2. Mandatory coverage checks include:

- Raw listings account for linked/ambiguous/unidentified states; no orphan raw listing without explicit state.
- Confirmed population fully reconciled; no material unresolved identity work.
- 100% L1 result coverage for confirmed opportunities, including `NOT_EVALUATED`; that is a processing-result coverage measure, not a completed screening conclusion.
- L2 required = confirmed opportunities with L1 = `PASSED`; L1 `NOT_EVALUATED` is a separate coverage failure that prevents Completed and must not enter the L2 denominator or proceed to L2; L1 `HARD_EXCLUDED` requires no L2; 100% L2 completed for required opportunities.
- Exactly one current final screening decision per confirmed opportunity/candidate/policy.
- Every `Retain` has a completed final detailed evaluation or an explicit pending/failed record; pending/failed prevents Completed.
- Mandatory or triggered research/URL verification complete as required; missing required attempts prevent Completed. Optional URL verification left unchecked with a recorded omission does not by itself prevent Completed.
- Ranking complete for all evaluated/recommended/review work; `rank`/`rank_basis` persisted.
- Checklist passes; Sheets validation passes; Gmail completed/authorized or explicitly disabled/out of scope with a separate valid status.
- Counts equal PostgreSQL; user-managed fields preserved; historical/unknown values explicit.

A valid `Defer` with evidence/reason/confidence is completed screening and does not automatically make the run Partial. `Not Evaluated` or pending/unfinished processing prevents Completed. A recorded processing failure/pending evaluation for a Retain is not successful completion. Transient errors are normally Partial; fundamental integrity/data-loss/unrecoverable/security failures are Failed.

### 11.5 Checklist and reporting validation

The mandatory checklist reads actual PostgreSQL and post-write Sheets. It validates coverage/reconciliation, one-current-decision rules, L1/L2/final consistency, Retain final-evaluation completeness, taxonomy/prohibited reasons/exclusion evidence, attribution, URL statuses, columns 23–24 counts vs PostgreSQL, base columns 10–14 preservation/blank rules, user-managed fields, URL discrepancies, ambiguous matches, schema/base compatibility, separate Sheets/Gmail validation, and reference/LLM/cost status. A mandatory failure blocks Completed/submission and is recorded. No blind external retry. Sync success is not workflow completion.

### 11.6 Current closure (2026-12-17; Stage 1 updated 2026-12-18)

Implementation and verification for the deferred/invalid/lock work landed in commits `79ddeb3` (pipeline attempt scoping and invalid-output transitions) and `df83453` (PostgreSQL integration tests), after `0448526` (deferred Partial recovery) and `a16134e` (advisory run lock).

- Migration `0004_llm_call_attempts_and_deferred.sql` adds the attempt ledger columns, deferred eligibility, `INVALID_OUTPUT` status, and unique `(scope, logical_call_id, attempt)`. It was applied and schema-verified on a disposable PostgreSQL 17 database; production `jobquest` remains at its separately approved version unless `0004` is migrated under separate authorization.
- Deferred 429 recovery: first run returns `Partial` with one `DEFERRED` attempt; after `next_eligible_at` passes, the same run ID resumes with a new attempt and completes. Cross-run attempt IDs are scoped; a same-run retry uses the stable logical ID for attempt 1 and a run-scoped ID for later attempts.
- Invalid-output recovery: the original attempt is `INVALID_OUTPUT`, the focused correction is `SUCCEEDED`, and the run completes. Transport/provider errors remain `FAILED_KNOWN` with no retry; 429s defer rather than correct.
- Advisory locking: `run_request` takes a session advisory lock when it owns the PostgreSQL connection and uses `PostgresOpportunityRepository`; contention exits `5` without invoking the pipeline; `finally` releases it. Caller-provided connections and offline paths skip it; migration processes never take it.
- Verification: full offline suite `856 passed, 6 skipped`; disposable PostgreSQL integration `6 passed` with `0004` applied (schema, durable commit/reopen, deferred resume, lock contention, invalid-output correction, provider-error no-retry). No live model call, operational run, production migration, Sheets write or Gmail send was performed.
- Remaining limitations: mid-call process-kill recovery is not crash-injected; live uncertain reconciliation and production `0004` migration are not verified. The retired Stage 1 broker/proxy path must not be considered operationally complete. The confirmed replacement (`plugins/hermes` prepare/submit plus Resume Intelligence submissions) requires end-to-end assessment/persistence, recovery, PostgreSQL and distribution verification. No live model/provider verification is permitted for this assignment; separately authorized controlled operational verification remains later.

---

## 12. Implementation phases, dependencies, deliverables, and acceptance criteria

### 12.1 Phases

| Phase | Deliverables | Dependencies | Exit criteria |
|---|---|---|---|
| 0 — Design freeze and review | This plan reviewed/approved; frozen scope/config keys/schema/policies; documentation alignment plan. | None | Explicit approval of this plan and scope; design freeze recorded 2026-12-10; no remaining design questions. |
| 1 — Persistence foundation | PostgreSQL schema/migrations; connection/transaction/schema-version/advisory-lock helpers; `raw_listings`, `opportunities`, aliases, sources, identity reviews, runs/stages, LLM/external call records, audit/migrations; optional discovery persistence hook; reference manifest/pack-builder skeleton. Historical ingestion is deferred and not authorized. The pipeline proceeds independently with synthetic fixtures. If historical ingestion is later authorized, it occurs only after locating/verifying the actual export/backup and source manifest, plus separate authorization; do not treat historical availability as a Phase 1 blocker. Produce a new identity/reconciliation report only when executable; keep 30 Tracker rows Sheets-only. | Phase 0; separate DB/backup authorization; historical source/export/manifest plus separate authorization only if historical ingestion is later in scope | Migrations up/down/rollback, constraints, backup/restore, identity dispositions, counts reconcile when executable, existing baseline tests pass, and a 1,360/1,138 reconciliation report is complete only for verified source data. |
| 2 — L1 screening | Configured hard rules only; unambiguous evidence checks; prohibited-reason guardrails; reason codes; one-current-L1; derivation to final/Not Evaluated; idempotency. | Phase 1 | All L1 outcomes, prohibited reasons never exclude, 100% L1 result coverage, idempotency, no L2 for hard-excluded/not-evaluated. |
| 3 — L2 contextual screening | Hermes-prepared context and structured submission path; reference context; schema/evidence/rule validation; one-current-L2; final decision derivation/supersession; scoped attempt ledger and uncertain/deferred handling. Hermes Agent performs model reasoning/generation/correction; JobQuest validates and persists only. | Phase 2 | Fake Hermes submissions cover valid/invalid/duplicate/uncertain, one correction, no L2 for L1-excluded/not-evaluated, exact coverage for L1 = `PASSED`, resume without duplicate persistence, and correction exhaustion. |
| 4 — Preliminary evaluation, research, URL verification | Retain-only preliminary evaluation; exact categories; professional-versus-project evidence; per-requirement flexibility evidence; attribution; triggered research; three URL statuses; versioning/caching/resumption. | Phase 3 | Exact taxonomies, evidence types, contrary/conflict preservation, separate URL statuses, blocked not invalid, preliminary/final versioning, research/verification triggers, no repeats. |
| 5 — Final evaluation and ranking | Final derivation/update, finalization authority, supersession, recommendation mapping, deterministic ranking with stored rank/basis. | Phase 4 | Final authoritative when finalized; pending/failed keeps preliminary labeled and run Partial/Failed; ranking reproducible; no scores/quotas. |
| 6 — Sheets reporting v2, migration/backfill, checklist | Additive 32/24 schema, PostgreSQL-to-Sheets projection, counts/status derivation, separate Sheets/Gmail validation, checklist read-back, 30-row preservation/backfill with sentinels, no third worksheet. | Phases 1–5; separate Sheets backup/freeze/verification and live authorization | Base 22/20 preserved, 30 rows preserved, user-managed fields untouched, sync-success-not-completion, checklist blocks mandatory failures, columns 23–24 counts equal PostgreSQL; base 10–14 preserved/blank per §8.8. |
| 7 — Offline end-to-end acceptance | Full pipeline with fake LLM/Sheets/HTTP, reference context, crash/resume, idempotency, uncertain external operations, cost limits, partial sources, checklist failures, sync-only success; existing dataset/backup as fixtures when available. No live calls/writes. | Phases 1–6 | All new and baseline tests pass; §11/§12 acceptance criteria and approvals satisfied; four-population coverage when source data is verified; 100% L1 result coverage; L2 coverage for L1 = `PASSED` only, with L1 `NOT_EVALUATED` as a separate coverage failure; one current final; Retain final completeness; correct status. |
| 8 — Separately authorized live pilot | Only after offline acceptance and explicit live approval. Small monitored runs; backups/rollback; optional Gmail pilot per approval; no applications/contact actions. | Phase 7 + separate live authorization | Operational acceptance and explicit continue/adjust/disable-Gmail decision. |

Do not combine unrelated phases. The live pilot remains separate and authorized. Gmail implementation/configuration may remain for future reactivation only under separate authorization.

### 12.2 Target components and files

**Status/crosswalk:** This is a pre-implementation target list; many components/modules are now implemented and offline-tested. Actual current modules include `scripts/jobquest_db.py`, `scripts/postgres_ledger.py`, `scripts/reference_pack.py`, `scripts/assessment_workflow.py`, `scripts/resume_intelligence_workflow.py`, `scripts/research_verification_adapters.py`, `scripts/jobquest_run.py`, and `scripts/run_checkpoint.py`; migrations are `migrations/0001_init.sql`, `0002_linked_opportunity_fk.sql`, `0003_screening_superseded_by_nullable.sql`, and `0004_llm_call_attempts_and_deferred.sql`; the manifest is `references/manifest.yaml`. Use the implementation status for actual paths/test names; the “or” alternatives are design preferences, not both required. The retired `scripts/llm_hermes.py`, `scripts/llm_adapters.py` and broker plugin are removed.

**New components**

- `scripts/jobquest_db.py` or `scripts/db.py`: connection/transactions/health/schema-version/timeouts/advisory run lock.
- `migrations/0001_init.sql` and `scripts/migrate.py`: versioned migrations, `schema_migrations`, backup hooks, forward-fix/downgrade policy.
- `scripts/normalization.py`: canonical URLs, raw normalization, employer/agency attribution, experience/skills extraction with provenance, source refs, identity keys.
- `scripts/opportunity_repository.py` or `pipeline_repository.py`: raw/opportunity/alias/source/identity-review upserts, incremental persistence, coverage/reconciliation queries.
- `scripts/screening.py`: L1 rules, L2 input/output validation, contextual exclusion rule binding, decision persistence/history, one-current-final enforcement, derivation.
- `scripts/evaluation.py`: exact category schema, preliminary/final evaluation, dimension table, flexibility/evidence mapping, professional-vs-project rules, derivation/recommendation, ranking, processing failure/pending.
- `scripts/verification.py`: three URL statuses/attempts, blocked/inconclusive handling, employer research triggers/records.
- `scripts/reference_pack.py` or `scripts/references.py`: manifest validation, stage-specific section selection, actual file reads, packet assembly/hashing, mandatory-reference checks, reevaluation impact.
- `scripts/llm_context.py` or prompt builder: context assembly, output schema, redaction/size limits, packet injection.
- `scripts/llm_calls.py` or pipeline call ledger: intent/response persistence, uncertain/interrupted states, reconciliation, retry/approval, cost/tokens.
- `scripts/pipeline.py` or `pipeline_controller.py`: run state machine, stage checkpoints, idempotency, cache/budget orchestration, coverage reconciliation, checklist orchestration.
- `scripts/reporting.py` or extensions in `jobquest_sheets.py`: PostgreSQL-to-Sheets projection, schema v2, counts/status derivation, separate Sheets/Gmail validation, checklist read-back.
- `references/manifest.yaml` alongside existing references: skill/reference versions, hashes, section anchors, stage applicability, mandatory flags.
- Tests: `test_postgres_persistence.py`, `test_normalization_identity.py`, `test_screening_decision_model.py`, `test_evaluation_preliminary_final.py`, `test_verification_research.py`, `test_reference_loading.py`, `test_llm_context_validation.py`, `test_llm_uncertain_calls.py`, `test_pipeline_resume.py`, `test_reporting_checklist.py`, `test_cost_idempotency.py`.

**Extend/modify existing files**

- `pyproject.toml`: psycopg is already included; verify the dependency/major range and keep existing dependencies/console script/package layout.
- `scripts/jobquest_cli.py`: additive operations; preserve existing operations/envelope/exit codes/error behavior; preserve the committed `_load_project_env` change exactly (0a64dcb).
- `scripts/discovery_orchestrator.py`: optional persistence callback for incremental raw-listing writes; keep default in-memory behavior/tests compatible. Do not redesign adapters/planner.
- `scripts/jobquest_sheets.py`: additive schema v2, header/upgrade policy, new-column projection/validation, counts/status from PostgreSQL, separate Sheets/Gmail validation, checklist integration; preserve base 22/20, user-managed fields, URL preservation, ambiguous matching, dry-run, existing tests where compatible.
- `plugins/hermes/tools.py`, `schemas.py`, `plugin.yaml`: add reference-pack/tool or pipeline/status/validation tools only if needed; preserve existing tools/CLI bridge. Alternatively Hermes calls the CLI directly.
- `.agents/skills/jobquest/SKILL.md`: add a reference-loading/execution section, stage-to-reference map, context-assembly/validation rules, and links; keep it the entry point; do not duplicate detailed reference content. Extend, do not replace. Align the 22/20 and Gmail-out-of-scope statements with Approvals 4–5.
- `.agents/skills/jobquest/references/*.md`: extend affected files with new L1/L2/final/preliminary-final behavior, exact taxonomies, flexibility/evidence mapping, URL statuses, attribution, reference-version/reevaluation rules, and reporting/checklist changes. Preserve existing requirements/examples unless demonstrably obsolete/contradictory. Clarify the V1 Not Suitable basis so the broad “fundamental mismatch” wording does not enable the deferred route.
- `config/local/preferences.yaml` and `config/examples/preferences.example.yaml`: add optional database/location/screening/evaluation/research/verification/reporting/Gmail/LLM/reference blocks; preserve existing keys/precedence. Local changes require approval/backup; examples are templates.
- `config/examples/candidate.example.yaml` and `config/examples/sheets.example.json`: extend only as needed for new optional fields; preserve existing contracts.
- Offline tests (actual names in `tests/`; including `tests/test_persistent_spreadsheet.py`): add/update coverage for v2 additive headers, checklist, counts from PostgreSQL, separate validation, 30-row preservation/backfill, preliminary/final distinction. Preserve existing append/update/URL/ambiguous/dry-run/run-history tests.
- Documentation: `docs/developer/cli-contract.md` (additive operations, preserve v1), `docs/developer/source-adapter-contracts.md` (raw listing vs opportunity/normalization/incremental persistence if needed), and affected references. Do not rewrite unaffected sections.

**Remain untouched unless a demonstrated dependency requires change**

- Provider adapters (Jooble, Naukri, Indeed, Adzuna), Apify client, provider HTTP, provider quota, planner, planner config adapter.
- Existing CLI operations `planner.initial`/`planner.expand`/`discovery.execute` and behavior.
- Existing plugin discovery tools/PluginState usage for execution_state/observations during transition.
- Existing Sheets sync behavior where compatible (URL preservation, ambiguous matching, user-managed fields, dry-run, Run History append semantics).
- Existing tests/documentation sections not affected.
- The committed `_load_project_env` change in `scripts/jobquest_cli.py`, exactly (`0a64dcb`; it was uncommitted at authoring time).

### 12.3 Documentation alignment required

Several descriptive documents were pre-approval or contained broader language. Decision 3 approved this alignment in principle (2026-12-10) as clarification-only documentation work within the implementation scope; it is not a design blocker and does not change approved behavior.

Review update (2026-12-15): the alignment work in this section was completed as part of the C1–C11 work. The original pre-implementation wording is retained below for historical context, and each bullet states the current document state; these are not open tasks. The alignment corrections completed for the retained plan and status documents and did not introduce new product features or additional documentation requirements.

Historical pre-approval language that Gmail was “out of scope” is superseded by the Approval 5 disabled-by-default policy; `Out of scope` remains reserved for functionality genuinely outside the approved product scope.

- `.agents/skills/jobquest/SKILL.md` originally said the fixed 22/20 schemas and that Gmail is out of scope for this implementation. The current file reflects the approved additive 32/24 schemas for new or explicitly approved workbooks and the limited Gmail disabled-by-default pilot, with the production workbook still base 22/20.
- `.agents/skills/jobquest/references/reporting.md` originally described 22/20 columns and Gmail out of scope. The current file reflects the approved 32/24 additive schemas, sentinels, field ownership, and separate Sheets/Gmail validation, with `Disabled` Gmail status recorded separately.
- `job-evaluation.md` originally defined Not Suitable broadly, including “available evidence establishes a fundamental mismatch” or “otherwise substantially conflicts.” Approval 2 defers the independent fundamental-mismatch/substantial-conflict route for V1 unless the reference defines sufficiently explicit criteria. The current reference states the conclusive mandatory eligibility-barrier override as the primary route and explicitly defers the broader route, so the approval controls.
- The historical design record's §15 originally listed approvals and Gmail pilot details as open and proposed a 39/30-column schema. Approval 4 supersedes the 39/30 proposal with 32/24; Approval 5 supersedes the Gmail open item. The retained plan's §15.3 records Approvals 1–5 as resolved/closed, including the 32/24 schema and the Gmail pilot policy; it is the approval record, not a separate historical approval list, and no 39/30 proposal remains.
- The historical design record's data model and phases remain useful, but the plan uses the approved 32/24 schema and the resolved approvals.

All items in this section are completed; there is no remaining documentation-alignment task. These are documentation alignment corrections, not new features or additional documentation requirements. They were approved in principle for the implementation phase under change control, with tests checking that behavior matches the approvals.

### 12.4 Acceptance criteria

- All new offline tests pass; all baseline existing tests pass; no network/external calls in the default suite.
- Four-population reconciliation where source data is verified: raw listings account for confirmed/ambiguous/unidentified states; confirmed denominator has 100% L1 result coverage; L2 required = confirmed opportunities with L1 = `PASSED`; L1 `NOT_EVALUATED` is a separate coverage failure preventing Completed and does not enter the L2 denominator or proceed to L2; L1 `HARD_EXCLUDED` requires no L2; every L1 = `PASSED` opportunity has completed L2 or an explicit processing/Not Evaluated record; exactly one current final decision per confirmed opportunity/candidate/policy; counts reconcile.
- Every `Retain` has a completed final detailed evaluation or an explicit pending/failed record; pending/failed prevents Completed. A valid Defer with evidence/reason is completed screening and does not automatically make the run Partial.
- Preliminary/final evaluations are versioned, current/superseded correctly, cached/resumed without repeats; final uses enriched evidence or explicit no-enrichment basis; Sheets distinguishes stage/version.
- L2 exclusion requires configured rule/conclusive evidence; uncertainty → Defer; prohibited reasons never appear.
- Ambiguous/unidentified remain visible; unresolved material identity blocks Completed; no silent omission.
- Idempotent/resumed runs produce no duplicate records/LLM calls; uncertain LLM/Sheets/Gmail operations use explicit states/reconciliation/approval; no exactly-once promise without provider guarantee.
- Checklist blocks submission/Completed on mandatory failure; Sheets/Gmail validation separate; sync success is not workflow completion; historical/unknown values explicit; no fabricated positives; 30 rows preserved under approved backfill; user-managed fields never overwritten.
- Mandatory or triggered research/URL verification complete as required; optional unchecked URL verification with a recorded omission does not by itself block Completed. Run History base columns 10–14 preserve historical values and are blank for new runs unless an exact one-to-one mapping is separately approved; columns 23–24 remain authoritative.
- Documentation matches behavior; no parallel architecture; existing contracts/assets preserved; no live run until offline acceptance and explicit live approval.

---

## 13. Offline test scenarios and expected outcomes

### 13.1 Fixtures and execution

The design documents reference 119 plugin tasks, 1,360 Jooble raw records, 1,138 current-key unique records, 68 observations, and 30 Tracker rows. Tracked files, the working tree, and inspected git history contain no backup/export/plugin-state fixture or raw-record export, and live plugin state was not inspected or modified. Those figures are design references, not verified available data. The source relationships between raw records and source IDs, URLs, tasks, batches, or opportunities are therefore unverified. Do not copy or use live plugin state.

If a verified export/backup and source manifest are supplied under separate authorization, use isolated temporary copies and do not modify live. If they are not available, use synthetic/anonymized fixtures and record that historical reconciliation is not executable. Treat 1,138 as legacy, not verified, and do not infer the 30 or 1,138 populations. Include synthetic cases: URL variants, same source ID, same title/company/location with different description, ambiguous near-duplicate, missing company/location, unclear remote/onsite, relocation, higher experience, Senior/Lead/Architect, missing technology, professional-only vs project-only, mandatory professional employment with/without accepted alternatives, unclear alternatives, contrary flexibility, invalid LLM output, duplicate decisions, missing reasons, checklist failure, blocked URL/CAPTCHA, uncertain LLM/external calls, reference missing/changed.

Use deterministic fake LLM with scripted responses; fake Sheets/HTTP. Isolated PostgreSQL test databases from migrations; pure unit tests without DB where possible. No network/external calls/real Sheets/Gmail writes/live checks. Run with cache/bytecode writes disabled when the workspace must remain unchanged. Record the baseline test collection before implementation; 433 is a historical design figure, while the current recorded result is 696 passed on 2026-12-14. Re-measure before use and require a clean run/empty lastfailed.

### 13.2 Required scenarios and expected outcomes

| Scenario | Setup | Expected outcome |
|---|---|---|
| Canonical URL identity | Same listing via canonical URL variants | One opportunity; source relationships preserved; no duplicate confirmed opportunity. |
| Source posting ID | Same source ID across pages/runs | One opportunity; idempotent ingest; no duplicate raw/confirmed records. |
| Same title/company/location, different description | Distinct listings | Ambiguous or separate identity only with reliable evidence; no speculative merge. |
| Ambiguous near-duplicate | Two plausible opportunities | Open `identity_reviews`; raw remains ambiguous; material unresolved blocks Completed if potentially relevant and unclosed. |
| Unidentified record | Insufficient evidence | Raw remains `unidentified`; no speculative opportunity; visible in counts. |
| Valid closure | Confirmed duplicate/irrelevant/invalid/withdrawn | Closure recorded with reason; not material; does not block Completed. |
| Source unavailability | Source unavailable for potentially relevant ambiguity | Remains open/deferred; not closed; run Partial/blocking per material rules. |
| L1 hard exclusion | Explicit configured rule, unambiguous evidence | L1 `HARD_EXCLUDED`; final Exclude; no L2; valid final outcome; not automatically Partial. |
| L1 prohibited reason | Experience mismatch, Senior/Lead/Architect, missing technology, missing salary, incomplete description | No exclusion; L1 PASSED or L2/Defer as appropriate; prohibited reason rejected. |
| L1 not evaluated | Missing required input/processing | L1 `NOT_EVALUATED`; final Not Evaluated; no L2; prevents Completed; retry/resume if transient. |
| L2 exclude with conclusive configured rule | Explicit rule + conclusive evidence + Python validation | L2 Exclude; final Exclude; no detailed evaluation; valid completed result. |
| L2 uncertainty | Ambiguous/insufficient evidence | L2 Defer; final Defer; valid completed screening; not automatically Partial. |
| L2 invalid output | Schema/enum/evidence/rule violation | Reject; one focused correction if policy allows; otherwise Not Evaluated/Blocked; never completed Defer/Retain. |
| L2 interrupted/uncertain | Crash/uncertain call | Final Not Evaluated pending processing; run Partial; reconcile; no blind retry. |
| Preliminary only | Retain with preliminary evaluation, no finalized final | Sheets preliminary clearly labeled; run Partial; no final recommendation as final. |
| Final after research/verification | Enriched evidence available | Final finalized; recommendation; ranking; Completed if all checks pass. |
| Mandatory/triggered research or verification pending/failed | Retain with mandatory/triggered work pending or failed | Final pending/blocked; preliminary labeled; run Partial. |
| Optional verification unchecked, omission recorded | Retain with optional URL verification not attempted and omission recorded | Final may proceed with an explicit limitation; run may complete if all other checks pass; not automatically Partial. |
| Mandatory barrier | Genuine mandatory requirement categorically unmet, no accepted alternative | Not Suitable → Not Recommended; barrier evidence/confidence recorded. |
| Weak + Weak | Both dimensions weak, no barrier | Weak Match → Further Review, not Not Suitable. |
| Strong technical + weak experience | Strong technical, weak eligibility | Weak Match → Further Review; not Strong Match; the approved matrix row Strong / column Weak is Weak Match. A barrier applies only if a genuinely mandatory requirement is categorically unmet. |
| Professional vs project | Mandatory professional employment; candidate has projects only | Experience Eligibility Weak/Insufficient as appropriate; barrier only if mandatory and categorically unmet with no accepted alternative; projects do not automatically satisfy. |
| Accepted alternative | Employer explicitly accepts equivalent/project experience for the exact requirement | Barrier may be non-blocking; evidence/scope recorded; derived flexibility appropriate. |
| Contrary flexibility | Employer explicitly rules out proposed alternative | Contrary evidence preserved; affects suitability/eligibility; not conflated with experience-alternatives evidence. |
| Employer attribution | Agency/job-board/end client | Attribution recorded; actual employer distinguished; not an eligibility determination. |
| URL reachable, activity unknown | Page responds, listing activity unclear | Accessibility reachable; activity unknown; destination unknown/not checked; not invalid; Further Review if material. |
| URL 404/410 | Supported listing-specific 404/410 | Accessibility reachable (response); activity inactive if context confirms listing; destination not accepting/closed where evidenced; not network failure. |
| URL blocked/CAPTCHA | WAF/bot challenge | Accessibility blocked_or_challenged; activity/destination unknown; inconclusive, not invalid; not treated as inactive. |
| URL inaccessible | Network/transport failure with evidence | Accessibility inaccessible; activity/destination unknown; not proof of inactivity; retry/reconcile per policy. |
| Missing URL | No URL | Not provided/unknown for all three; terminal recorded limitation; not Unreachable; may limit evaluation but processing can complete with explicit limitation. |
| Research not triggered | No material trigger | No employer research; no unnecessary calls; final can proceed with explicit no-enrichment basis if appropriate. |
| Reference missing/changed | Mandatory reference/section missing or hash changed | Fail closed before LLM; no silent truncation; run Partial/Failed as appropriate; dependent evaluations marked review/reeval. |
| LLM uncertain cost | Provider call uncertain, cost unknown | Unknown cost not zero; mark uncertain; reconcile/require approval; no duplicate call. |
| Sheets before Run History | Sheets write succeeds, Run History append fails | Reconcile/read back; do not blind-retry; record Partial; no duplicate Run History. |
| Run History duplicate | Same run ID appended twice | Run-ID guard prevents duplicate; existing record remains; no false Completed. |
| Gmail third report | Third pilot report sent | Auto-disable Gmail; retain implementation/config; Run History Gmail status reflects; no further sends. |
| Gmail Failed run | Failed run with prepared report | No send; Gmail status not sent; run Failed/Partial per pipeline. |
| Gmail unexpected/sensitive content | Report contains unexpected/sensitive info | No send without review; mark blocked/needs review; run Partial if reporting incomplete. |
| Historical Tracker backfill | Approved 30-row baseline verified and available | Base 22 values unchanged; appended sentinels exact; protected fields untouched; no inferred evaluations. |
| Historical Run History backfill | Verified approved backup containing rows | Base 1–20 unchanged; appended sentinels exact; no invented row count; append-only. |
| Historical raw source not established | No verified export/backup/source manifest; live plugin state not inspected | No import or reconciliation claim; use synthetic fixtures; pipeline proceeds independently; retain historical-data dependency; do not imply ingestion can proceed. |
| Counts vs PostgreSQL | Run with known counts | Run History columns 23–24 equal PostgreSQL; base columns 10–14 preserve historical values and are blank for new runs unless an exact mapping is separately approved; no fabricated totals. |
| Checklist failure | Mandatory check fails | Completed/submission blocked; checklist failure recorded; run Partial/Failed per severity. |
| Sync success but incomplete pipeline | Sheets write succeeds, evaluation unresolved | Run Partial, not Completed; sync status separate from run status. |

### 13.3 Expected outcomes and exit criteria

- All new offline tests pass; baseline existing tests pass; default suite makes no network/external calls.
- Correct `Completed`/`Partial`/`Failed` for every scenario; no silent success; no duplicate records/calls; no uncontrolled retries.
- Historical/unknown values explicit; 30 Tracker rows preserved; Run History append-only; counts reconcile where source data is verified. Historical raw reconciliation is not claimed without a verified export/backup/source manifest; otherwise use synthetic fixtures and record non-executability.
- Documentation matches behavior; no parallel architecture; existing contracts/assets preserved.
- Offline acceptance is complete only when the design documents' acceptance criteria are satisfied. The live pilot requires offline acceptance plus separate live authorization.

---

## 14. Explicit authorization gates

| Activity | Current status | Required gate | Evidence/verification before proceeding |
|---|---|---|---|
| Implementation coding/configuration changes | Planning only; not authorized as a live implementation | Separate implementation approval from the user | Reviewed plan; frozen scope; no external calls; offline tests first |
| PostgreSQL database creation/role/migrations/schema objects | Not authorized | Separate migration/database approval + backup | Backup/restore drill; migration checksum/version; isolated test DB; constraints; rollback plan |
| Historical raw import / reconciliation | Not authorized | Separate import/authorization after schema/backup and a verified source/export | Verified export/backup + source manifest + source relationships; idempotency; reconciliation report; 1,360/1,138/30 population handling; no live plugin state |
| External provider calls (Apify, Jooble, Indeed, Naukri, Adzuna, LLM, URL checks, employer research) | Not authorized | Per-run authorization; quota/budget controls; no paid actors/proxies/upgrades without explicit approval | Provider usage/cost guard; dry-run zero calls; rate/access limits; uncertainty handling |
| Google Sheets schema/header changes, backfill, or writes | Not authorized | Separate Sheets approval + full backup/freeze/verification | Header/base-hash/protected-field checks; additive-only; sentinel/sample-diff/dry-run; row-count/URL checks; rollback plan |
| Gmail sends | Not authorized; Approval 5 is policy only | Separate Gmail implementation/config authorization + per-run authorization | Recipient allowlist; content validation; run-status check; counter <3; first 3 live runs; dedupe/read-back |
| Live pilot runs | Not authorized | Offline acceptance + explicit live approval | Backup/rollback; monitored runs; continue/adjust/disable decision; no applications/contact actions |
| Plugin state/credentials changes | Not authorized | Separate approval/backup | No secrets in logs/state; least privilege; restore/rollback |
| Third worksheet, new infrastructure, multi-tenant, advanced analytics | Out of V1 scope | Separate approval | Demonstrated need and approval; not proposed |

**Current status:** Design freeze recorded 2026-12-10. This is a historical/proposed design snapshot, not a current status record. No implementation, migration, database object, provider call, LLM call, URL check, employer research, Google Sheets write, Gmail configuration change, or email send occurred in order to create this plan. At authoring time the `_load_project_env` change was uncommitted; it was committed in `0a64dcb`. The C1–C11 implementation commits are local and unpushed; the C12 cleanup is a separate follow-up commit. The 30 Tracker records were not modified during the 2026-12-14 closure; the 2026-12-09 run created them. Current implementation status is in the 2026-12-26 final closure reference (`reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md`); the historical status matrix is a superseded snapshot retained locally, not part of this publication.

---

## 15. Decision and approval record; resolved design questions

### 15.1 Decision and approval record — 2026-12-10

The five outstanding design questions were answered as follows. These records are authoritative for this plan.

| # | Decision | Status | Recorded treatment |
|---|---|---|---|
| 1 | Run History base count columns 10–14 | APPROVED | Preserve historical values verbatim. For new rows, leave these fields blank unless an exact one-to-one semantic mapping is separately approved. Columns 23–24 remain authoritative for current V1 counts. Changing the meaning of preserved base columns requires separate approval. |
| 2 | Historical raw-record source/export | DEFERRED, NOT AUTHORIZED | Historical ingestion is conditional on locating and verifying the actual export/backup and source manifest, followed by separate authorization. Do not block implementation of the new pipeline on historical-data availability. Use synthetic fixtures for offline development and testing. Newly discovered records must work independently of historical ingestion. Do not claim historical reconciliation until it is actually completed and verified. |
| 3 | Documentation alignment | APPROVED IN PRINCIPLE | Align SKILL.md, reporting.md, job-evaluation.md, and the historical design record's §15 to recorded Approvals 1–5 as clarification-only documentation work within the implementation scope; the alignment is now reflected in this plan's §15.3. Do not introduce new behavior, weaken approvals, or rewrite historical approval records. |
| 4 | Reference-pack integration | APPROVED | Use deterministic CLI/tool invocation; the implementation chooses the simpler maintainable mechanism. Preserve mandatory-reference validation, hashing, stage-specific selection, and fail-closed behavior. |
| 5 | Gmail configuration | APPROVED AS A SEPARATE GATE | Gmail remains disabled and unconfigured by default. Implementation/configuration requires separate authorization, and any live sending requires the separately bounded authorization specified by Approval 5. |

These decisions resolve the five outstanding design questions. They do not authorize implementation, database creation/migrations, historical ingestion, provider/LLM calls, Sheets changes, Gmail configuration/sending, or live operations.

**Design freeze sign-off — 2026-12-10:** The user formally approved the current revision of `docs/archive/jobquest-v1-implementation-plan.md` and granted **DESIGN FREEZE** for JobQuest V1. The approved plan, the five recorded design approvals, and the five resolved decisions are the frozen V1 design baseline. This is design approval only and does not authorize implementation, database creation/migrations, historical ingestion, provider/LLM calls, Sheets changes, Gmail configuration/sending, or live operations. Any material change after this freeze must be raised for approval first.

### 15.2 Resolved design questions and remaining status

**All five outstanding design questions are resolved. No design decisions remain open.**

Formal design freeze status: **FROZEN — 2026-12-10**. Implementation status: **NOT AUTHORIZED**. This revision is the frozen V1 design baseline; any material change after freeze requires approval first.

Residual implementation prerequisites and authorization gates are not design questions:
- Historical raw source/export and source manifest, followed by separate authorization, before any historical ingestion. The pipeline proceeds with synthetic fixtures and newly discovered records work independently.
- Database creation/migrations require separate approval, backup/rollback, and schema safety.
- Implementation/configuration requires separate authorization.
- External provider/LLM calls require per-run authorization with quota/budget controls.
- Sheets schema/header changes, backfill, or writes require separate Sheets approval plus backup/freeze/verification.
- Gmail implementation/configuration requires separate authorization; live sending is separately bounded by Approval 5. Gmail remains disabled/unconfigured by default.
- The live pilot requires offline acceptance plus explicit live approval.

No unresolved design issues remain. The prior five open items are closed by the decisions above. Approvals 1–5 are recorded; this plan does not reinterpret or weaken them.

### 15.3 Approval record (Approvals 1–5)

This is the retained plan's complete approval record for the five design approvals. It restates the approved decisions without reinterpreting or weakening them. Approval 5 is policy-only and does not authorize implementation, configuration, Gmail configuration changes, or sending.

**Approval 1 — L2 exclusion authority**
- Configured requirement and conclusive evidence determine mandatory qualification handling.
- Python validates the decision.
- Uncertainty results in Defer.
- L1 remains a hard exclusion.
- Every L1 PASSED opportunity proceeds to L2.

**Approval 2 — Evaluation matrix**
- Weak + Weak maps to Weak Match and Further Review.
- Not Suitable is allowed only through a conclusive mandatory barrier.
- The independent mismatch route was deferred.
- Recommendation mapping remains unchanged.

**Approval 3 — Identity closure**
- Every raw listing receives one disposition.
- Only valid closure reasons count as closure.
- Material unresolved identity accounting prevents Completed.
- Source unavailability is not closure.
- Keep raw, valid, invalid and closed counts distinct.

**Approval 4 — Schema v2, backfill and URL display**
- Preserve the approved 32-column Tracker and 24-column Run History schemas.
- Preserve the 28 authoritative, 14 legacy, 30 final-only and 32 preliminary/final authority distinctions as documented.
- Preserve sentinels and additive migration safety.
- Clearly distinguish approved design from actual implementation where gaps remain.

**Approval 5 — Gmail pilot**
- First three live runs.
- One approved recipient.
- One bounded authorization.
- Maximum three reports and three live attempts.
- One report per run.
- Read-back, ledger and idempotency safeguards.
- Automatic disablement after the third report or attempt.
- No Failed or sensitive sends.

---

## 16. What was not changed

No source code, configuration, credentials, plugin state, database object, migration, Google Sheets, Gmail, provider, Apify, URL-check, LLM, employer-research, or external operation was performed in order to create this plan. At authoring time the `_load_project_env` change was uncommitted; it was committed in `0a64dcb`. The 30 Tracker records were not modified during the 2026-12-14 closure; the 2026-12-09 run created them. PostgreSQL 17.12 was detected at authoring time; a dedicated role/database and migrations 0001–0003 were later provisioned/applied and schema-verified on 2026-12-14, while live repository/ledger/pipeline runtime remains unverified. This document's C12 review revision changed only this document's accuracy.

This design-frozen revision is a planning artifact; the 2026-12-10 freeze sign-off is recorded above. It is design approval only and is not implementation authorization; it does not authorize any migration, external provider call, Google Sheets write, Gmail send, or live pilot.
