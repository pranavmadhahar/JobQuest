# JobQuest V1 Final Design Corrections

Status: Design-only. This document contains targeted corrections to the JobQuest V1 Design Addendum. It does not rewrite the addendum or the consolidated blueprint. No source, script, test, configuration, skill, reference, database object, migration, plugin state, Google Sheet, Gmail, provider, Apify, URL-check, LLM, or other external operation was performed. The uncommitted `_load_project_env` change in `scripts/jobquest_cli.py` remains untouched.

Labels: **[E]** established/preserved; **[V1]** recommended clarification; **[A]** requires explicit approval.

**Approval status:** Approvals 1 — L2 Exclusion Authority, 2 — Evaluation Matrix and Not Suitable Basis, and 3 — Identity Closure and Material Unresolved Records: APPROVED. Approvals 4 — Schema v2, Historical Backfill, and URL Display and 5 — Gmail Pilot: APPROVED as recorded in the addendum. No approval items remain pending.

## A. Evaluation matrix consistency

**Affected addendum sections:** §3.1 (matrix), §3.2 (mandatory override), §3.4 (recommendation mapping), and Approval 2.

**Correction:** Weak Technical Alignment + Weak Experience Eligibility must map to **Weak Match**, not Not Suitable. Not Suitable is not the default result of two Weak assessments.

**Replacement matrix row:**

| Technical Alignment \ Experience Eligibility | Strong | Moderate | Weak | Insufficient Evidence |
|---|---|---|---|---|
| **Weak** | Weak Match* | Weak Match | **Weak Match** | Insufficient Evidence |

The other matrix cells remain as in addendum §3.1. The `*` override note remains: a cell may become Not Suitable only through the §3.2 mandatory eligibility-barrier override. The independent fundamental-mismatch/substantial-conflict route is deferred for V1 and is not enabled unless `job-evaluation.md` is later confirmed to define it sufficiently explicitly.

**Clarification of the concepts:**

- **Weak overall match:** both relevant dimensions are weak, but there is no conclusive mandatory barrier or independently established permitted Not Suitable basis. It is a weak/stretch opportunity, mapped to **Further Review**, not Not Suitable. Weak Technical Alignment + Weak Experience Eligibility remains Weak Match unless a permitted Not Suitable basis is independently established.
- **Genuinely unsuitable:** a separate fundamental-mismatch/substantial-conflict determination may be used only if the existing authoritative `job-evaluation.md` reference already defines sufficiently explicit criteria for it. The LLM must not invent additional rejection criteria or use subjective impressions as grounds for Not Suitable. If `job-evaluation.md` does not define this route clearly enough for V1, defer that route for V1; Not Suitable then rests only on the mandatory barrier. This is not inferred merely from Weak+Weak.
- **Categorical mandatory eligibility barrier:** the primary, explicitly defined route. A genuinely mandatory, explicitly stated requirement is categorically unmet after assessing actual responsibilities, scope, technical expectations, and accepted alternatives, and the failure is not plausibly satisfiable through an alternative the employer explicitly accepts. The §3.2 override may then map the row/cell to **Not Suitable**.

**Not Suitable must be supported by the primary mandatory eligibility-barrier override.** A separate fundamental-mismatch/substantial-conflict determination may be used only if `job-evaluation.md` defines it sufficiently explicitly for V1; otherwise that route is deferred for V1. If available, it must use those criteria with documented evidence and separate confidence—not an invented or subjective basis.

1. The §3.2 conclusive mandatory eligibility-barrier override (primary route).
2. An independent fundamental-mismatch/substantial-conflict determination, only if `job-evaluation.md` defines it sufficiently explicitly for V1; otherwise this route is not available in V1.

**Insufficient Evidence must remain distinct:** it means the available information does not support a determination. It is never converted to Not Suitable merely because evidence is missing. It is not Not Suitable and is mapped to Further Review/needs more information. A numerical experience mismatch alone is not a barrier; a preferred or ambiguous requirement is not a barrier. **[E/V1]**

