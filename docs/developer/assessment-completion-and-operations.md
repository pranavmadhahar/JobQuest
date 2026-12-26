# Complete-Assessment Invariant, Completion Semantics, and the Historical 1,108 Procedure

Status: current documentation for the implemented JobQuest assessment workflow, including the Commit 7 D1/D2 closure and the historical 30 + 1,108 procedure. It describes implemented and offline-tested behaviour and changes no production code, migrations, schemas, or runtime behaviour. Commit 5 and Commit 6 material is historical and is retained for traceability.

Authoritative sources, in order:

1. Implementation: `scripts/assessment_workflow.py`, `scripts/assessment_repository.py`, `scripts/screening.py`, `scripts/evaluation.py`, `scripts/pipeline.py`, `scripts/jobquest_db.py`, `scripts/migrate.py`, `scripts/jobquest_cli.py`, `plugins/hermes/tools.py`, `plugins/hermes/schemas.py`, and the migrations under `migrations/`.
2. Tests: `tests/test_commit5_*.py`, `tests/test_completion_authority_offline.py`, `tests/test_assessment_postgres_integration.py`, `tests/test_assessment_work_items_postgres_integration.py`, and `tests/test_jobquest_postgres_integration.py`.
3. Commit 5 records: `docs/archive/commit5_defect_report.md` and `docs/archive/commit5_traceability_matrix.md`.
4. Design/history: `docs/archive/jobquest-v1-implementation-plan.md` (historical design; its `1,138` legacy count is a design reference, not verified data) and the historical status matrix (a superseded snapshot retained locally, not part of this publication).

Where this guide and code disagree, code wins; the guide should be corrected. This guide describes only behaviour that is implemented and tested. It does not describe planned work, proposed corrections, or historical ingestion as completed.

---

## 0. What “complete assessment” means

A run is complete when every unique opportunity in the declared scope has an individual, persisted, terminal assessment, or is explicitly preserved as a valid pre-scope historical assessment; all reconciliation, committed-row readback, and idempotency checks pass; and finalization has been authorized and executed. A clean Sheets synchronization, a successful `prepare`, a `ReadyToFinalize` status, or a run count that merely looks finished is **not** completion.

The assessment workflow is deterministic orchestration and validation. Hermes Agent owns all reasoning, model execution, structured evaluation generation, and corrections. JobQuest prepares deterministic context, validates Hermes-supplied output, persists canonical results and ledger attempts, and returns remaining work. JobQuest never invokes a model or external provider in the assessment path.

This guide distinguishes:

- **Terminal assessment outcomes**: `SUITABLE`, `NOT_SUITABLE`, `INSUFFICIENT_INFORMATION`, each with a persisted `ASSESSED` work item and canonical result.
- **Non-terminal states**: pending, in progress, pending research, retryable, failed, blocked, and unresolved identity.
- **Run states**: `Partial`, `ReadyToFinalize`, and `Completed`; the internal completion ledger uses `COMPLETE`, and a failed operation may use `NeedsCorrection`/`Failed`.
- **Reporting dimensions**: assessment, research, URL verification, enrichment, reporting, and synchronization. They are independent; a clean reporting dimension does not make the assessment dimension complete.

---

## 1. Core assessment invariant

### 1.1 Every unique opportunity in declared scope receives an individual assessment

The invariant is:

> Every unique opportunity in the declared scope must receive an individual assessment, or remain explicitly unresolved in a way that blocks completion. Deduplication may collapse raw records into one opportunity, but it must not collapse, skip, top-N filter, or silently stop assessment of a unique opportunity.

“Individual assessment” means one opportunity-level canonical assessment result, not one raw record and not one pipeline stage. A unique opportunity may be assessed through an L2 `EXCLUDE` or `DEFER` without a detailed final evaluation, because those outcomes are themselves terminal assessments. A unique opportunity retained for detailed evaluation must receive a preliminary and final evaluation. The distinction is in the canonical result and work-item state, not in how many LLM calls were made.

The scope is the complete original raw-listing batch plus the candidate/preferences/manifest context used to prepare it. `assessment.prepare` requires a non-empty `raw_listings` array and the full context. `assessment.submit` also requires the complete original raw batch and the same context; a partial or different raw batch is rejected with `SCOPE_MISMATCH`, not accepted as a smaller scope. Batches are transport units for large submissions, not scope caps: a batch may contain 100 submissions while the scope still contains all 1,138 opportunities, but the `raw_listings` and context in each submit must still cover the original prepared scope.

### 1.2 Deduplication preserves raw provenance

JobQuest distinguishes several views. They must not be conflated:

| View | Meaning | Assessment consequence |
|---|---|---|
| Raw records | Every input listing, including duplicates, invalid records, and records needing identity resolution | Each raw ID remains in provenance. Raw count is not the opportunity count. |
| URL-unique records / unique opportunities | Opportunities after identity resolution and URL/source-key matching | Each unique opportunity gets at most one L2 work item; duplicates share that opportunity and its raw IDs. |
| Unresolved identity | Ambiguous or unidentified raw listings that cannot be safely mapped to one opportunity | Creates `IDENTITY_RECONCILIATION` work; it is not an L2 opportunity assessment and blocks completion until resolved. |
| Duplicate/non-job/invalid counts | Separate reconciliation counters | Expected duplicates are preserved with provenance; invalid raw records or duplicate non-job/invalid classifications must be zero before completion. |

In the synthetic deduplication fixture, four raw records produce two URL-unique opportunities, one duplicate raw record, and one unresolved identity. Preparation creates two L2 work items and one identity work item (three work items total). The duplicate L2 work item carries both raw IDs; the identity item carries the ambiguous raw and its candidate opportunity IDs. Submitting terminal assessments for the two L2 opportunities leaves one remaining assessment (the unresolved identity) and blocks finalization. The test asserts this exact account and that no L2 work item silently absorbs the identity raw.

Duplicate raw records must not create separate opportunities or separate L2 assessments. They also must not be deleted: the duplicate work item retains both raw IDs, and the run reconciliation keeps the duplicate count. An ambiguous raw must not be assigned to a candidate by fuzzy title/company/location; it remains an explicit identity item. A missing company is an assessment consideration, not a deduplication bypass. When title, URL and identity evidence are resolvable, missing company is assessable (suitable, not suitable, or insufficient information with `missing_information`); when the missing company is part of an unresolved identity, it remains an explicit `IDENTITY_RECONCILIATION` item; missing title or a malformed listing remains invalid scope. Commit7 covers these cases; see 1.5 and 8.1.

### 1.3 No caps, top-N filtering, relevance shortcuts, or early stopping may bypass assessment

Discovery may have source-specific limits, transport batching, pagination, and provider quotas. Those are not assessment scope. The assessment workflow does not apply a top-N or relevance cutoff to the prepared scope. If an operator attempts to submit only a subset of opportunities, the submission is out of scope; if the raw batch is incomplete, scope validation rejects it. If the full scope is prepared but not all work is submitted, the run remains `Partial` and finalization is rejected. A cap or shortcut that would remove a unique opportunity from the assessment must therefore be surfaced as an explicit scope/reconciliation decision or refused; it cannot be silent.

The completion gate enforces this: a run cannot be `Completed` while any non-protected scope opportunity lacks an assessed L2 work item, any retained opportunity lacks its preliminary/final work, any work is pending/retryable/failed/blocked, or any identity remains unresolved. The status exposes unresolved provisional/work-item IDs in `remaining_assessment_opportunity_ids` and includes `identity_reconciliation:<id>` in `required_submission_ids`; `remaining_assessments` equals the length of that list. The original D1 count/list mismatch is fixed; the completion gate still uses work items, reconciliation, and committed-row readback, not just the opportunity-ID list.

### 1.4 D1: identity visibility and required submission IDs

D1 is resolved. The original defect was that `assessment_status` could report `counts.remaining_assessments == 1` while `counts.remaining_assessment_opportunity_ids == []` when the remaining work was an unresolved provisional identity reconciliation, and `required_submission_ids` omitted `IDENTITY_RECONCILIATION` items. The implementation now includes unresolved provisional/work-item IDs in `remaining_assessment_opportunity_ids`, sets `remaining_assessments` to that list length, and includes `identity_reconciliation:<opportunity_id>` in `required_submission_ids` for unresolved identity work items. `remaining_work_items` continues to include every non-assessed item.

