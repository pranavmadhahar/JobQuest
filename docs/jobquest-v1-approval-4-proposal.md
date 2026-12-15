# JobQuest V1 — Approval 4 Proposal (Final Clarification, Approved)

**Status: APPROVED — recorded 2026-12-10 in `docs/jobquest-v1-design-addendum.md` §6 and `docs/jobquest-v1-final-design-corrections.md`.** This document remains the design reference for the approved schema and rules.

This document revises the prior Approval 4 proposal to reduce Google Sheets complexity while preserving all previously approved decisions. It is design-only. No implementation, migration, database object, Google Sheets change, Gmail operation, provider/Apify/LLM/URL-verification/employer-research call, plugin-state change, or credential change has been performed.

The existing uncommitted `_load_project_env` change in `scripts/jobquest_cli.py` remains untouched.

## 1. Design principle

PostgreSQL is the system of record for structured data, evaluation provenance, evidence, processing state, and audit details. Google Sheets is the human-facing opportunity tracker and run summary.

The base 22-column Tracker and 20-column Run History designs remain unchanged in header, order, and compatibility semantics. Only additional columns that materially help a human inspect opportunities, understand assessments, review run outcomes, or take action are proposed.

Detailed L1/L2 provenance, reason codes, evidence records, evaluation version history, audit details, and internal validation state remain in PostgreSQL unless there is a compelling human-facing need. The prior proposal’s three separate URL-status columns are not proposed in Sheets; the three statuses remain distinct in PostgreSQL and are shown through the existing column 12 display value.

## 2. Exact proposed Tracker schema — 32 columns

Existing 1–22, unchanged:

1 Job ID
2 Job Title
3 Company
4 Location
5 Work Mode
6 Employment Type
7 Experience Required
8 Key Skills
9 Salary
10 Job Source(s)
11 Job URL
12 URL Verification Status
13 Date Discovered
14 Suitability
15 Confidence
16 Experience Assessment
17 Match Explanation
18 Key Gaps
19 Company Research
20 Research Sources
21 Application Status
22 Notes

Proposed appends 23–32:

23 Record Source
24 Screening Outcome
25 Screening Note
26 Technical Alignment
27 Experience Eligibility
28 Overall Suitability
29 Experience Flexibility
30 Recommendation
31 Employer Attribution
32 Evaluation Status

### Purpose, source, and audience of each appended Tracker column

| # | Column | Why it is needed in Sheets | What it displays | Authoritative PostgreSQL source | Audience |
|---|---|---|---|---|---|
| 23 | Record Source | Distinguishes the 30 historical Tracker records from newly discovered opportunities and prevents historical rows from being treated as new pipeline records. | `Legacy` or `JobQuest`. | Ingestion/import metadata or `Record Source` field on the opportunity/record. | User-facing provenance. |
| 24 | Screening Outcome | Shows whether the opportunity passed screening, was excluded, deferred, or was not evaluated, while keeping screening separate from final recommendation. | `Retain` (screening passed and proceeds to evaluation), `Exclude`, `Defer`, or `Not Evaluated`. | Current final screening decision (L1/L2/final decision). | User-facing. |
| 25 | Screening Note | Gives a short human-readable reason for a non-Retain screening outcome without exposing technical reason codes. | Short explanation such as “Hard exclusion: mandatory licence absent” or “Deferred: insufficient location evidence.” | Final screening decision/reason summary; detailed codes and evidence remain in PostgreSQL. | User-facing. |
| 26 | Technical Alignment | Makes the first assessment dimension visible without forcing the user to read a long narrative. | `Strong`, `Moderate`, `Weak`, or `Insufficient Evidence`; preliminary only when clearly labeled by Evaluation Status. | Final or preliminary detailed evaluation. | User-facing. |
| 27 | Experience Eligibility | Makes the second assessment dimension visible, separate from technical capability. | `Strong`, `Moderate`, `Weak`, or `Insufficient Evidence`; preliminary only when clearly labeled. | Final or preliminary detailed evaluation. | User-facing. |
| 28 | Overall Suitability | Shows the approved matrix result, subject to the mandatory eligibility-barrier override, and is the basis for the final recommendation. | `Strong Match`, `Potential Match`, `Weak Match`, `Insufficient Evidence`, or `Not Suitable`; preliminary only when clearly labeled. | Final or preliminary detailed evaluation. | User-facing. |
| 29 | Experience Flexibility | Gives a simple experience-flexibility summary without conflating it with employer-flexibility evidence. | `Confirmed Flexible`, `Potentially Flexible`, or `Not Established`. | Derived experience flexibility in the detailed evaluation, derived from experience-alternatives evidence only. | User-facing. |
| 30 | Recommendation | Shows the final recommendation separately from screening and from preliminary evaluation. | `Recommended`, `Further Review`, `Not Recommended`, or `Not Established` when no final recommendation exists. | Final recommendation derived from Overall Suitability using the approved mapping. | User-facing. |
| 31 | Employer Attribution | Helps the user distinguish the actual hiring employer from a recruitment agency or job-board publisher. | `Direct employer`, `Recruitment agency`, `Job-board publisher`, `End client`, or `Unknown`. | Employer attribution record and/or employer research findings. | User-facing. |
| 32 | Evaluation Status | Prevents a preliminary evaluation from being mistaken for a final one and shows when finalization is blocked or pending. | `Preliminary`, `Final`, `Blocked`, `Pending research/verification`, `No enrichment needed`, or `Not Evaluated`. | Detailed-evaluation finalization state. | User-facing. |