No recommendation-mapping change is required: Weak Match remains Further Review; Not Suitable remains Not Recommended. **[E]**

## B. L1/L2 coverage and run-completion consistency

**Affected addendum sections:** §4.1 items 3–4, §4.2 table, §4.3, and Phase 3/4 exit criteria.

**Exact processing rules:**

1. **Every confirmed opportunity receives exactly one current L1 result.** The L1 result may be PASSED, HARD_EXCLUDED, or NOT_EVALUATED. L1 NOT_EVALUATED is a processing result, not a screening conclusion.
2. **L1 HARD_EXCLUDED:** do not proceed to L2. The final screening decision is Exclude. It is a valid final outcome and does not by itself prevent Completed. It is excluded from the L2-required count.
3. **L1 PASSED:** proceed to L2. Every L1 PASSED opportunity must receive a completed L2 result — Pass, Exclude, or Defer. L2 cannot be skipped, and an L1 PASSED opportunity cannot bypass L2 through a separate final Exclude. An L2 Exclude is a completed L2 result. If L2 is missing or pending (an interrupted/resumed processing state), that is not a completed L2 result; the run cannot be Completed and may temporarily show a final Not Evaluated pending processing. Once L2 completes, it must be Pass, Exclude, or Defer and the final decision is derived accordingly.
4. **L1 NOT_EVALUATED:** do not proceed to L2. The final decision is Not Evaluated with a processing reason. This prevents Completed. It may be retried/resumed if the cause is transient; if unrecoverable or data-loss related, the run may be Failed.

**Coverage formulas for V1:**

- L1 required = all confirmed opportunities.
- L2 required = confirmed opportunities with L1 PASSED.
- L2 completed = current L2 results for all L2-required opportunities.
- Final decision current = all confirmed opportunities.
- L1 coverage = 100% current L1 results, including NOT_EVALUATED.
- L2 coverage = 100% current L2 results for L2-required opportunities.
- L2 not completed due to interruption/missing processing prevents Completed.
- A valid L2 Defer with evidence/reason/confidence is completed screening and does not automatically make the run Partial.

**Run-completion consistency:** Completed requires 100% L1, every L1 PASSED has a completed L2 result (Pass, Exclude, or Defer), every L1 HARD_EXCLUDED has final Exclude, every L1 NOT_EVALUATED has final Not Evaluated, one current final decision per confirmed opportunity/candidate/policy, and every Retain has a completed final evaluation. L1 NOT_EVALUATED and missing/pending L2 prevent Completed. **[E/V1]**

## C. Ranking methodology corrections

**Affected addendum sections:** §3.3, §3.5, and the ranking row in §4.2.

**Correction 1 — employer research is not an independent ranking adjustment.** Employer research feeds the final evaluation (suitability, eligibility, flexibility, confidence, evidence, and limitations where relevant). Ranking must use only the persisted final assessment and its evidence. Replace §3.5 item 4 with:

> **Employer research findings:** research is an input to the final evaluation, not a separate ranking input. Any effect of research must already be reflected in the persisted final assessment. If the final assessment does not encode a research-related difference, it must not be used to rank differently. Contrary evidence is reflected in suitability/eligibility, not used as a hidden score.

The ranking keys remain: Overall Suitability tier; key-requirement flexibility; dimension-specific evidence sufficiency/confidence for the decision-relevant dimensions; stable deterministic tie-breaker. No separate research score, weight, or cutoff. **[V1]**

**Correction 2 — evidence completeness is dimension-specific.** Replace §3.5 item 3 with:

> **Dimension-specific evidence sufficiency:** for each evaluation dimension, assess whether the available evidence is sufficient for that dimension. A short but complete description of the relevant requirements is complete evidence; a long description containing unrelated detail is not automatically stronger. Missing unrelated information is not a gap and must not negatively influence suitability or ranking. Use dimension-specific sufficiency/confidence only as a tie-breaker within the same suitability tier, not as a global quality score or a substitute for suitability.