The commit7 regression `tests/test_commit7_d1_d2_offline.py::test_d1_multiple_unresolved_identities_remain_visible_and_block_completion` prepares a scope with one resolved opportunity and two unresolved identities, submits the resolved opportunity, and asserts the two provisional IDs are returned, the remaining count is 2, the required submission IDs are exactly the two `identity_reconciliation:<id>` entries, and finalization is rejected for unresolved identity reconciliation. The original strict xfail was removed and replaced by this passing test; no xfail remains in the D1/D2 regression set. The completion gate still uses work items, reconciliation, and committed-row readback; the ID list is reporting/accounting, not a substitute for the gate.

### 1.5 D2: missing company is assessable

D2 is resolved. The original defect was that `prepare` rejected a raw listing with a missing company with `INVALID_SCOPE` / `"raw listing is missing company"` instead of treating it as assessable. Current behavior: a missing company is assessable when the title, URL and identity evidence are resolvable; it can produce `SUITABLE`, `NOT_SUITABLE`, or `INSUFFICIENT_INFORMATION` with explicit `missing_information`. If the missing company contributes to an unresolved identity, the raw remains an `IDENTITY_RECONCILIATION` item rather than becoming `INVALID_SCOPE`. Missing title or a malformed raw listing remains invalid scope.

Commit7 covers the outcome/provenance matrix: missing company with a URL/title and sufficient evidence is suitable (with the company preserved empty on the raw and persisted opportunity); a final not-suitable/barrier remains terminal; incomplete identity is unresolved, not invalid; a shared-URL duplicate pair preserves provenance and accounting; in-memory and PostgreSQL parity is covered; and a final insufficient-information evaluation preserves the missing items. The old non-strict xfail was replaced or expanded by these passing commit7 tests; no xfail remains.

### 1.6 Scope revision visibility for a completed single-scope run

The completed four-opportunity run `jq-step2-20261224t131500z` has zero rows in `assessment_scope_revisions`. That is the current implementation's expected behavior for an original single scope: the table is an append-only continuation revision log written by `apply_scope_revision` for continuation scopes; the original prepared scope is stored in `run_reconciliations.metrics` (`scope_id`, raw/context fingerprints, unresolved/remaining counts) and the completion ledger. No completed assessment record was modified or recreated. If the roadmap requires a revision row for every original scope, that is a separate persistence enhancement; it is not applied to this completed run.

### 1.7 Closure work package 1 status

The table below records the 2026-12-26 assessment-closure verification snapshot. Its database/run/tool evidence is historical and does not state current local or production database readiness; the repository schema later advanced to `0010` for Resume Intelligence result persistence.

| Point | Status | Evidence |
|---|---|---|
| 1. Preserve disposable PostgreSQL 0009 and completed run | Verified complete | The disposable PostgreSQL 0009 database reports 9 migrations/max `0009`; run `jq-step2-20261224t131500z` is Completed, ledger COMPLETE, 4 declared/4 terminal, 1 preserved + 3 newly assessed, 10/10 work items assessed, 3 current finalized detailed finals, 1 protection. Read-only checks only; no assessment records changed in this package. |
| 2. D1 and D2 | Resolved and regression-tested | `tests/test_commit7_d1_d2_offline.py`: 10 passed. D1 now returns unresolved provisional IDs and `identity_reconciliation:<id>` required IDs; D2 treats missing company as assessable where identity can be resolved, while preserving unresolved/malformed handling. No D1/D2 xfail remains. |
| 3. Scope revision visibility | Explained; schema unchanged | Zero revision rows is expected for this original single-scope run: `apply_scope_revision` writes continuation snapshots only. Original scope ID and raw/context fingerprints are in reconciliation metrics and completion evidence. No backfill/repair performed. |
| 4. Discovery persistence, provenance, description quality, deduplication, identity | Tested offline/controlled; not re-discovered | Existing coverage: `test_commit5_dedup_provenance_offline.py::test_deduplication_provenance_and_ambiguous_identity_block_completion`, `test_assessment_scope_revision_offline.py::test_scope_raw_readback_returns_existing_rows_and_provenance_without_mutation`, `test_postgres_identity_no_url.py`, `tests/test_commit7_d1_d2_offline.py` missing-company and duplicate-provenance cases. No expanded discovery repeated. Live source discovery and new multi-source provenance were not exercised in this package. |
| 5. L1/L2/contextual assessment, historical protection, finalization, status reconciliation | Verified by existing tests and read-only completed-run readback | L1/L2 invariant tests `tests/test_commit5_l1_l2_offline.py`; completion/protection/recovery tests `tests/test_completion_authority_offline.py`, `tests/test_commit5_failure_recovery_offline.py`, and PostgreSQL integration history (18 passed on separate disposable 0008 DB). Run 131500 status/ledger/readback complete; no resubmission. |
| 6. Hermes plugin, 12 tools, DB config and CLI integration | Verified | `plugin.yaml` includes continuation in `provides_tools`; validate passes with private-core import warning; doctor: 12 tools/0 hooks. Database health identifies the existing disposable PostgreSQL target at schema 0009. CLI/plugin focused tests: 63 passed. |
| 7. Documentation | Reconciled in current references; historical snapshots labeled | README, assessment guide, status note, runner, Commit 5 defect report/matrix, Commit 6 traceability addendum and development rules updated. Historical counts remain where explicitly marked as historical; current status points to the closure addendum. |
| 8. Preserve unrelated work / no destructive actions | Verified | Existing dirty tree preserved; only the scoped code/test/docs paths were edited. No production migration, database reset/cleanup, staging, commit, push or gateway use. |



---

## 2. Canonical assessment outcomes and state distinctions

### 2.1 Terminal outcomes

Every canonical terminal assessment has exactly one of these outcomes:

1. **`SUITABLE`** — the opportunity is suitable for the candidate, supported by evidence, with no unresolved material missing information that would change the decision. The final evaluation must have a current finalized evaluation and a `RETAIN` screening decision.
2. **`NOT_SUITABLE`** — the opportunity is not suitable, supported by evidence. A valid L2 `EXCLUDE` produces this outcome with a configured exclusion rule ID, reason codes, and supporting evidence. A mandatory eligibility barrier or an evaluated disqualifying condition must also be evidenced. `NOT_SUITABLE` is not a default or a label-only outcome; it requires a reason and evidence.
3. **`INSUFFICIENT_INFORMATION`** — the assessment is terminal because the available information cannot support a suitable/not-suitable decision, with missing information and its significance explained. A valid L2 `DEFER` produces this outcome with a processing reason, evidence, and missing information (unless the DEFER is retryable, which the pipeline maps to a non-terminal state rather than a canonical terminal result). A final evaluation with `INSUFFICIENT_INFORMATION` must carry missing information and explain what is missing and why it matters.

The database constraints enforce the core shape: a terminal `ASSESSED` result must have an outcome, evidence, and an assessment timestamp; `INSUFFICIENT_INFORMATION` must have non-empty missing information. A non-terminal result must not have an outcome. This prevents a terminal row from being silently label-only.

### 2.2 Terminal versus pending, failed, blocked, and unresolved states

Assessment work-item states include `PENDING`, `IN_PROGRESS`, `ASSESSED`, `RESOLVED`, `PENDING_RESEARCH`, `RETRYABLE`, `FAILED`, `BLOCKED`, and `UNRESOLVED_IDENTITY`. Stages are `L2`, `PRELIMINARY`, `FINAL`, and `IDENTITY_RECONCILIATION`.

- `ASSESSED` is terminal for that work item and has a completion timestamp. For an L2 opportunity, it means the canonical opportunity-level result is terminal. For `PRELIMINARY`/`FINAL` on a retained opportunity, it means that detailed stage is complete; the opportunity is not complete until the final evaluation is current and finalized.
- `RESOLVED` is terminal for an identity reconciliation work item; it records closure with a valid reason and clears material unresolved identity. It does not by itself mean the opportunity has an assessment.
- `PENDING_RESEARCH` and `PENDING_RESEARCH`-style pending states, `PENDING`, `IN_PROGRESS`, and `RETRYABLE` are non-terminal. `FAILED` and `BLOCKED` are non-terminal failure states. `UNRESOLVED_IDENTITY` is non-terminal identity state.
- A run may be `Partial` with terminal work plus non-terminal work. `ReadyToFinalize` means no required work remains and reconciliation is clean, but finalization has not been authorized/executed. `Completed` means the finalization ledger and checkpoint exist and all gates passed.
- The run completion ledger is insert-only and has a single `run_id` primary key. A completed run is not reopened by writing a new ledger row. A conflicting completion is rejected by the finalization gate.
- `NeedsCorrection` is a submission response state, not a completed assessment. A structured correction request means the submitted output was invalid and Hermes must return a correction within the one-correction bound. `Failed` means an operation failed; it is not a terminal assessment outcome.