No base Tracker column is renamed, reordered, or removed. Column 12 remains the human-readable URL display. Column 14 remains a legacy/backward-compatibility suitability mirror; column 28 is the authoritative Overall Suitability.

## 3. Exact proposed Run History schema — 24 columns

Existing 1–20, unchanged:

1 Run ID
2 Run Date
3 Run Status
4 Candidate Profile Version
5 Sources Configured
6 Sources Successfully Searched
7 Sources With Errors
8 Jobs Discovered
9 Jobs Evaluated
10 Good Potential
11 Not Suitable
12 Insufficient Information
13 Excluded by Role Profile
14 Jobs Recommended
15 New Opportunities
16 Previously Known Opportunities
17 Google Sheets Status
18 Gmail Status
19 Errors and Limitations
20 Run Summary

Proposed appends 21–24:

21 Record State
22 Coverage Summary
23 Screening Counts
24 Recommendation Counts

### Purpose, source, and audience of each appended Run History column

| # | Column | Why it is needed in Sheets | What it displays | Authoritative PostgreSQL source | Audience |
|---|---|---|---|---|---|
| 21 | Record State | Clearly identifies old rows in the legacy schema state versus rows written under the current schema. | `Legacy v1` or `Current v2`. | Schema manifest/import metadata or run-record schema state. | User-facing provenance. |
| 22 | Coverage Summary | Helps the user understand whether the run covered the intended population and whether identity/coverage reconciliation is complete. | Short summary such as “Raw 120; confirmed 80; ambiguous 5; unidentified 3; open reviews 4; material unresolved 0; reconciliation pass.” | Identity/reconciliation and coverage queries. | User-facing. |
| 23 | Screening Counts | Gives a compact outcome breakdown without requiring the user to read detailed records. | `Retain 10; Exclude 2; Defer 1; Not Evaluated 0`. | Current screening decisions. | User-facing. |
| 24 | Recommendation Counts | Gives a compact final-recommendation breakdown. | `Recommended 3; Further Review 7; Not Recommended 2; Not Established 1`. | Final recommendations. | User-facing. |

No base Run History column is renamed, reordered, or removed.

## 4. Why this is leaner

The revised schema exposes only human-facing summaries. It does not expose:

- L1/L2 result IDs, rule IDs, prompt/model versions, input/output hashes, or call ledger entries;
- detailed reason-code lists or evidence records;
- evaluation version history or preliminary/final version/date pairs;
- raw URL attempts, HTTP statuses, or per-attempt evidence;
- internal checklist pass/fail details, Sheets/Gmail validation internals, or cost/reference ledger internals.

Those remain in PostgreSQL and in audit/ledger records. The Sheets columns are projections for human review, not a second system of record.

The prior proposal’s separate URL accessibility, listing activity, and application-destination columns are not added. The three statuses remain distinct in PostgreSQL’s URL verification/attempt tables and are represented in the existing column 12 display string.