A short job description is not automatically weaker than a long one. The assessment must identify which dimension is evidence-poor and why. **[V1]**

Ranking remains ordinal, deterministic, and explainable; no numerical scores, weights, quotas, or hidden cutoffs. **[E]**

## D. Identity closure and unresolved records

**Affected addendum sections:** §2.E, §4.3, Phase 2/8, and Approval 3.

**Correction:** Distinguish three states clearly:

| State | Meaning | Material? | Completed effect |
|---|---|---|---|
| Resolved identity | Raw listing is Linked to a confirmed opportunity through a reliable key/evidence. | No | No identity blocker for this record. |
| Closed identity review | The record was reviewed and closed with a documented closure reason; it is not linked to a confirmed opportunity. | No, if closure reason is valid. | No identity blocker. |
| Unresolved/deferred identity review | Ambiguous or unidentified record remains open, potentially relevant, without a valid closure. | Yes if it meets the material definition. | Blocks Completed. |

**Closure rules:** A potentially relevant ambiguous/unidentified record may be closed only with a documented reason such as resolved to a confirmed opportunity (then it is Linked/resolved), confirmed duplicate of a confirmed opportunity, confirmed irrelevant/out of scope, invalid/non-job record, or explicitly withdrawn/not a job. **Source unavailability alone must not close a potentially relevant ambiguity.** It is a deferral/limitation that keeps the record unresolved for material purposes unless the record is already known irrelevant, invalid, duplicate, or out of scope.

**Material unresolved definition:** an open ambiguous or unidentified raw listing that could represent a relevant opportunity for the candidate and lacks a valid closure. Potentially relevant unresolved records must remain visible and prevent Completed. Irrelevant, invalid, confirmed duplicate, or out-of-scope records may be closed with documented reasons and do not block Completed.

Keep the simple model: `raw_listings` disposition, `opportunities`, `opportunity_sources`, and `identity_reviews` for open/closed reviews. No identity graph or elaborate resolution framework. Every raw listing has one disposition; counts must separate raw listings, distinct confirmed opportunities, open reviews, and material unresolved records. **[V1]**

## E. URL verification status definitions

**Affected addendum sections:** §2.F, §4.3, Phase 5/7, and §6 approval item 4 if the Sheets display changes.

**Correction:** Store three independent fields: accessibility, listing activity, and application destination. Do not collapse them into one status. A single display column may remain in Sheets for compatibility, but the three underlying statuses must be available in the record/reporting. If V1 adds three separate Sheets columns, that is an additive schema/backfill decision requiring approval.

**Permitted values and semantics:**

| Dimension | Value | Meaning |
|---|---|---|
| Accessibility | `not_provided` | No URL available. This is not Unreachable. |
| Accessibility | `not_checked` | URL exists but was not attempted. Not Invalid. |
| Accessibility | `reachable` | A server/page responded, including an HTTP response such as 404/410. This is not proof that the job listing exists, is active, or accepts applications. |
| Accessibility | `inaccessible` | A network/transport-level failure or definitive inability to reach the resource, supported by adequate evidence (for example, connection failure or a timeout after reasonable retries/evidence). A single transient error may be `unknown` instead. A 404/410 is a response and should not automatically be treated as a network failure. |
| Accessibility | `blocked_or_challenged` | CAPTCHA, login, WAF, bot challenge, or similar blocker. Inconclusive, not invalid, and not evidence that the listing is inactive. |
| Accessibility | `unknown` | Accessibility cannot be determined with the available method/evidence. |
| Listing activity | `active` | Evidence indicates the actual job listing is currently active/current. |
| Listing activity | `inactive` | Evidence indicates the actual job listing is closed, expired, removed, or no longer available. A supported 404/410 can establish this when the URL/context confirms it is the listing, not a generic site page. |
| Listing activity | `unknown` | The actual listing's activity cannot be determined, including when the server/page responded but listing evidence is absent. |
| Application destination | `verified_accepting` | The destination was reached and explicitly accepting applications, with evidence. Reachability alone is not enough. |
| Application destination | `not_accepting_or_closed` | Evidence indicates the destination is closed or not accepting applications. |
| Application destination | `not_provided` | No application destination was provided. |
| Application destination | `not_checked` | The destination was not attempted. |
| Application destination | `unreachable_or_blocked` | The destination was attempted but could not be reached or verified; inconclusive, not proof of not accepting. |
| Application destination | `unknown` | The destination status cannot be determined. |