The distinction matters operationally: a `DEFER` can be terminal as `INSUFFICIENT_INFORMATION` only when the L2/processing rules make it terminal; a retryable DEFER is not canonical terminal and must not be counted as a completed assessment. A `NOT_EVALUATED` L1/L2 is a failure/unresolved state, not `NOT_SUITABLE`. A blocked URL or missing mandatory evidence is not a negative result and must be recorded as blocked/unknown or insufficient information with the reason, not silently converted to a terminal negative.

### 2.3 Evidence and retry requirements

- L2 `EXCLUDE`: configured exclusion rule ID, non-empty reason codes (excluding prohibited reason codes), supporting evidence, not retryable, and not review-only. If any of these are missing or the output is review-required/retryable, the derivation maps it to `NOT_EVALUATED`, not `EXCLUDE`.
- L2 `DEFER`: processing reason and evidence; missing information unless the DEFER is explicitly retryable. A retryable DEFER is a non-terminal retry state. A non-retryable DEFER with missing information is terminal `INSUFFICIENT_INFORMATION`. A DEFER missing required fields or marked review-required maps to `NOT_EVALUATED`.
- L2 `NOT_EVALUATED`: requires a processing reason; it is a failure/unresolved state, not a terminal exclusion.
- Detailed final evaluation for `RETAIN`: a current `FINAL` evaluation with `finalization_status = FINALIZED`; preliminary and final work items must both be `ASSESSED`. The final evaluation must carry the final recommendation/suitability, evidence, reason codes, and any missing information. The preliminary may be reused from prior work in the same run; a new final supersedes the prior final within the same scope/candidate/policy. Historical superseded evaluations remain for audit; only the current final is authoritative.
- Retry/correction: submissions use a logical call ID and an attempt ledger. A valid submission for a logical call is idempotent; a repeated valid submission with the same logical call is reused. An invalid first attempt is `INVALID_OUTPUT`; a correction attempt (`correction_attempt=1`) may produce attempt 2. A corrected submission that is still invalid exhausts the correction (`CORRECTION_EXHAUSTED`); another correction is rejected (`CORRECTION_ALREADY_USED`). There is no unlimited retry loop. Transport failures/timeouts/429s are not corrected; they remain explicit retry/deferred states. Uncertain external operations require explicit reconciliation, not an automatic blind retry.

---

## 3. L1/L2 semantics

### 3.1 Pipeline shape

Discovery -> normalization/identity -> L1 validation -> L2 contextual screening -> for `RETAIN`, detailed final evaluation (research/verification and final Hermes evaluation) -> canonical terminal result and work items.

### 3.2 L1 is validation, not a terminal exclusion mechanism

L1 evaluates configured hard rules and validates required inputs. It is not a place where an opportunity is silently declared not suitable.

- If no hard rules are configured, L1 returns `PASSED` with evidence `no_configured_hard_rules`.
- If all inputs are present and no hard rule matches, L1 returns `PASSED`.
- If a hard rule matches, L1 returns `PASSED` with evidence that the rule matched, including the rule ID/field/operator/expected value and reason summary. That match is **evidence for L2**, not a terminal decision. L2 must still evaluate the actual opportunity.
- If a required input is missing or a rule cannot be evaluated, L1 returns `NOT_EVALUATED` with a processing reason such as `missing_rule_input:<rule_id>`. Missing inputs never produce a hard exclusion. The pipeline does not run L2 when L1 is not `PASSED`; the final decision is `NOT_EVALUATED` with `L1_NOT_EVALUATED_NO_L2` (or the legacy hard-exclusion review rule if historical data contains `HARD_EXCLUDED` without L2).
- A legacy `HARD_EXCLUDED` result without L2 is a review marker, not a terminal decision. `derive_final_decision` maps it to `NOT_EVALUATED` with `L1_HARD_EXCLUDED_REVIEW_REQUIRED` / `LEGACY_L1_HARD_EXCLUDED_REVIEW_REQUIRED`. It must not be reported as an L2-based exclusion or silently dropped.
- L1 `NOT_EVALUATED` is a failure/unresolved state. It blocks completion until the input is supplied or the identity/context is resolved; it is not a valid terminal `NOT_SUITABLE`.

Commit 5's L1/L2 test uses a legacy hard rule that matches the title but still requires L2; the L2 exclusion produces `NOT_SUITABLE`. This demonstrates that L1 hard-rule evidence does not bypass contextual screening.

### 3.3 L2 contextual screening and EXCLUDE/DEFER

L2 is the contextual screening stage. Its outcomes are `RETAIN`, `EXCLUDE`, `DEFER`, and `NOT_EVALUATED`.

- `RETAIN`: the opportunity proceeds to detailed final evaluation. It is not itself the final suitability outcome; the final evaluation and final screening decision determine `SUITABLE` or another terminal result.
- `EXCLUDE`: the opportunity is excluded under a configured rule with conclusive evidence. It maps to terminal `NOT_SUITABLE`. EXCLUDE cannot be retryable or review-only; it requires an exclusion rule ID, reason codes, and evidence.
- `DEFER`: the opportunity cannot be decided now. It may be terminal `INSUFFICIENT_INFORMATION` when non-retryable with missing information, or a retryable non-terminal state when `retryable` is true. The final decision derivation distinguishes `DEFER` from `NOT_EVALUATED`: a valid non-retryable DEFER with missing information maps to `DEFER`; a retryable DEFER, review-required DEFER, missing processing reason, or missing evidence maps to `NOT_EVALUATED`.
- `NOT_EVALUATED`: processing failed or context is insufficient; requires a processing reason. It is not a terminal exclusion and blocks completion.

The final decision derivation (`derive_final_decision`) is the single mapping from L1/L2 to the current screening decision. It applies the validity conditions above. The assessment workflow then creates canonical results for valid `EXCLUDE`/`DEFER` and requires detailed final evaluations for `RETAIN`.

### 3.4 Detailed final evaluation for retained opportunities

For `RETAIN`, the pipeline performs/reuses a preliminary evaluation and then a final evaluation. The final evaluation must be `FINALIZED`. The finalize gate requires both `PRELIMINARY` and `FINAL` work items for the opportunity to be `ASSESSED` when the current final decision is `RETAIN`; missing or non-assessed detailed stages block completion. The final evaluation carries the authoritative recommendation, suitability, confidence, evidence, reason codes, mandatory-barrier status, and missing information. Preliminary results may be superseded; only the current final is authoritative. A final evaluation that is not `FINALIZED` is invalid; a preliminary is not a substitute for a final.

The final evaluation must include mandatory/triggered research/verification as required by policy. If mandatory evidence is blocked or unavailable, the final may be `INSUFFICIENT_INFORMATION`/Further Review with blocked/unknown recorded; that is not a bypass and not a silent `NOT_SUITABLE`. Optional omissions are recorded as limitations, while mandatory completeness remains a completion gate.

### 3.5 Work-item shape

For each unique scope opportunity:

- One `L2` work item. It is `ASSESSED` when a valid L2 outcome yields a canonical terminal result (EXCLUDE/DEFER) or when the opportunity is `RETAIN` and proceeds. A `RETAIN` L2 item is assessed, but the opportunity is not complete until preliminary/final are assessed.
- For `RETAIN`, one `PRELIMINARY` and one `FINAL` work item. They must be `ASSESSED`; the final must be current and finalized.
- For a valid L2 `EXCLUDE` or terminal `DEFER`, the L2 item is `ASSESSED` and the opportunity is terminal; no preliminary/final work is required.
- For unresolved identity, an `IDENTITY_RECONCILIATION` work item with the raw listing IDs and candidate opportunity IDs. It is not an L2 item and does not create an L2 assessment for the ambiguous raw.
- Historical protected opportunities have their L2 work item `ASSESSED` by the pre-scope result and a `run_protections` row; they do not create new L2 ledger calls or new detailed evaluations in the new scope.