## 5. Preserve all three flexibility concepts

PostgreSQL must keep these independent:

| Concept | Values | Stored in | Used for |
|---|---|---|---|
| Employer flexibility evidence | `Explicit`, `Supporting`, `No evidence found`, `Contrary`, `Unclear` | Employer research/evaluation evidence records | Employer willingness to consider the candidate’s background. |
| Experience alternatives evidence | `Flexible`, `Equivalent accepted`, `Context-dependent`, `Unclear` | Detailed evaluation dimensions/evidence | Whether accepted alternatives exist for the experience requirement. |
| Derived experience flexibility | `Confirmed Flexible`, `Potentially Flexible`, `Not Established` | Detailed evaluation and Sheets column 29 | User-facing experience-flexibility summary. |

Mapping from experience alternatives evidence to derived experience flexibility:

- `Flexible` → `Confirmed Flexible`
- `Equivalent accepted` → `Confirmed Flexible`
- `Context-dependent` → `Potentially Flexible`
- `Unclear` → `Not Established`

Employer flexibility evidence is not used to derive experience flexibility. A `Contrary` employer-flexibility finding may affect suitability or eligibility, but it is not the same as the experience-alternatives result. Sheets column 29 displays only the derived experience-flexibility value. Employer-flexibility evidence remains in PostgreSQL unless a separate, clearly labelled user-facing column is later approved.

## 6A. Field ownership and duplicate resolution

This table covers the overlapping existing and proposed Tracker fields. It does not change any base header or order.

| Field | Ownership | PostgreSQL source | Structured category or explanatory text | Preliminary / final |
|---|---|---|---|---|
| 14 Suitability | Legacy compatibility field, not authoritative. Historical rows retain the original value. New rows may use it only as an optional legacy-compatible display summary, and only at final; it is not populated during preliminary. | Historical value stored with the legacy record; for new rows, a derived legacy-compatible summary or blank. | Structured legacy taxonomy: `Good potential`, `Not suitable`, `Insufficient information`, `Excluded by role profile`. | Historical: as-is. New: final only if populated; never preliminary. |
| 15 Confidence | Display summary of the authoritative assessment confidence. | `detailed_evaluations.confidence` | Structured: `High`, `Medium`, `Low`. | Both; final is authoritative when Evaluation Status is Final. Preliminary confidence is explicitly preliminary. |
| 16 Experience Assessment | Display summary / explanatory text. | Detailed evaluation narrative, professional-versus-project experience summary, and supporting evidence reference. | Explanatory text. | Both; final is authoritative. |
| 17 Match Explanation | Display summary / explanatory text. | Detailed evaluation explanation. | Explanatory text. | Both; final is authoritative. |
| 18 Key Gaps | Display summary / explanatory text. | Detailed evaluation gaps. | Explanatory text or list; may be blank/Unknown when none recorded. | Both; final is authoritative. |
| 19 Company Research | Display summary / explanatory text. | Employer research findings. | Explanatory text. | Both when research exists; latest research is authoritative. Blank/not researched is not a negative finding. |
| 20 Research Sources | Display summary / list of sources. | Employer research sources. | Structured list/URLs or text. | Both when research exists; latest sources are authoritative. |
| 26 Technical Alignment | Display summary of an authoritative assessment dimension. | Detailed evaluation dimension for technical alignment. | Structured: `Strong`, `Moderate`, `Weak`, `Insufficient Evidence`. | Both; final is authoritative. |
| 27 Experience Eligibility | Display summary of an authoritative assessment dimension. | Detailed evaluation dimension for experience eligibility. | Structured: `Strong`, `Moderate`, `Weak`, `Insufficient Evidence`. | Both; final is authoritative. |
| 28 Overall Suitability | Display summary of the authoritative overall suitability evaluation. | Detailed evaluation overall suitability, subject to the mandatory eligibility-barrier override. | Structured: `Strong Match`, `Potential Match`, `Weak Match`, `Insufficient Evidence`, `Not Suitable`. | Both; final is authoritative and is the basis for Recommendation. |
| 29 Experience Flexibility | Display summary of derived experience flexibility. | Derived experience flexibility in the detailed evaluation, derived from experience-alternatives evidence only. | Structured: `Confirmed Flexible`, `Potentially Flexible`, `Not Established`. | Both; final is authoritative. Not employer-flexibility evidence. |
| 30 Recommendation | Authoritative recommendation display. | Final recommendation derived from final Overall Suitability using the approved mapping. | Structured: `Recommended`, `Further Review`, `Not Recommended`, or `Not Established` before a final recommendation. | Final only. `Not Established` before a final recommendation; never populated from a preliminary recommendation as if final. |
| 31 Employer Attribution | Display summary / structured attribution. | Employer attribution record and/or employer research findings. | Structured: `Direct employer`, `Recruitment agency`, `Job-board publisher`, `End client`, `Unknown`. | Both if known; latest/final is authoritative. Not an eligibility determination. |
| 32 Evaluation Status | Authoritative workflow-state display. | Detailed-evaluation finalization state. | Structured: `Preliminary`, `Final`, `Blocked`, `Pending research/verification`, `No enrichment needed`, `Not Evaluated`. | Both; it controls whether other evaluation fields are provisional or final. |