**Explicit rules:** A missing URL must not become Unreachable; use `not_provided`. A blocked request is not invalid; use `blocked_or_challenged`/inconclusive application status. A server/page response—including 404/410—is not proof that the job listing exists, is active, or accepts applications. A network timeout or connection failure may produce `inaccessible` or `unknown` depending on the evidence and retry result; a 404/410 can establish listing unavailability/inactivity when supported, but must not be confused with a network failure. CAPTCHA/WAF/login/bot protection remains `blocked_or_challenged` and inconclusive. A confirmed inactive listing may have `inactive` activity and `not_accepting_or_closed` destination where evidenced; accessibility may still be `reachable` if the server/page responded. A missing URL is a terminal recorded limitation, not an endless pending task.

**Mandatory vs optional verification:** If URL verification is mandatory for the workflow, the check must be attempted, or a valid documented exception must explain why it could not be performed; an unchecked URL without such an exception leaves the run Partial. If URL verification is optional, an unchecked URL does not prevent Completed, provided the omission is recorded. A documented exception must not be represented as successful verification. Mandatory/optional status should be configurable or determined by the existing workflow policy; no unnecessary configuration complexity is introduced. **[E/V1]**

## F. Reference-pack invocation contract

**Affected addendum sections:** §2.I, Phase 2/4/5, and any plugin/tool integration note.

**Correction — actual execution contract:**

1. Python invokes the stage-specific context builder.
2. The builder validates that SKILL.md and the required reference files/sections exist and reads their actual content.
3. The builder assembles a packet containing task instructions, a short mandatory-rules block, the relevant reference content, and the output schema/validation requirements.
4. Python passes the actual packet content into the relevant Hermes LLM invocation alongside task instructions and the output schema. The packet is supplied as part of the model context/tool result; it is not assumed to be auto-loaded from SKILL.md links.
5. The LLM returns its structured result. Python validates it against the schema, enums, evidence, rule IDs, and constraints, then persists it.

**Mandatory instructions:** mandatory rules must not be silently truncated or omitted. The builder includes a mandatory-rules checklist and the included/excluded reference list. If required content cannot fit within the configured context budget, fail closed with an error and no LLM call. Optional non-mandatory content may be omitted only if explicitly listed; mandatory content must not be truncated. **[V1]**

No elaborate manifest or dependency framework is required. A small stage map plus file hashes and a simple invalidation rule are sufficient. If a used reference changes, mark dependent evaluations for review/re-evaluation rather than silently reusing old results. **[V1]**

## G. Migration and historical-data safeguards

**Affected addendum sections:** §2.E (counts), §5 Phase 2 and Phase 7, and §6 approval item 4. Add a short migration/data-safeguard note there; no architecture change.

**Clarification:**