The work-item table constraints enforce valid stages/statuses and that `ASSESSED`/`RESOLVED` have completion timestamps. `RESOLVED` was added by migration 0007 for identity closure; it does not imply an opportunity assessment.

---

## 4. Completion semantics and the authorized finalization path

### 4.1 Finalization is the only authorized completion path

`assessment.finalize` / `jobquest_finalize_assessment` is the only operation that writes the run completion ledger and marks the run checkpoint `Completed`. `assessment.status` is read-only and cannot finalize or claim completion. `prepare`/`submit` after a finalized completion return the current status with `idempotent_replay: true` and do not create new work or a second ledger row. Reporting/synchronization operations cannot promote an assessment scope to Completed: `scripts/jobquest_sheets.build_run_row` forces a scoped run row to `Partial` even if the caller claims `Completed`; tests `test_only_finalize_completes_and_status_dimensions_remain_independent`, `test_reporting_sync_cannot_mark_assessment_scope_completed`, and `test_reporting_row_builder_cannot_promote_assessment_scope` cover this. A clean Sheets sync is not completion.

`ReadyToFinalize` means the scope has no required work remaining and reconciliation is clean, but finalization has not been authorized/executed. It is not `Completed`. `Partial` means work remains or reconciliation is incomplete. A run can be `ReadyToFinalize` only after all terminal/unresolved/duplicate/invalid conditions are satisfied; it still requires the finalize gate.

### 4.2 Deterministic completion gates

Finalization performs a deterministic gate before writing the completion ledger. The gate checks, among other things:

1. A prepared reconciliation exists; `scope_id` matches if supplied; the scope creation timestamp is valid; declared opportunity IDs are unique; raw provenance covers the original batch exactly with unique raw IDs; there are no invalid raw listings and no negative duplicate counts.
2. Every declared scope opportunity has a current terminal canonical result, or is explicitly protected by a valid pre-scope protection row. A pre-scope terminal result without protection is a failure. A protection must reference the exact current assessment ID, be non-empty, and be assessed before the scope creation timestamp; conflicting/invalid protections fail.
3. Work-item provenance is in scope and consistent: no out-of-scope raw IDs; linked raws map to the work item's opportunity; unresolved identity items reference ambiguous/unidentified raws and are not resolved against a different opportunity; duplicate/expected duplicate counts reconcile.
4. Every non-protected scope opportunity has an `L2` work item in `ASSESSED` status. Every `RETAIN` decision has `PRELIMINARY` and `FINAL` work items in `ASSESSED` status. No `FAILED`, `BLOCKED`, pending/retryable required work, unresolved identity work, or invalid raw/duplicate-non-job/invalid count remains.
5. Terminal outcomes are limited to `SUITABLE`, `NOT_SUITABLE`, and `INSUFFICIENT_INFORMATION`; counts reconcile: the gate requires `declared_unique_count` to equal terminal assessments plus explicitly accounted unresolved identity work, `preserved_count == protected_ids`, `newly_assessed_count == terminal_count - preserved_count`, and `terminal_assessed_count == terminal_count`. Because unresolved work must be zero to pass, the completion ledger's own constraints require `preserved + newly_assessed == terminal == declared`, zero pending/failed/blocked/unresolved/duplicate-non-job/invalid, and `assessment_status = COMPLETE`.
6. The ledger is written insert-only with the authoritative reconciliation snapshot and the supplied/independent dimensions. The reconciliation is marked `COMPLETE`, its counts are zeroed for pending/failed/blocked/unresolved, and the checkpoint is updated to `Completed` with the completion ledger ID.
7. Committed-row readback: after commit, the implementation re-reads the completion ledger, canonical results for every opportunity, the reconciliation counts, protection rows, scope metrics/raw IDs/opportunity IDs, and the checkpoint. Any missing, conflicting, duplicated, or unreadable committed row fails with `COMMITTED_READBACK_FAILED`; the run is not marked complete. This is the committed-row readback requirement: a write that cannot be read back consistently is not completion.
8. The final response includes the counts, ledger, dimensions, protected/new/terminal opportunity lists in ledger metrics, and `status: Completed` only after readback succeeds.

If any gate fails, finalize returns `ok: false`, `status: Partial`, `COMPLETION_REJECTED`, and the specific failure list. It does not write a completion ledger. A failed finalization is not a completed run; it is a partial run with the reason recorded in the response/reconciliation.

### 4.3 Why a run cannot be Completed while unresolved assessment work remains

The completion ledger's schema constraints and the finalize gate both require zero pending/failed/blocked/unresolved/duplicate-non-job/invalid work and `preserved + newly_assessed == terminal == declared`. The finalize gate also checks every work item and every scope opportunity. Therefore a run with unresolved assessment work cannot satisfy the gate, and no other code path writes the completion ledger/checkpoint `Completed`. The only way to reach `Completed` is to resolve the work or protect a valid pre-scope historical result, then pass the same gate. A `PARTIAL` run is not a completed assessment, and a clean reporting sync cannot change that.

### 4.4 Partial, failed, and completed run semantics

- `Partial`: scope prepared and/or some work submitted; required work or reconciliation remains; finalization not completed. Partial may have terminal assessments plus pending/failed/blocked/unresolved work. It is safe to inspect and resume; it must not be reported as complete.
- `NeedsCorrection`: a submission was rejected with a structured correction request. The correction bound is 1; Hermes must return a corrected submission. This is not a completed assessment and not necessarily a run failure; it is a retry/correction state.
- `Failed`: an operation failed (for example, invalid submission without correction, persistence/readback failure, or a terminal failure state). It is not a terminal assessment outcome. Retry rules depend on the failure type; invalid output has the one-correction bound, while transport/uncertainty failures require explicit reconciliation/retry logic.
- `ReadyToFinalize`: no required work remains and reconciliation is clean, but finalization has not been authorized/executed.
- `Completed`: finalization ledger and checkpoint exist, all gates and committed-row readbacks pass, and the run is not reopened by a new ledger row. `Completed` is an assessment-scope completion, not a promise that research/verification/enrichment/reporting/synchronization dimensions are complete; those dimensions are recorded separately and default to `NOT_RECORDED` unless supplied.
- A scoped Run History row must remain `Partial` when the assessment scope is not complete, even if the reporting row is built with `run_status: Completed`; the builder forces this. An unscoped clean run may still be `Completed` for the pipeline/reporting run, but that is a different scope and is not an assessment-scope completion.

### 4.5 Idempotency and replay

- Prepare/submit after a finalized completion: `_has_finalized_completion` checks the completion ledger and checkpoint together; if both are present, the operation returns the current assessment status with `idempotent_replay: true` and does not re-run the pipeline or create new work.
- Finalize replays: the ledger primary key and insert-only design prevent a duplicate completion ledger row; the gate recomputes and, if the state is already complete, the reconciliation/ledger/checkpoint remain consistent. A conflicting completion (different counts/scope/dimensions that cannot satisfy the gate) is rejected rather than overwritten.
- Submission attempts: logical call IDs and attempt numbers provide idempotency. A valid submission for a logical call is reused; a duplicate valid submission is rejected as `DUPLICATE_SUBMISSION`; invalid first attempt -> correction attempt 1; correction still invalid -> `CORRECTION_EXHAUSTED`; another correction -> `CORRECTION_ALREADY_USED`. The one-correction bound is enforced in the pipeline/ledger.
- Prepared-scope reuse: submit/prepare validate the saved scope ID, raw-batch fingerprint, context fingerprint, and raw count. A changed raw batch or context is `SCOPE_MISMATCH`; submitting before preparation is `SCOPE_NOT_PREPARED`; a missing/unknown run is `SCOPE_NOT_FOUND`. These errors are explicit, not silent scope reductions.
- Readback is part of completion: after commit, the ledger, canonical results, reconciliation, protections, scope metrics, and checkpoint are re-read. If any readback fails, the run is not completed. This prevents a “write returned success but the committed rows are inconsistent” outcome.

### 4.6 Database and migration prerequisites

PostgreSQL is the operational persistence layer. The current repository schema head is migration `0010`; migration `0008` added the append-only completion ledger, `0009` added append-only assessment scope revision/history and active-head tables, and `0010` added append-only Resume Intelligence result persistence/readback. The assessment work-item/result tables are added by `0005`, L2 DEFER evidence/L1 review columns by `0006`, and provenance/scope/identity reconciliation columns by `0007`. A completed original single-scope run may have no `assessment_scope_revisions` rows: the original scope is retained in reconciliation metrics and the completion ledger; the revision tables record continuation scope revisions.