Duplicate-concept rules:

- 14 Suitability is not a strict one-to-one mirror of 28 Overall Suitability. The legacy taxonomy has four values; the new matrix has five. 28 is authoritative. For historical rows, 14 is preserved and 28 is `Not Evaluated`; no remap. For new rows, 14 is optional and final-only; 28 is authoritative. If both are populated and differ, 28 wins, 14 is corrected in a controlled sync, and the mismatch is logged. Reports and filters must use 28. A legacy-compatibility difference is not silently treated as an evaluation conflict; a strict mirror would require a separately approved mapping.
- 15 Confidence is separate from suitability. High confidence does not imply a higher suitability category, and low confidence does not imply a lower one. Evaluation Status determines whether confidence is preliminary or final.
- 16–18 are explanatory summaries. They do not replace 26–29 for logic. Structured categories remain authoritative; text supports explanation and audit.
- 19–20 are research narrative and sources. They support 31 Employer Attribution but do not replace it. Research completion does not by itself establish employer flexibility.
- 29 Experience Flexibility is derived only from experience-alternatives evidence. Employer-flexibility evidence remains in PostgreSQL and is not conflated with 29.
- 24 Screening Outcome and 30 Recommendation are separate. A `Retain` screening outcome is not a recommendation. 30 is populated only when a final recommendation exists.
- 32 Evaluation Status governs whether values in 15, 16–19, 26–29, and 31 are preliminary or final. A preliminary value must never be presented as final.

## 6. Screening decision mapping

`Retain` is a screening outcome only. It means L1 PASSED and L2 Pass, so the opportunity proceeds to detailed evaluation. It does not mean Recommended and is not a final suitability outcome.

| L1 result | L2 result | Final decision | Sheets Screening Outcome | Proceeds to detailed evaluation? | Recommendation handling |
|---|---|---|---|---|---|
| HARD_EXCLUDED | Not run | Exclude | `Exclude` | No | `Not Established` unless the exclusion is explicitly documented as a final Not Suitable determination; then `Not Recommended`. A screening exclusion alone is not a recommendation. |
| NOT_EVALUATED | Not run | Not Evaluated | `Not Evaluated` | No | `Not Established` until resolved. Mandatory Not Evaluated work prevents Completed. |
| PASSED | Pass | Retain | `Retain` | Yes | `Not Established` until final evaluation. After final evaluation, apply the approved mapping: Strong Match → Recommended; Potential Match → Further Review; Weak Match → Further Review; Insufficient Evidence → Further Review; Not Suitable → Not Recommended. |
| PASSED | Exclude | Exclude | `Exclude` | No | `Not Established` unless the exclusion is explicitly documented as a final Not Suitable determination; then `Not Recommended`. |
| PASSED | Defer | Defer | `Defer` | No, pending information | `Not Established`; may be revisited when information becomes available. |

The `Recommendation` column is separate from `Screening Outcome`. A `Retain` row may later become `Recommended`, `Further Review`, or `Not Recommended` after final evaluation. A screening `Exclude` or `Defer` does not by itself establish a final recommendation.

### Incomplete, failed, or invalid L2 processing