- Migrations are versioned, with a migration record and checksum where practical.
- Backups precede historical imports and structural changes.
- Rollback procedures distinguish schema rollback, application rollback, and data rollback.
- Destructive rollback must never occur automatically. Restore must be tested against a backup before relying on it.
- Historical imports must be idempotent and auditable; do not overwrite or delete existing historical records without an explicit approved process.
- The 1,360 historical raw listings, 1,138 legacy unique listings, 119 plugin tasks, 68 observations, and 30 Google Sheets Tracker rows are different populations/measures. They are not interchangeable. The 1,138 figure is not a verified opportunity count. Historical identity reconciliation is not assumed correct; produce a new reconciliation report. **[E]**
- The existing uncommitted `_load_project_env` change remains exactly as found and is not modified. **[E]**

## Approval record and remaining genuine approvals

**Approval 1 — L2 Exclusion Authority: APPROVED.** L2 is LLM-based contextual screening, orchestrated and validated by Python. L2 may Exclude only when the requirement is explicitly configured as an exclusion-eligible contextual requirement, the evidence conclusively establishes that the requirement is unmet, the decision is supported by the configured policy and documented evidence, and Python validation confirms the decision is permitted. Uncertainty, ambiguity, insufficient evidence, or an unsupported inference must result in Defer, not Exclude. L2 must not invent mandatory requirements or exclusion criteria; a numerical experience mismatch alone is not sufficient grounds for exclusion. L1 remains the deterministic hard-exclusion stage. Every L1 PASSED opportunity must proceed to L2 and receive a completed L2 result — Pass, Exclude, or Defer. An L2 Exclude is a completed L2 result; it does not bypass L2.

**Approval 2 — Evaluation Matrix and Not Suitable Basis: APPROVED.** Weak Technical Alignment + Weak Experience Eligibility = Weak Match, not Not Suitable. Weak Match maps to Further Review. Insufficient Evidence remains distinct; missing information alone must never result in Not Suitable. The primary Not Suitable route is a conclusive mandatory eligibility barrier under §3.2. The independent fundamental-mismatch/substantial-conflict route is permitted in V1 only if `job-evaluation.md` defines sufficiently explicit criteria; on review it does not, so that route is deferred for V1 and is not enabled. The LLM must not invent rejection criteria or use subjective impressions as grounds for Not Suitable. A numerical experience mismatch alone is not sufficient grounds for exclusion. The recommendation mapping is unchanged: Strong Match → Recommended; Potential Match → Further Review; Weak Match → Further Review; Insufficient Evidence → Further Review; Not Suitable → Not Recommended.

**Approval 3 — Identity Closure and Material Unresolved Records: APPROVED.** Every raw listing has exactly one disposition: Linked to a confirmed opportunity, Ambiguous, or Unidentified. A raw listing may be closed without linking it to an opportunity only when a valid, documented closure reason exists, such as a confirmed duplicate of an existing opportunity, confirmed irrelevant or out of scope, invalid/non-job record, or explicitly withdrawn/no longer a job. A resolved identity is linked to a confirmed opportunity using reliable evidence. A potentially relevant ambiguous or unidentified listing must remain unresolved until reliably resolved or validly closed. Source unavailability alone must never close a potentially relevant identity ambiguity; it remains an open/deferred review. Material unresolved records must remain visible and prevent a run from being marked Completed. Irrelevant, invalid, confirmed duplicate, and out-of-scope records may be closed with documented reasons and do not block Completed. Keep the simple V1 model: `raw_listings`, `opportunities`, `opportunity_sources`, and `identity_reviews`; no identity graph or elaborate resolution framework. Reporting must distinguish raw listings, distinct confirmed opportunities, open identity reviews, and material unresolved records; these counts must not be conflated.