Operational prerequisites:

- A disposable PostgreSQL instance with migrations `0001`–`0010` applied and `migrate --check` reporting current schema/checksums.
- A least-privilege application role with the required DML/sequence/trigger privileges for the assessment tables, but no superuser/bypass-RLS. The repository does not require an administrator connection.
- A run checkpoint repository that can persist/read the prepared run checkpoint and finalization marker.
- A run reconciliation/protection/completion ledger repository backed by PostgreSQL for operational use; JSON repositories are explicit offline/test mode, not the operational default.
- A stable `JOBQUEST_DATA_DIR`/data directory for JSON offline mode, and explicit persistence selection. Do not mix JSON and PostgreSQL for the same run.
- Backups before migrations or recovery; test restores into a disposable database; follow the approved recovery plan. Migration processes do not take the pipeline advisory lock; the runner takes one when it owns the connection. Never run two migration processes concurrently. Each migration runs in one transaction; a failed migration rolls back SQL and its `schema_migrations` record. `--check` verifies versions/checksums and reports missing/changed/extra versions; `--dry-run` only prints pending work.
- The production snapshot recorded in the historical status material is at `0004`. The current repository head is `0010`. Applying `0005`–`0010` is a production migration requiring separate approval, backup, and verification. This guide does not apply migrations or assume production is current.

---

## 5. Historical 1,138-opportunity population: 30 protected + 1,108 new

### 5.1 What the procedure covers

The historical procedure is designed for a scope containing 1,138 URL-unique records (1,138 unique opportunities in the no-duplicate synthetic fixture):

- 30 protected historical assessments: valid terminal assessments created before the new scope's `scope_created_at`.
- 1,108 opportunities requiring new assessment: not protected, not terminal in the new scope, and requiring L2/final work as applicable.

30 + 1,108 = 1,138. In the synthetic replay fixture, the scope contains 1,138 URL-unique records; because there are no duplicate raws or unresolved identities, the raw count is also 1,138. The unique opportunity IDs, work items, and declared unique count are 1,138. The 30 protected IDs remain their original assessment IDs/outcomes/timestamps; the 1,108 new IDs require new work. After protecting the 30, the status shows 30 preserved/terminal and 1,108 remaining work items; after submitting and finalizing the new batch, the ledger shows 30 preserved, 1,108 newly assessed, and 1,138 terminal.

This is a synthetic replay/operational contract, not a verified historical export. The plan's `1,138` legacy unique listings is a separate historical design reference and is not asserted to equal this fixture. The 30 Tracker data rows are a separate reporting population and are not the same as the 30 protected historical assessments. No historical ingestion, rediscovery, or production historical processing was authorized or performed for Commit 6.

### 5.2 Historical matching and protection rules

1. **Pre-scope terminal only**: a historical record must have a current terminal canonical assessment with `assessed_at` strictly before the new scope's `scope_created_at`. A pre-scope result that is not terminal, has an invalid timestamp, or is not the current assessment ID cannot be protected.
2. **Exact assessment ID**: the protection selection must include the opportunity ID, the exact current `assessment_id`, and a non-empty reason. A protection referencing a different/old/superseded assessment ID is rejected. The protection row is keyed by `(run_id, opportunity_id)` and stores the assessment ID/reason/creation time.
3. **Explicit protection**: historical results are not protected implicitly. The operator must call `assessment.protect` / `jobquest_protect_historical_assessments` with the intended historical assessments before finalization. Finalization rejects a pre-scope terminal result that is not explicitly protected.
4. **No reassessment/rediscovery**: protected opportunities are not re-submitted for new L2 work, are not re-evaluated with new detailed evaluations, and must not generate new L2 ledger calls in the new scope. Their L2 work item is `ASSESSED` by the pre-scope result; the new scope's work-item list includes them as protected/assessed, but the ledger has no new L2 entries for their protected logical call IDs. The 30 + 1,108 preparation/protection test asserts zero protected-scope L2 ledger entries before submission and zero new entries; the 30 + 5 workflow verifies five new entries after submission; the opt-in full 1,108 test (not executed) asserts 1,108 new entries and zero protected entries.
5. **Identity safety**: historical matching must use exact Job ID, canonical URL, or source posting ID where available; fuzzy title/company/location matches are review flags, not automatic merges. An ambiguous/unidentified historical raw remains an identity reconciliation item and blocks completion; it must not be silently assigned to a protected or new opportunity. The dedup fixture demonstrates the ambiguous case and the requirement to keep it explicit.
6. **Counts**: protected historical assessments are valid assessments but are not “newly assessed.” The reconciliation keeps `preserved_count`, `newly_assessed_count`, and `terminal_assessed_count` separate. The completion ledger requires `preserved + newly_assessed == terminal == declared`. A protected result must not be counted as a new L2 submission or as evidence that the 1,108 new work is complete.
7. **Finalization**: after protecting all intended pre-scope terminals, the remaining 1,108 work must be submitted/resolved; finalization then passes only if the new work is complete, the protected IDs match their exact assessment IDs, and the reconciliation/readback pass. If any pre-scope terminal is unprotected, finalization is rejected; if any new work remains, finalization is rejected. A `Partial` run with 30 protected and 1,108 pending is normal and is not completion.

### 5.3 Dedup views and the population arithmetic

The 1,138 is a URL-unique record/unique-opportunity population, not a raw-record count. The synthetic historical scope has 1,138 URL-unique records; because the fixture has no duplicate raws or unresolved identities, it also has 1,138 raw records. In general, the raw count may exceed the URL-unique count, so the two must be reported separately. In the deduplication fixture, 4 raw records produce 2 unique opportunities, 1 duplicate raw, and 1 unresolved identity; the work-item count is 3 (2 L2 + 1 identity), not 4. This is why the raw count, URL-unique count, unresolved identity count, duplicate/non-job/invalid count, declared unique count, terminal count, and remaining count must be reported separately. A raw count of 1,138 does not by itself prove 1,138 unique opportunities; identity resolution and dedup provenance are the authority.

The 1,108 preparation test (`test_historical_30_plus_1108_protects_existing_and_scopes_new_work`) prepares the 1,138 scope, protects the 30, and asserts 1,138 work items, 30 terminal/preserved, 1,108 remaining/pending, no protected L2 ledger calls, and no false completion. The 30 + 5 test (`test_historical_30_plus_5_protects_and_finalizes_new_batch`) submits five new synthetic L2 exclusions and finalizes a 30 + 5 scope, verifying protected/new counts and ledger metrics. The opt-in full 1,108 test (`test_historical_30_plus_1108_full_completion_opt_in`) submits all 1,108 new IDs with synthetic L2 `EXCLUDE` payloads in batches of 100 and finalizes; it is skipped by default (`COMMIT5_FULL_1108 != 1`) and has not been executed. Its synthetic payloads are not a live model evaluation or real historical assessment.

### 5.4 Operational procedure for the historical scope

1. Prepare a new run with the complete raw batch (historical raws + new raws) and the full candidate/preferences/manifest context. Do not split the raw batch into a smaller “historical only” scope if the intended population includes both; use one run/scope so reconciliation covers the full population.
2. Submit historical assessments only if they are not already terminal/protected. For existing historical results, do not resubmit them; use `protect` with their exact assessment IDs/reasons after they are identified as pre-scope terminals.
3. Protect the 30 historical assessments with exact assessment IDs and reasons. Verify the protection response: 30 protected, 0 newly assessed, 30 terminal, 1,108 remaining work items.
4. Submit the 1,108 new work in safe batches (for example, 100 per batch) with the complete original raw batch and context. Each batch must be in scope; the workflow returns remaining work and `ReadyToFinalize` only when all 1,108 are terminal. Do not finalize with remaining work.
5. Inspect status: 30 preserved, 1,108 newly assessed, 1,138 terminal, 0 remaining work/assessments, no failed/blocked/unresolved/invalid counts, and the expected outcome distribution. Then call finalize. Verify the response: 30 preserved, 1,108 newly assessed, 1,138 terminal, ledger metrics with protected/new ID lists disjoint and complete, and checkpoint/ledger readback.
6. If finalization is rejected, inspect the failure list and work items; resolve the specific missing/invalid/unresolved item or protection conflict, then retry finalize. Do not treat a rejection as completion or force a ledger row.
7. For a partial interruption, inspect status and work items; resubmit only the missing/retryable work with the complete scope/context; repair failed/blocked items through the supported retry/reconciliation path; then finalize. Do not re-protect historical IDs with different assessment IDs, and do not rediscover protected records.