A completed L2 Defer is a valid final decision. A pending, not-started, failed, interrupted, or invalid-output L2 is not a completed Defer or Retain. Where L2 has not produced a valid result, the final decision is `Not Evaluated` and `Screening Outcome` must remain `Not Evaluated` until a valid L2 decision exists.

| L2 execution state | Valid L2 decision? | Final decision | Screening Outcome | Evaluation Status guidance | Recommendation |
|---|---|---|---|---|---|
| L2 pending or not started | No | Not Evaluated (processing pending) | `Not Evaluated` | `Blocked` or `Not Evaluated` depending on whether detailed evaluation started; PostgreSQL records `PENDING_L2`. | `Not Established`. |
| L2 failed, interrupted, or invalid output | No | Not Evaluated (processing failure) | `Not Evaluated` | `Blocked`; PostgreSQL records the execution state and error provenance. | `Not Established`. Do not retry blindly; reconcile or require explicit approval per policy. |
| L2 completed with Defer because evidence is insufficient or uncertain | Yes | Defer | `Defer` | As appropriate for the detailed evaluation; screening itself is completed. | `Not Established`; may be revisited. |

Rules:

- A failed or incomplete L2 must never be written as a completed `Defer` or `Retain`.
- A completed L2 Defer is a valid decision and is distinct from an unfinished L2 execution.
- Detailed execution states (`PENDING`, `IN_FLIGHT`, `FAILED_KNOWN`, `INTERRUPTED`, `INVALID_OUTPUT`, etc.), error provenance, attempt history, and any retry/reconciliation state remain in PostgreSQL. Sheets does not gain extra columns for these states.
- If L2 later produces a valid decision, supersede the interim `Not Evaluated` processing state and update `Screening Outcome` only then.

## 7. Historical Tracker import: recommendation

Recommendation: **A — remain Sheets-only historical records.**

The repository has no PostgreSQL schema, migration, role/database, or database repository implementation for these rows. The existing implementation is Sheets/plugin-state based. Importing the 30 rows into PostgreSQL would require a new data model and migration before any value could be stored, and would risk treating reporting records as raw listings or confirmed opportunities.

Implications:

- **Deduplication:** Do not ingest the 30 rows as raw listings. If a newly discovered opportunity matches a historical row, use exact Job ID, canonical URL, or source posting ID only. Fuzzy title/company/location matches are review flags, not automatic merges. If a new opportunity corresponds to a historical opportunity, reconcile manually with an explicit link; do not auto-merge or delete either record.
- **Identity resolution:** Keep the 30 rows outside the new raw-listing/opportunity identity pipeline. If they are later imported, mark them as legacy and exclude them from new identity resolution until an explicit review decides otherwise.
- **Historical reporting:** Filter `Record Source = Legacy` and show sentinels in new columns. Do not mix legacy counts with new discovery counts.
- **Unknown facts:** Preserve base values exactly. Set new columns to `Unknown`, `Not Evaluated`, or `Not Established` as appropriate. Do not infer evaluations, suitability, flexibility, identity, or URL-verification results. Do not decompose the legacy URL display or remap legacy suitability.

### Exact historical sentinel mapping for Tracker rows 1–30

Every original value in columns 1–22 remains unchanged. The following values are placed only in the appended columns:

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

Confirmations:

- All original 22-column values remain unchanged, including column 12 `URL Verification Status` and column 14 `Suitability`.
- `Date Discovered` (13), `Application Status` (21), and `Notes` (22) remain protected and are never written by the backfill.
- Legacy `Suitability` and legacy URL display values are not semantically remapped. Column 14 remains its legacy value; column 28 is `Not Evaluated`. Column 12 remains its original display value; the three URL statuses are not decomposed.
- No historical evaluation, suitability, flexibility, recommendation, attribution, identity, or URL-verification result is inferred.

If import is later approved, the minimal model would be a clearly marked legacy record table (or an opportunities table with `source = legacy`, `is_legacy = true`, original row reference, and original values preserved), with no L1/L2/final evaluation and no speculative identity merging. That is not recommended now.

## 8. Historical Run History treatment

Preserve original columns 1–20 values exactly. The exact sentinels for the appended columns are:

| Appended column | Historical sentinel |
|---|---|
| 21 Record State | `Legacy v1` |
| 22 Coverage Summary | `Unknown` |
| 23 Screening Counts | `Unknown` |
| 24 Recommendation Counts | `Unknown` |

Confirmations:

- Original Run History columns 1–20 remain unchanged.
- No historical row count is asserted or invented. The backfill applies only to rows actually present in the approved backup.
- Run History remains append-only; do not update or delete prior records.
- Identify legacy rows with `Record State = Legacy v1`; new rows use `Current v2`.

### Initial values for new records

| Field | Newly discovered / new run | Historical / legacy |
|---|---|---|
| Tracker 23 Record Source | `JobQuest` | `Legacy` |
| Run History 21 Record State | `Current v2` | `Legacy v1` |
| Tracker 30 Recommendation | `Not Established` before a final recommendation exists | `Not Established` for historical rows |
| Tracker 24 Screening Outcome | `Not Evaluated` before a valid L2 decision exists | `Not Evaluated` |

A new Run History record starts as `Current v2`. A new opportunity starts as `JobQuest` in `Record Source` and `Not Evaluated` in `Screening Outcome` until a valid screening decision exists. Before a final recommendation exists, `Recommendation` remains `Not Established`.

## 9. Migration safety

The following safety requirements remain:

- Full backup before any live change, including headers, values, row order, and metadata.
- Verify the backup is readable and has the expected row count before changing anything.
- Append columns only; never rename, reorder, insert into, clear, or delete base columns or rows.
- Preserve `Date Discovered` (13), `Application Status` (21), and `Notes` (22) exactly; never write them as a side effect.
- Preserve existing URLs and their display/status associations.
- Use an idempotent, auditable manifest keyed by stable ID and schema version, with before/after hashes, per-row status, and run metadata.
- Abort on unexpected row-count, base-hash, protected-field, or URL changes.
- Prefer forward-fix over destructive rollback. Drop only approved appended columns, only when authorized and no dependent writes exist.
- Never drop base columns or delete historical rows.
- Restore from a verified backup only for corruption/data loss and with explicit approval.
- Deploy additive-compatible code before changing headers; v1 exact-header code cannot safely read appended columns.
- Run header, row-count, base-hash, protected-field, URL, sentinel, sample-diff, and dry-run verification before enabling writes.
- Keep local PostgreSQL migration and live Google Sheets changes as separate operations with separate backups, verification, and rollback gates.

Local PostgreSQL migration: versioned SQL, `schema_migrations`, backup, restore drill, constraints, and no Sheets/Gmail writes.

Live Sheets schema v2: separate freeze, backup, additive header update, backfill, verification, and enable-write step. It requires separate approval.

## 10. Approval items and recommendation

The following are approval decisions, not remaining design ambiguities. Approvals 1–3 remain exactly as recorded in the addendum and corrections document; this proposal does not alter them.

1. Approve the final 32-column Tracker and 24-column Run History schemas.
2. Approve the field-ownership and duplicate-resolution rules, especially that 28 Overall Suitability is authoritative and 14 Suitability is a legacy compatibility field.
3. Approve the L1/L2 and incomplete-L2 mapping, including that failed/incomplete L2 remains `Not Evaluated` and is never written as completed `Defer` or `Retain`.
4. Confirm historical Tracker rows remain Sheets-only (recommended: A).
5. Confirm historical Run History rows receive the exact sentinels and `Legacy v1` state.
6. Confirm no semantic remap of legacy suitability and no decomposition of the legacy URL display.
7. Confirm the short `Screening Note` format and that it is JobQuest-owned, not user-managed.
8. Confirm the existing URL display vocabulary and the one-display-column approach.
9. Confirm backup ownership, freeze window, and who may approve dropping appended columns or restoring a backup.

Recommended V1 option:

Adopt the 32-column Tracker and 24-column Run History schema above. Keep PostgreSQL as the system of record for structured, provenance, evidence, processing, and audit data. Keep Sheets human-facing with only the listed summary columns. Keep historical Tracker rows Sheets-only unless a future approval explicitly imports them. Use additive changes, full backups, protected-field checks, idempotent manifests, sentinel values, and forward-fix rollback. This is the simplest safe option: it preserves the approved base schemas and all prior decisions, reduces Sheets complexity, and avoids exposing technical audit data to the human tracker.