**Approval 4 — Schema v2, Historical Backfill, and URL Display: APPROVED.** Recorded 2026-12-10. Tracker: 32 columns total — existing columns 1–22 retained verbatim in their existing positions; appended columns 23–32 are Record Source, Screening Outcome, Screening Note, Technical Alignment, Experience Eligibility, Overall Suitability, Experience Flexibility, Recommendation, Employer Attribution, and Evaluation Status. Run History: 24 columns total — existing columns 1–20 retained verbatim in their existing positions; appended columns 21–24 are Record State, Coverage Summary, Screening Counts, and Recommendation Counts. Field ownership: 28 Overall Suitability is authoritative for assessment; 14 Suitability is a legacy compatibility field, not a strict one-to-one mirror; 15 Confidence is a display summary of authoritative confidence; 16–20 are explanatory/research summaries; 26–29 are display summaries of authoritative evaluation dimensions; 30 Recommendation is final-only; 31 Employer Attribution is a display/structured summary; 32 Evaluation Status governs preliminary versus final authority. Reports and filters must use 28; if 14 and 28 differ, 28 wins and the mismatch is logged. Screening mapping: `Retain` means L1 PASSED plus L2 Pass and proceeds to detailed evaluation; it is not Recommended. L2 completed Exclude → `Exclude`; L2 completed Defer → `Defer`; L2 pending, not started, failed, interrupted, or invalid output → `Not Evaluated`. A failed or incomplete L2 must never be written as a completed `Defer` or `Retain`. Historical Tracker: remain Sheets-only; original 22 values unchanged; appended sentinels are Record Source `Legacy`, Screening Outcome `Not Evaluated`, Screening Note `Unknown`, Technical Alignment `Not Evaluated`, Experience Eligibility `Not Evaluated`, Overall Suitability `Not Evaluated`, Experience Flexibility `Not Established`, Recommendation `Not Established`, Employer Attribution `Unknown`, and Evaluation Status `Not Evaluated`. Date Discovered, Application Status, and Notes remain protected; legacy Suitability and URL display values are not semantically remapped or decomposed. Historical Run History: original 1–20 values unchanged; appended sentinels are Record State `Legacy v1`, Coverage Summary `Unknown`, Screening Counts `Unknown`, and Recommendation Counts `Unknown`; no historical row count is asserted. New records: Record Source `JobQuest`; Record State `Current v2`; Recommendation `Not Established` before a final recommendation; Screening Outcome `Not Evaluated` before a valid L2 decision. Migration safety: additive columns only; full backup; protected-field and base-hash verification; idempotent audit manifests; no destructive rollback; separate authorization for local PostgreSQL migrations and live Google Sheets changes. This is approval of the design only and does not authorize implementation, database objects, migrations, Google Sheets changes, Gmail, provider/Apify/LLM/URL-verification/employer-research calls, or other live operations.

**Approval 5 — Gmail Pilot: APPROVED.** Recorded 2026-12-10. This approves the Gmail pilot design and pilot policy only. 1. Pilot duration: the first 3 live JobQuest runs. 2. Recipient: the single approved recipient only, configured via
   `JOBQUEST_GMAIL_APPROVED_RECIPIENT` and validated when sending is enabled. 3. Authorization: one bounded authorization covering a maximum of 3 reports. 4. Frequency: maximum one report per live run. 5. Before each send, validate the recipient and report contents. 6. Do not send reports for Failed runs or reports containing unexpected or sensitive information without review. 7. After the third pilot report or the third live pilot attempt, automatically disable Gmail sending while retaining its implementation and configuration for future reactivation. 8. Google Sheets remains the primary opportunity tracker. Implementation note: the pilot period is the first 3 live runs; the send authorization is capped at 3 reports; auto-disable occurs when the third pilot report is sent; if fewer than 3 reports are sent within the pilot period, Gmail remains bounded by the 3-report cap and any further send requires explicit review. This approval does not authorize implementation, Gmail configuration changes, credential changes, email sending, Google Sheets changes, external provider calls, or live operations. Gmail implementation/configuration may be retained for future reactivation only under separate authorization.

Remaining pending approvals (none):

No approval items remain. Gmail is approved as Approval 5; implementation, configuration changes, and live sending remain separately gated.

No separate approval is needed for the B, C, F, or G wording if accepted as clarifying corrections; they preserve the existing architecture and requirements.