Safe batching: batching is a submission transport limit, not a scope cap. The full raw batch/context must be present in every prepare/submit. A batch of 100 submissions is fine for 1,138 opportunities; omitting raws or opportunities is a scope mismatch or leaves work partial. Checkpoint/resume: prepare/submit/finalize persist incrementally; status is the read-only inspection. If a process is interrupted after a commit, use status to identify remaining work and resubmit only what is needed; the ledger/checkpoint/idempotency guards prevent duplicate completion or duplicate L2 calls. If a process is interrupted before a commit, the operation may need to be retried from the last durable checkpoint; submission attempt scoping and the correction bound still apply.

### 5.5 Full 1,108 submission test status

The full 1,108 submission/completion test is opt-in and has not been executed. It uses synthetic L2 `EXCLUDE` submissions for all 1,108 new IDs, not live model outputs or real historical data. The default validation includes the 1,108 preparation/protection test and the 30 + 5 workflow/completion test. The opt-in command is:

```bash
COMMIT5_FULL_1108=1 pytest -q tests/test_commit5_invariant_offline.py::test_historical_30_plus_1108_full_completion_opt_in
```

It takes roughly 10 minutes and exercises 1,108 submission batches plus finalization. It must not be run without separate authorization. Until it is executed, the full 1,108 completion path is covered by preparation/protection and the smaller 30 + 5 workflow, not by a full 1,108 submission run.

---

## 6. Operational execution and recovery

### 6.1 Preparation, submission, finalization, and status inspection

Use the CLI operations or the corresponding Hermes plugin tools. The stable JSON CLI envelope is `version`, optional `request_id`, `operation`, and `payload`; the response is `version`, optional `request_id`, `ok`, and `result` (or `error`). The assessment operations are:

| Operation | Required payload | Purpose | Writes? |
|---|---|---|---|
| `assessment.prepare` | `run_id`, `raw_listings` (non-empty), `candidate`, `preferences`, `manifest`; optional `candidate_id`, `policy_id`, `l1_rules`, `research`, `verification_attempts`, `optional_verification_opportunities` | Persist the complete raw/opportunity/L1 state and return deterministic work items/scope | Yes (preparation) |
| `assessment.submit` | Same full context and `raw_listings`, plus non-empty `submissions` with `opportunity_id`, `l2`, optional `preliminary`/`final`, `correction_attempt` | Validate/persist Hermes-generated assessments for in-scope opportunities; return work/remaining | Yes (submission/work items) |
| `assessment.status` | `run_id`; optional `scope_id` | Read-only durable scope/work-item/canonical-result status | No |
| `assessment.protect` | `run_id`, non-empty `assessments` with `opportunity_id`, `assessment_id`, `reason` | Explicitly protect valid pre-scope terminal assessments | Yes (protection rows/reconciliation) |
| `assessment.finalize` | `run_id`; optional `scope_id`, `run_summary`, `dimensions` | Run the deterministic completion gate and, only if it passes, write the completion ledger/checkpoint | Yes only on success |

The plugin tool names map directly: `jobquest_prepare_assessment`, `jobquest_submit_assessment`, `jobquest_assessment_status`, `jobquest_protect_historical_assessments`, and `jobquest_finalize_assessment`. Plugin prepare/submit validate the full required context before invoking the CLI; status/protect/finalize require `run_id` (protect also requires a non-empty assessments array). The plugin never calls a model or provider.

A minimal valid prepare shape (synthetic, no live data) is:

```json
{
  "run_id": "doc-minimal",
  "raw_listings": [
    {
      "source_id": "jooble",
      "source_job_id": "doc-001",
      "job_url": "https://example.com/jobs/doc-001",
      "canonical_url": "https://example.com/jobs/doc-001",
      "job_title": "Engineer",
      "company": "Example Co",
      "location": "Remote",
      "description": "Python FastAPI PostgreSQL",
      "employment_type": "Full-time",
      "technical_alignment": "Strong",
      "experience_eligibility": "Strong",
      "experience_flexibility": "Confirmed Flexible",
      "employer_attribution": "Direct employer",
      "confidence": "High",
      "retrieved_at": "2026-12-18T00:00:00Z"
    }
  ],
  "candidate": {"schema_version": 1},
  "preferences": {},
  "manifest": "references/manifest.yaml"
}
```

The submit shape includes the same full context plus `submissions`; each submission needs an in-scope `opportunity_id`, an `l2` object, and `correction_attempt` (0 or 1). For a retained opportunity, include `preliminary` and `final` evaluation objects; for a terminal L2 EXCLUDE/DEFER, `preliminary`/`final` may be null. The CLI/plugin reject missing full context before dispatching; a partial raw batch or out-of-scope opportunity is rejected.

`assessment.status` returns the run status (`Partial`, `ReadyToFinalize`, or `Completed`), scope/raw/opportunity IDs, counts, terminal outcomes, work items, `required_submission_ids`, dimensions, reconciliation status, and `idempotent_replay` when replaying a completed run. `remaining_assessments`, `remaining_assessment_opportunity_ids`, and `required_submission_ids` include unresolved identity IDs (`identity_reconciliation:<id>`). Use `remaining_work_items`, `unresolved_identity_work_items`, and `work_items` together, not only the ID list, for operational decisions.

### 6.2 Safe batching and checkpoint/resume

- Prepare once with the complete scope. Submit in batches only for transport; each submit still includes the full raw batch/context and only in-scope submissions. A batch that omits scope opportunities leaves them pending; it is not a smaller scope.
- Batches should be sized to the client/model/provider limits and to the one-correction/attempt ledger. A batch of 100 is used by the opt-in 1,108 test. Avoid duplicate submissions for the same logical call; repeated valid submissions are idempotent/rejected, and corrections are bounded.
- Persist/observe after each batch: `assessment.status` or the submit response. If the process is interrupted, use status to find remaining work and the specific `required_submission_ids`. Resume by resubmitting missing work with the complete scope/context, not by creating a new run/scope (unless the existing scope is invalid and a new, explicitly authorized run is required).
- Failed/blocked/retryable work: inspect `last_error`/`blocked_reason`, attempt counts, and ledger states. Invalid output uses the one-correction path; transport/uncertain outcomes require reconciliation/retry logic; permanent failures must be resolved or explicitly recorded before completion. Do not force a terminal result to bypass a failure.
- Completion finalization is the last step and is idempotent. If finalization is interrupted after writing the ledger/checkpoint, rerunning finalize should observe the committed ledger/checkpoint and not create a duplicate; if the write is not committed/readable, the gate fails closed. If finalization is interrupted before commit, rerun after the underlying work is still complete.
- Do not run two workflow processes for the same run ID concurrently; the PostgreSQL runner takes a session advisory lock when it owns the connection. Migration processes do not take the lock. Offline JSON mode has its own file locking/state semantics; do not run two processes on the same JSON data directory concurrently.

### 6.3 Partial, failed, and completed semantics

See §4.4. In operational terms:

- Inspect `status` before and after every batch; distinguish `Partial`, `ReadyToFinalize`, and `Completed`.
- A `ReadyToFinalize` status is a green light for finalize, not a completion claim.
- A `Partial` status with terminal work is normal during a historical 30 + 1,108 run after protection (30 preserved, 1,108 pending).
- A `NeedsCorrection` submission response requires a correction within the bound; a `Failed` response requires diagnosis/retry according to the error code; neither is `Completed`.
- A `Completed` response requires the ledger/checkpoint/readback evidence. Do not infer completion from a count, a sync success, or a stale status.

### 6.4 Database/migration operations

Use the migration runner with the protected application role/settings, not an administrator connection or `SET ROLE`. Check before/after:

```bash
uv run --locked python -m scripts.migrate --check
uv run --locked python -m scripts.migrate --dry-run
```

Apply only after backup/approval:

```bash
uv run --locked python -m scripts.migrate
```