## 11. Final Approval 4 proposal summary

- Tracker: 32 columns. Existing 1–22 are retained verbatim in their existing positions; appends 23–32 are Record Source, Screening Outcome, Screening Note, Technical Alignment, Experience Eligibility, Overall Suitability, Experience Flexibility, Recommendation, Employer Attribution, and Evaluation Status.
- Run History: 24 columns. Existing 1–20 are retained verbatim in their existing positions; appends 21–24 are Record State, Coverage Summary, Screening Counts, and Recommendation Counts.
- Field ownership: 28 Overall Suitability is authoritative for assessment; 14 Suitability is legacy compatibility; 15 Confidence is a display summary of authoritative confidence; 16–20 are explanatory/research summaries; 26–29 are display summaries of authoritative evaluation dimensions; 30 Recommendation is final-only; 31 Employer Attribution is a display/structured summary; 32 Evaluation Status governs preliminary versus final authority.
- Screening: `Retain` means L1 PASSED + L2 Pass and proceeds to detailed evaluation; it is not Recommended. L2 completed Exclude → `Exclude`; L2 completed Defer → `Defer`; L2 pending/failed/interrupted/invalid → `Not Evaluated`. A failed/incomplete L2 is never a completed `Defer` or `Retain`.
- Historical Tracker: remain Sheets-only. Original 22 values unchanged; appended sentinels are Record Source `Legacy`, Screening Outcome `Not Evaluated`, Screening Note `Unknown`, Technical Alignment `Not Evaluated`, Experience Eligibility `Not Evaluated`, Overall Suitability `Not Evaluated`, Experience Flexibility `Not Established`, Recommendation `Not Established`, Employer Attribution `Unknown`, and Evaluation Status `Not Evaluated`.
- Historical Run History: original 1–20 unchanged; sentinels are Record State `Legacy v1`, Coverage Summary `Unknown`, Screening Counts `Unknown`, and Recommendation Counts `Unknown`.
- New records: Record Source `JobQuest`; Record State `Current v2`; Recommendation `Not Established` before final; Screening Outcome `Not Evaluated` before a valid L2 decision.
- Migration: additive only, full backup, protected-field and base-hash verification, idempotent audit manifests, no destructive rollback, separate authorization for local PostgreSQL migration and live Sheets changes.

Approval status: **Approval 4 is APPROVED**, recorded 2026-12-10 in `docs/jobquest-v1-design-addendum.md` §6 and `docs/jobquest-v1-final-design-corrections.md`. This document remains the design reference.

## 12. Files inspected

- docs/jobquest-v1-approval-4-proposal.md — this proposal, updated with the final clarification pass.
- docs/design-revision-blueprint.md — schema v2, data model, migration, and approval sections.
- docs/jobquest-v1-design-addendum.md — approved decisions, identity rules, and the resolved approval record; no pending approvals.
- docs/jobquest-v1-final-design-corrections.md — prior corrections and approval record.
- .agents/skills/jobquest/references/reporting.md — production 22/20 base schemas, additive 32/24 v2 schemas, sentinels, field ownership, and user-managed fields.
- .agents/skills/jobquest/references/job-evaluation.md — suitability/flexibility concepts.
- .agents/skills/jobquest/references/employer-research.md — employer-flexibility evidence classification.
- scripts/jobquest_sheets.py — header constants, header validation, row construction, and update ranges.
- config/local/sheets.json, config/examples/sheets.example.json, and config/local/preferences.yaml — schema notes and configuration location.
- Repository inventory and `git status`; search confirmed there is no existing PostgreSQL migration/schema/DB repository implementation for these rows.

Files changed: docs/jobquest-v1-design-addendum.md; docs/jobquest-v1-final-design-corrections.md; docs/jobquest-v1-approval-4-proposal.md.

No implementation, migration, database object, Google Sheets change, Gmail operation, provider/Apify/LLM/URL-verification/employer-research call, plugin-state change, or credential change was performed. The existing uncommitted `_load_project_env` change in `scripts/jobquest_cli.py` was not modified.