The current repository head is `0010`; migrations `0005`–`0010` add assessment work items/results, L2 DEFER evidence/L1 review, scope/provenance/identity reconciliation, the completion ledger, append-only scope revision/history tables, and Resume Intelligence result persistence/readback. Migrations `0002`–`0010` have no down files; `0001` has a destructive down file that drops schema objects and is not routine. `--downgrade` requires a matching `<version>_down.sql`, is destructive, and is unavailable for versions without one. Prefer forward fixes/approved restores. The production snapshot recorded in the historical status material is at `0004`; applying `0005`–`0010` requires separate approval, backup, and verification.

Connectivity/schema check example (read-only; uses the application role and pgpass):

```bash
uv run --locked python - <<'PY'
from scripts.jobquest_db import assert_schema_version, close, connect, health_check

connection = connect()
try:
    schema_version = assert_schema_version(connection)
    result = health_check(connection)
    print({"schema_version": schema_version, **result})
finally:
    close(connection)
PY
```

Expected when the database is current: `schema_version: "0010"`, `schema_migrations: true`, and a healthy `ok: true` result. If it reports an older version, apply the approved migrations before treating the installation as operational. The check does not exercise repository/ledger writes or a full pipeline.

---

## 7. Independent status dimensions and reporting

### 7.1 Independent dimensions

The assessment completion ledger can record six dimensions independently:

- `assessment`: `COMPLETE` when the assessment scope is complete; otherwise `READY_TO_FINALIZE`/`IN_PROGRESS`/`NOT_RECORDED` depending on status.
- `research`: separate mandatory/triggered research state.
- `url_verification`: separate URL/source verification state.
- `enrichment`: separate enrichment state.
- `reporting`: Sheets/reporting state.
- `synchronization`: external synchronization state.

The assessment finalize gate defaults `assessment` to `COMPLETE` and the other five to `NOT_RECORDED` unless the caller supplies dimensions. It does not compute those dimensions or assume they are complete. A clean Sheets sync, a completed Run History row, or a successful report is not assessment completion. The `test_only_finalize_completes_and_status_dimensions_remain_independent` test asserts exactly this: after finalize, `assessment` is `COMPLETE` while research/URL verification/enrichment/reporting/synchronization remain `NOT_RECORDED`. The report/status dimensions remain independent, and a reporting operation cannot promote an assessment scope.

The full workflow completion is a higher-level construct: it requires the assessment scope plus whatever research/verification/enrichment/reporting/synchronization state the workflow requires. A clean Sheets sync is not workflow completion. The status ledger is authoritative for assessment completion; reporting is a separate report.

### 7.2 PostgreSQL as the operational persistence layer

PostgreSQL is authoritative for operational persistence. The runtime uses `PostgresOpportunityRepository`, `PostgresRunCheckpointRepository`, and `PostgresLLMCallLedger` with one owned connection; missing database configuration fails closed. JSON/in-memory repositories and `JsonLLMCallLedger` are explicit offline/test mode under `JOBQUEST_PERSISTENCE=json` and a stable `JOBQUEST_DATA_DIR`; they are not the operational default. The assessment repository persists work items, canonical results (with supersession/current flags), protections, reconciliations, and the append-only completion ledger. The ledger/checkpoint/protection/reconciliation rows are read back after finalization. Historical assessment-package verification used a disposable database at schema `0009`; current repository head is `0010`, with migration `0010` adding Resume Intelligence result persistence/readback. An original single-scope assessment run may have zero `assessment_scope_revisions` rows; its original scope/fingerprints are recorded in reconciliation metrics and the ledger. The production snapshot is historical `0004`; applying `0005`–`0010` is a separate production migration.

### 7.3 Google Sheets base Tracker 22 / Run History 20 compatibility

The external tracker remains compatible with the base Google Sheets schemas: `Tracker` 22 columns and `Run History` 20 columns. The implementation also supports additive v2 32/24 schemas for new or explicitly approved workbooks; v2 adds authoritative screening/recommendation/evaluation fields and Run History columns 23–24 (`Screening Counts`, `Recommendation Counts`). Base columns 1–22/1–20 are preserved; v2 is additive, not a replacement of the base workbook without approval. The optional Gmail attachment projects pipeline v2 rows into the base 22-column Tracker schema; v2 assessment fields remain pipeline-internal.

A scoped Run History row is forced to `Partial` when the report claims an assessment scope is not complete; `build_run_row` with `assessment_scope: True` and `run_status: Completed` produces `Partial`. An unscoped clean run may be `Completed` for the pipeline/reporting run. This prevents a reporting/synchronization row from promoting an incomplete assessment scope. The Commit 5 test `test_base_tracker_is_22_columns_and_run_history_is_20` verifies the base widths and the scoped-row force; the v2 headers/widths are covered by reporting tests. See the skill's `references/reporting.md` for the full schema/field-ownership/sentinel rules; the historical status matrix is a superseded snapshot retained locally, not part of this publication.

### 7.4 Gmail safeguards and operational boundaries

Gmail is disabled by default and is on-demand only. It is never automatic, scheduled, background-driven, or a routine run output. The Approval 5 safeguards include:

- Separate project-owned Gmail client/token, no Sheets-token/global-Hermes fallback.
- Required `gmail.send` + `gmail.readonly` scopes; missing scopes/credentials fail closed.
- Pinned sender identity and a single approved recipient via `JOBQUEST_GMAIL_APPROVED_RECIPIENT`; missing/invalid recipient fails closed; no aliases/CC/BCC/additional recipients.
- Maximum 3 live pilot attempts and 3 confirmed/reconciled reports; a denied third attempt exhausts the pilot; a fourth attempt is rejected before sending; dry runs consume neither count.
- Mandatory read-back before a live send is treated as confirmed; uncertain sends remain `Uncertain` and the run `Partial`, with reconciliation before any retry. No blind resend of the same run ID.
- Content/recipient/sensitivity validation; unexpected/sensitive content requires review.
- Gmail status is recorded separately in Run History; a successful Sheets sync is not Gmail success.

Live Gmail sending/caps/reconciliation and live attachment delivery remain unverified; read-only profile/labels access was verified in the prior closure, and no message was sent/processed. The repository defaults contain no Gmail credentials/approved recipient/activation. Do not treat a local prior pilot state as proof that sending is enabled or that the caps are reset.

### 7.5 Existing operational boundaries

This guide does not authorize production migrations, historical ingestion, live discovery/model calls, live Sheets writes, live Gmail sends, or production data changes. The prior closure used synthetic fixtures/fakes for assessment workflows and disposable PostgreSQL databases; live bounded C8 evidence is separate and recorded in the status document. The full 1,108 submission test is opt-in and not executed. D1/D2 are resolved in Commit 7: the commit7 regression suite passes 10, the old xfails are gone, and production fixes cover identity IDs/required submission IDs and assessable missing company. The active Hermes gateway's loaded-tool state remains unverified/stale in the prior evidence; the plugin source/manifest and doctor report 12 tools/0 hooks with a documented private-core import warning, but a restarted/clean gateway must be revalidated before relying on loaded-tool registration.

---

## 8. Known defects and limitations

### 8.1 Documented defects (resolved)

| ID | Original defect | Current regression evidence | Status |
|---|---|---|---|
| D1 | `remaining_assessments` was 1 while `remaining_assessment_opportunity_ids` was empty for an unresolved provisional identity; `required_submission_ids` omitted identity items. | `tests/test_commit7_d1_d2_offline.py::test_d1_multiple_unresolved_identities_remain_visible_and_block_completion`; production status now includes provisional IDs and `identity_reconciliation:<id>` required IDs. | Resolved; old strict xfail removed and replaced by a passing test. |
| D2 | Missing company made `prepare` return `INVALID_SCOPE` / `"raw listing is missing company"` instead of an assessable insufficient-information outcome or explicit scoped work item. | `tests/test_commit7_d1_d2_offline.py` covers missing-company suitable, not-suitable, unresolved identity, duplicate provenance, in-memory parity, and final insufficient; the old test still passes. | Resolved; old non-strict xfail replaced/expanded by passing tests. |

D1 and D2 are resolved. Do not present the original xfail reproductions as current behavior; the commit7 regression suite is the current contract. The full 1,108 submission test is opt-in and has not been executed; its synthetic payloads are not a live evaluation or historical ingestion.

### 8.2 Other limitations

- The 30 + 1,108 procedure is synthetic; the plan's `1,138` legacy count is a design reference, not verified historical data; the 30 Tracker rows are a separate reporting population. No historical ingestion/rediscovery was performed.
- Full-scope live pipeline/recovery, live LLM/provider/URL/research behavior, live Sheets writes/read-back, live Gmail sending/caps/reconciliation, and live uncertain external operations remain unverified. The bounded C8 live workflow is separate historical evidence.
- Production migrations are recorded at historical `0004`; the current repository head is `0010`. Applying `0005`–`0010` is a separate production migration requiring approval/backup/verification. The connectivity check must be rerun after any migration.
- The active Hermes gateway's loaded-tool state is stale/unverified in the prior evidence; the plugin registers 12 tools and doctor reports 12/0 hooks with `JOBQUEST_PLUGIN_ROOT` and a documented private-core import warning, but a clean/restarted gateway must be revalidated.
- The full 1,108 opt-in test has not been run; default validation includes preparation/protection and the 30 + 5 workflow. A green default suite does not prove full 1,108 submission or historical ingestion.
- The status document is a historical snapshot and records older counts (`852/13`), tool registrations (7), and schema `0004`. The separate 2026-12-26 closure snapshot recorded `1099 passed, 28 skipped`, 12 tools, and repository schema head `0009`; these figures describe that historical validation point, not the current tree. Migration `0010` later added Resume Intelligence result persistence. The current cleanup validation on this tree ran the full offline suite with database DSNs and live provider credentials unset: `1166 passed, 36 skipped` in 297.70 seconds; this is not live verification. The 2026-12-18 runner installation evidence of 7 tools is also historical. D1/D2 were resolved and the former xfails were removed.

---

## 9. Documentation traceability matrix

| Requirement | This guide section | Primary implementation/tests | Evidence status |
|---|---|---|---|
| 1. Core invariant: every unique opportunity individually assessed; dedup preserves provenance; no silent caps/top-N/relevance/early stop | §1.1–§1.6 | `scripts/assessment_workflow.py`, `scripts/screening.py`, `tests/test_commit5_invariant_offline.py`, `tests/test_commit5_dedup_provenance_offline.py`, `tests/test_commit7_d1_d2_offline.py` | Implemented/tested offline; D1/D2 resolved with commit7; PG protected+new readback/idempotency tested. |
| 2. Canonical outcomes: Suitable/Not Suitable/Insufficient Information; terminal vs pending/failed/blocked/unresolved | §2.1–§2.3 | `scripts/screening.py::derive_final_decision`, `migrations/0005` constraints, `tests/test_commit5_l1_l2_offline.py`, `tests/test_commit5_invariant_offline.py` | Implemented/tested offline; PG integration. |
| 3. L1 validation not terminal exclusion; L2 EXCLUDE/DEFER; RETAIN detailed final; evidence/retry | §3.1–§3.5 | `scripts/screening.py::evaluate_l1/validate_l2_payload/derive_final_decision`, `scripts/pipeline.py` RETAIN path, `tests/test_commit5_l1_l2_offline.py` | Implemented/tested offline; live model behavior not verified. |
| 4. Completion: finalize is authorized path; deterministic gates; scope completeness/reconciliation/readback/idempotency; cannot complete with unresolved work | §4.1–§4.6 | `scripts/assessment_workflow.py::finalize_assessment/assessment_status/protect_historical_assessments`, `migrations/0009`, `tests/test_completion_authority_offline.py`, `tests/test_commit5_authority_dimensions_offline.py`, `tests/test_commit5_failure_recovery_offline.py`, PG integration | Implemented/tested offline and disposable PostgreSQL; full 1,108 opt-in not executed. |
| 5. Historical 30 + 1,108: matching/protection, no reassessment/rediscovery, dedup views | §5.1–§5.5 | `tests/test_commit5_invariant_offline.py` (30+1,108 preparation, 30+5 workflow, opt-in full), `tests/test_commit5_dedup_provenance_offline.py`, `scripts/assessment_workflow.py::protect_historical_assessments` | Preparation/protection and 30+5 tested; full 1,108 opt-in not executed; synthetic, not verified historical export. |
| 6. Operational execution/recovery: prepare/submit/finalize/status; batching/checkpoint/resume; partial/failed/completed; DB/migrations | §6.1–§6.4 | `scripts/jobquest_cli.py`, `plugins/hermes/tools.py`, `scripts/migrate.py`, `scripts/jobquest_db.py`, `tests/test_commit5_plugin_cli_reporting_offline.py`, `tests/test_commit5_failure_recovery_offline.py` | Implemented/tested offline; CLI/plugin smoke; DB/migration checks; live production migration not performed here. |
| 7. Independent dimensions; PostgreSQL; Sheets 22/20 + v2 32/24; Gmail safeguards/boundaries | §7.1–§7.5 | `scripts/assessment_workflow.py` dimensions, `scripts/reporting.py`, `scripts/jobquest_sheets.py`, `scripts/gmail*.py`, `tests/test_commit5_authority_dimensions_offline.py`, `tests/test_commit5_plugin_cli_reporting_offline.py` | Implemented/tested offline/base schemas; live Gmail/Sheets writes not verified here. |
| 8. D1/D2 resolved by commit7; opt-in full 1,108 not executed | §1.4–§1.6, §5.5, §8 | `docs/archive/commit5_defect_report.md`, `docs/archive/commit5_traceability_matrix.md`, `tests/test_commit7_d1_d2_offline.py` | Resolved; opt-in test skipped by default and not executed. |

Changed-file/purpose list and historical validation results are in `docs/archive/commit6_traceability_matrix.md`. Commit 6 was documentation-only. The Commit 7 D1/D2 implementation is part of the original development history through `7cc7b98372e4f3d1c073d76ec569bda505375185`; the pre-publication statement that it remained uncommitted is historical and no longer describes this published tree.

---

## 10. References and practical checks

- Implementation: `scripts/assessment_workflow.py`, `scripts/assessment_repository.py`, `scripts/screening.py`, `scripts/evaluation.py`, `scripts/pipeline.py`, `scripts/jobquest_cli.py`, `scripts/jobquest_db.py`, `scripts/migrate.py`, `plugins/hermes/tools.py`, `plugins/hermes/schemas.py`.
- Migrations: `migrations/0005_complete_assessment_work_items_and_results.sql`, `0006_l2_defer_evidence_and_l1_review.sql`, `0007_assessment_reconciliation_scope.sql`, `0008_run_completion_ledger.sql`, `0009_assessment_scope_revisions.sql`, and `0010_resume_intelligence_results.sql`.
- Commit 5: `docs/archive/commit5_defect_report.md`, `docs/archive/commit5_traceability_matrix.md`.
- Status: current closure reference at `reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md`; the historical status matrix is a superseded snapshot retained locally, not part of this publication. Plan: `docs/archive/jobquest-v1-implementation-plan.md` (historical design reference).
- Skill: `.agents/skills/jobquest/SKILL.md` and `.agents/skills/jobquest/references/reporting.md` for Sheets/Gmail/reporting procedures.

Practical checks (documentation-only; do not run opt-in full 1,108 without authorization):

```bash
# Focused Commit 5 regression suite (D1/D2 are covered by passing Commit 7 tests; no xfails remain)
.venv/bin/pytest -q tests/test_commit5_*.py

# Full suite, default active HERMES_HOME (PostgreSQL integration DSNs unset)
.venv/bin/pytest -q

# Full suite, isolated HERMES_HOME
HERMES_HOME=$(mktemp -d) .venv/bin/pytest -q

# PostgreSQL integration against the disposable Commit 4/0008 database.
# Export the existing disposable-DB pgpass; do not put the password in the command.
PGPASSFILE="${PGPASSFILE:-$PWD/.pgpass}" \
JOBQUEST_IT_DATABASE_URL='postgresql://jobquest@127.0.0.1:5432/jobquest_it_historical_0008' \
  .venv/bin/pytest -q tests/test_assessment_postgres_integration.py \
                    tests/test_assessment_work_items_postgres_integration.py \
                    tests/test_jobquest_postgres_integration.py

# Plugin validation/doctor (12 tools; validation retains a private-core compatibility warning)
hermes plugins validate plugins/hermes
JOBQUEST_PLUGIN_ROOT="$PWD" hermes plugins doctor plugins/hermes

# Static checks
python -m compileall -q scripts plugins tests
git diff --check
```

Do not run the opt-in full 1,108 test, production migrations, historical ingestion, live Sheets/Gmail operations, or production database changes as part of this documentation commit. The opt-in test uses synthetic submissions; the preparation/protection and 30 + 5 tests are the default coverage.
