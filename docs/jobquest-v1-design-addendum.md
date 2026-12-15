# JobQuest V1 Design Addendum

Status: Design-only. This addendum refines the consolidated blueprint (sections 0–15) for a practical V1. It does not replace the blueprint. No source, prompt, configuration, skill, reference, database object, migration, plugin state, Google Sheet, Gmail, provider, Apify, URL-check, LLM, or other external operation was performed. The uncommitted `_load_project_env` change in `scripts/jobquest_cli.py` remains exactly as found.

Labels used below:
- **[E]** Established requirement or existing contract that must be preserved.
- **[V1]** Recommended V1 design choice.
- **[A]** Genuinely requires your explicit approval.
- **[Deferred]** Safe to defer beyond V1.

## 1. V1 design principles and explicit simplifications

### 1.1 Objective

JobQuest is a personal job-discovery and research assistant. Its V1 job is to help one candidate find genuinely relevant opportunities, assess technical alignment, experience eligibility, transferable experience and possible employer flexibility using contextual LLM reasoning, research employers and verify links when useful or necessary, record useful opportunities and assessments in Google Sheets, and support a repeatable, configurable workflow that can later serve other candidates. **[E]**

The V1 architecture is: existing Python CLI/plugin orchestration, existing discovery adapters and planner, a focused Python evaluation/verification layer, PostgreSQL as the system of record, and the existing Google Sheets tracker. Hermes provides reasoning and contextual assessment; Python provides deterministic logic, validation, persistence, recovery and reporting. **[V1]**

### 1.2 Principles

- Prefer the simplest architecture that reliably supports the product goals. Do not add a framework, queue, event bus, distributed transaction system, or enterprise data platform because they are theoretically useful. **[V1]**
- Preserve the core requirements: contextual LLM-based experience evaluation; professional-versus-project experience distinctions; meaningful employer-flexibility assessment; source provenance; sensible deduplication; and reliable Sheets reporting. **[E]**
- L1 handles deterministic, explicitly configured hard exclusions with unambiguous evidence. L2 handles contextual interpretation of descriptions, responsibilities, technical expectations, experience requirements and ambiguous information. **[V1]**
- Do not exclude merely because advertised experience is higher, a title contains Senior/Lead/Architect, technologies are missing, salary is missing, or a description is incomplete. An explicitly configured hard requirement may justify exclusion only when it is genuinely applicable and the evidence is unambiguous; otherwise L2 should assess or defer. **[E/V1]**
- Only Retain opportunities proceed to detailed evaluation. Research and URL verification are triggered or required, not performed indiscriminately. **[E/V1]**
- Ranking uses final persisted assessments only, with an explainable ordering. No numerical scores, weights, quotas or hidden cutoffs. **[E]**
- Google Sheets remains the primary human-facing tracker. Gmail remains optional. A third worksheet is not added without approval. **[E]**
- Offline end-to-end testing on the existing dataset must precede any live pilot. **[E]**

### 1.3 Explicit V1 simplifications

| Area | V1 choice | Why it is sufficient |
|---|---|---|
| Persistence | One PostgreSQL database, one schema, one application role, ordinary versioned SQL migrations, plain SQL plus a small repository layer. | Supports history, constraints, coverage and recovery without distributed infrastructure. |
| Identity | Raw listings, confirmed opportunities, source relationships, and a small ambiguous/unidentified review record. No identity graph or elaborate resolution engine. | Covers the required provenance and accountability without speculative merging. |
| L1/L2 | Config-driven rule evaluation plus one contextual LLM screening stage. No separate complex rule engine. | Keeps deterministic exclusions explicit while moving interpretation to L2. |
| References | A single deterministic context builder with a small stage map; hashes recorded where useful. No elaborate manifest/dependency framework. | Delivers relevant reference content to the LLM with fail-closed missing-reference handling. |
| LLM reliability | Minimal call states and intent/response persistence; no event sourcing or distributed transactions. | Prevents most duplicate calls and preserves completed work on resume. |
| Evaluation | Preliminary/final versions, simple supersession, and final-authority rules. No multi-stage state machine. | Distinguishes history from the currently authoritative assessment. |
| Reporting | Additive columns to the existing 22/20 schemas; separate Sheets/Gmail validation; mandatory checklist. | Preserves existing records and user-managed fields while reflecting the real workflow. |

### 1.4 Component-objective check

Every proposed component must materially support at least one JobQuest objective: relevant discovery, contextual experience evaluation, employer/link verification, useful Sheets records, or a repeatable workflow. If a component only adds theoretical generality, defer it. **[V1]**

## 2. Resolutions to issues A–K

### A. Clarify the L1/L2 boundary **[V1]**

L1 is deterministic Python and should not interpret ambiguous narrative. It may apply explicitly configured hard exclusions only when the evidence is structured and unambiguous: for example, an exact configured employment-type or industry rule, or a structured field that clearly matches an explicit hard requirement. If determining that a role matches an excluded profile requires reading and interpreting responsibilities, that is an L2 contextual decision.

L2 receives the normalized job information, candidate/policy context and reference packet. It assesses role relevance, technical relevance, experience compatibility, responsibilities and geographic eligibility. L2 may produce Exclude only under the approved exclusion-authority model: for an explicitly configured candidate requirement, with conclusive evidence, reason codes and confidence. If evidence is not conclusive, L2 must return Defer. Uncertainty is not exclusion. **[E/V1]**

Titles, missing keywords, missing technologies, numerical experience mismatches, incomplete descriptions and missing salary information are prohibited automatic exclusion reasons. A title or keyword match is a discovery/attention signal, not a hard exclusion. **[E]**

The simplest defensible model is L1 hard exclusions plus L2 exclusions only for explicitly configured candidate requirements, with Python validating the rule ID, requirement binding, evidence and prohibited reasons. If you prefer the absolute simplest V1, L1-only exclusion with L2 allowed to Defer is defensible but will defer more explicit contextual requirements. This is an approval item (Section 6). **[A]**

No separate complex rule engine is proposed. A small configured rule list and a deterministic Python evaluator are sufficient. **[V1]**

### B. Evaluation matrix and eligibility barrier **[V1; approval for matrix details in Section 6]**

The full 4×4 matrix, mandatory eligibility-barrier override, recommendation mapping, evidence-type rules and ranking methodology are in Section 3. The key boundary is that Experience Eligibility is assessed against the specific requirement and evidence type. A Strong Experience Eligibility must not be inferred from projects, internships, open-source work or transferable experience when the requirement is mandatory professional software engineering employment and the employer has not explicitly accepted an alternative. Employer-confirmed acceptance of an alternative is a separate, requirement-specific signal; it can make a barrier non-blocking only when it actually addresses that requirement. **[E]**

### C. Ranking **[V1; details in Section 3]**

Ranking is a deterministic, explainable ordering of final persisted assessments. It uses ordinal categories and documented tie-breakers, not scores or quotas. Insufficient Evidence is not presented as a confident recommendation; it is presented as Further Review/needs more information. Not Suitable is Not Recommended and is not ranked as an active opportunity. **[V1]**

### D. Evidence-quality handling **[V1]**

Handle four evidence cases explicitly: complete job description, partial description, snippet-only listing, and missing description. A complete description supports a full assessment. A partial or snippet-only description supports only a limited assessment: use Insufficient Evidence or Further Review, lower confidence, and record limitations. Missing description may trigger retrieval from the linked company/career page or official role information when available; if retrieval fails or remains insufficient, keep the limitation and do not upgrade the assessment. **[E/V1]**

The LLM must not make strong conclusions from insufficient evidence. It should record what was available, what is missing, and why the conclusion is limited. Research or additional retrieval is triggered when missing information materially affects the assessment. **[E]**

Before enabling a source, establish its permitted and practical access method. Do not assume unrestricted scraping or API access. Existing target sources are Naukri, Indeed, Cutshort, Wellfound, Instahyre, Hirist, Hasjob, Turing, and We Work Remotely. Do not redesign adapters or provider mechanics without a demonstrated dependency. If a source is blocked, quota-limited, or unavailable, record that coverage gap and continue with permitted sources where appropriate. **[E]**

### E. Simple identity reconciliation **[V1]**

Keep the raw-listing/confirmed-opportunity distinction. Each raw listing should have exactly one identity disposition: Linked to a confirmed opportunity, Ambiguous, or Unidentified. Count raw listings and distinct confirmed opportunities separately. **[E/V1]**

- **Linked:** the raw listing is associated with a confirmed opportunity through a reliable key (canonical URL, source posting ID, or a conservative combined-evidence match). Every linked raw listing retains its source relationship.
- **Ambiguous:** evidence supports more than one plausible opportunity, or is insufficient to choose safely. Keep the raw listing and a review record with the reason, candidate opportunity reference(s), evidence, and resolution status. Do not merge speculatively. If later evidence resolves the identity, update the disposition and link; otherwise it remains ambiguous.
- **Unidentified:** there is not enough evidence to associate the raw listing with a confirmed opportunity. Keep it as a raw listing with `identity_status=unidentified`; do not create a speculative opportunity. If later evidence resolves it, update the disposition.

A simple data model is sufficient: `raw_listings`, `opportunities`, `opportunity_sources`, and `identity_reviews` for ambiguous cases. No graph database or elaborate alias framework is needed. **[V1]**

Material unresolved identity work: any ambiguous or unidentified raw listing that could represent a relevant opportunity for the candidate and lacks a valid closure. A raw listing may be closed without linking it to an opportunity only with a valid, documented closure reason: confirmed duplicate of an existing opportunity; confirmed irrelevant or out of scope; invalid/non-job record; or explicitly withdrawn/no longer a job. A resolved identity is linked to a confirmed opportunity using reliable evidence. Source unavailability alone must never close a potentially relevant identity ambiguity; it remains an open/deferred review. Open, potentially relevant records without valid closure are material and prevent a Completed claim. Records closed with a valid reason are not material. This keeps unresolved work visible without making every noisy raw record an endless blocker. **[E]**

The historical 1,360 raw records are ingested as raw listings. The 1,138 legacy count is the old deduplication output, not a verified opportunity count. The new identity run produces a reconciliation report: raw count, confirmed opportunities, merges/splits, ambiguous, unidentified, unresolved/material, and closure reasons. Do not treat 1,138 as truth. The 30 Tracker evaluation records are a separate reporting population and are not discovery raw listings. **[E]**

### F. URL verification edge cases **[V1]**

Keep three separate concepts: URL accessibility, listing activity, and application destination. **[E]**

- **URL not provided:** record `Not provided`/unknown for all three; this is not an endless pending task. The limitation is recorded. If the URL is essential to reporting or verification, the evaluation may be Further Review/Insufficient Evidence, but processing can complete with an explicit limitation.
- **URL not checked:** record `Not checked` with the reason. A pre-submission checklist requires either an attempt or a documented reason; otherwise the run is Partial, not silently complete. Do not retry indefinitely.
- **URL inaccessible:** accessibility `Inaccessible`; activity `Unknown` unless other evidence confirms inactivity; application destination `Unreachable`/unknown. Record the attempt, timestamp and evidence. Inaccessibility may be temporary; do not infer inactivity from one failed request.
- **URL blocked/challenged:** accessibility `Blocked or challenged`; activity and application destination `Unknown`. This is inconclusive, not proof the listing is invalid. Record the blocker; do not treat it as a confirmed inactive/closed listing.
- **Accessible but activity unknown:** accessibility `Reachable`; activity `Unknown`; application destination `Unknown`/not provided. This is not invalid. If activity is material and unresolved, record the limitation and use Further Review/Insufficient Evidence as appropriate.
- **Listing confirmed inactive:** activity `Inactive/Closed/Expired`; application destination `Not accepting/Closed` where evidenced. Keep the opportunity for history/review if useful, but it is not presented as an active recommendation. If a verified replacement exists, update only with documentation and preserve the original reference where possible.
- **Application destination verified:** application destination `Accepting` only when the application page/flow is reachable and explicitly accepting, with evidence. This is separate from listing activity. A reachable URL alone is not verified acceptance.

Use a small verification record with attempts, methods, timestamps, HTTP/blocker evidence, and the three statuses. Avoid elaborate state machines. Blocked/CAPTCHA/network-guard results are inconclusive, not negative proof. Missing URLs are not pending forever. **[E/V1]**

### G. Experience-flexibility derivation **[V1]**

Preserve two independent evidence systems: employer flexibility evidence (five values) and acceptance of alternative experience/qualifications (four values). Tie evidence to the exact requirement/aspect it addresses. Record source, scope, applicability, directness/strength, original classification, derived three-value classification, contrary flag, and provenance. **[E/V1]**

An employer accepting equivalent qualifications must not automatically be read as accepting project experience instead of professional software engineering employment. For example: explicit acceptance of equivalent qualifications applies to the qualification requirement; it does not automatically satisfy a mandatory professional-software-employment requirement. Explicit acceptance of projects/internships/portfolios applies to the project/portfolio requirement; it does not automatically satisfy a requirement for professional employment. Context-dependent or unclear acceptance remains Uncertain/Not Established for the relevant requirement. **[E]**

V1 should store per-requirement evidence and derive a classification per requirement. Keep the original classifications and never overwrite them. A small evidence array/record with a `requirement_key` and `aspect` is sufficient; no elaborate evidence ontology. If evidence conflicts across aspects, preserve per-aspect results and a conflict note; do not let one aspect's supporting evidence overwrite another aspect's contrary evidence. The derived classification is Confirmed Flexible, Potentially Flexible, or Not Established. **[V1]**

### H. Preliminary/final evaluation semantics **[V1]**

- **Latest preliminary:** most recent PRELIMINARY evaluation for the opportunity/candidate/policy. It is history/audit and may be shown as preliminary, but it is not the final recommendation.
- **Latest final:** most recent FINAL evaluation. It is authoritative only when its finalization status is FINALIZED.
- **Currently authoritative for reporting:** latest FINAL with `FINALIZED`; if none, latest PRELIMINARY clearly labeled `PRELIMINARY`; if none, no evaluation/Not Evaluated. A pending or blocked final does not become authoritative; the preliminary remains labeled preliminary and the run is Partial/Failed as appropriate.

Versioning/supersession should be simple: each new evaluation gets an incrementing version and a `supersedes` link; old rows remain. A new preliminary does not replace a finalized final. A new final supersedes the prior final when finalized. If new evidence invalidates a final, supersede it and create a new evaluation through the normal preliminary/final path as appropriate. Avoid extra state: use `stage`, `is_current`, `finalization_status`, `supersedes_id`, and `evaluated_at`. **[V1]**

### I. Reference-pack and Hermes integration **[V1]**

Do not assume Hermes loads every reference simply because it is linked from SKILL.md. Use the simplest reliable mechanism compatible with the existing plugin/CLI setup: a deterministic context builder, exposed as a small Hermes tool or CLI operation, that reads the actual reference files and returns an assembled context packet.

Implementation shape:
- A small stage map (in Python or a small YAML) lists the required references per stage. L2 uses the screening/normalization/identity sections of discovery-workflow, the experience/alternative/flexibility sections of job-evaluation, configuration, and safety. Preliminary/final evaluation uses job-evaluation, employer-research, configuration, the evaluation portion of discovery-workflow, and safety. Employer research uses employer-research, job-evaluation, configuration, and safety. URL verification is primarily Python; no LLM is needed unless interpreting specific evidence.
- The builder validates that SKILL.md and required references exist, reads their actual content, and assembles delimited sections with a short mandatory-rules block. It does not silently omit required content. If a required reference or section is missing, it fails closed and returns an error; Hermes stops that reasoning step and records the failure/Partial state. **[E/V1]**
- The LLM receives the packet content as part of its context, clearly delimited, with task-specific instructions and the output schema. The model does not need to browse for references. External research tools may be used for evidence, not for reference discovery. **[V1]**
- Record a packet ID/hash, included file versions/hashes, skill/policy/candidate/prompt/model versions, input/output hashes, and packet size where useful. A simple hash check is enough for V1. If a used reference changes, mark dependent evaluations for review/re-evaluation rather than silently reusing old results. A full section-level dependency graph is deferred. **[V1]**
- Enforce a configurable context-size budget. If the selected content exceeds it, prefer section-level extraction or the most relevant sections; if mandatory content cannot fit, fail closed and require explicit expansion. Do not silently truncate mandatory instructions. **[V1]**
- Protection against silent omission: the builder includes a mandatory-rules completeness checklist and verifies required references/sections before returning the packet. The tool result includes the checklist and included/excluded list. **[V1]**

This avoids an elaborate manifest framework while making reference delivery explicit and testable. **[V1]**

### J. Simplified operational reliability **[V1]**

Retain only the minimum needed to avoid duplicate LLM calls, preserve completed work, recognize uncertain external operations, and avoid blind retries.

- LLM calls: persist intent before invocation and the response immediately after receipt. Minimal states: `INTENT_PERSISTED`, `IN_FLIGHT`, `SUCCEEDED`, `FAILED`, `INTERRUPTED/UNCERTAIN`, `INVALID_OUTPUT`. Use a unique idempotency key where supported. Unknown cost is null/unknown, never zero. Reconcile uncertain calls where the provider supports request lookup/idempotency; otherwise do not blind-retry—require reconciliation or explicit approval, and record the uncertainty/cost risk. Invalid output: one focused correction attempt, then mark Not Evaluated/Partial and require review. **[E/V1]**
- Caching/resume: use current persisted evaluations/versions as the primary cache. L1 needs no LLM. L2 runs only for non-L1-hard-excluded confirmed opportunities. Evaluation runs only for Retain without a valid current final. Final runs when new/enriched evidence is available or required. Research/URL verification runs only when triggered/required. This suppresses most repeated calls without a full cache framework. A simple cache table can be added if repeated unchanged scopes are observed. **[V1]**
- Run recovery: persist run/stage status, attempts, pending/failed/blocked work, and external-operation intents. Resume without repeating completed work. Crash after L1 -> skip L1; after preliminary -> resume research/verification/final; after a Sheets write before Run History -> reconcile/read back, do not blind-retry. Repeat the same run ID must not duplicate records/calls; a new run may add a Run History record. Use a simple run lock/unique run ID; no distributed transaction infrastructure. **[V1]**
- External Sheets/Gmail: persist intent before the API call and the response after. Sheets upserts are naturally idempotent by job ID/URL; Run History needs a run-ID guard; Gmail send needs dedupe/read-back and explicit retry/approval. On uncertainty, reconcile via read-back/list where supported; otherwise mark UNCERTAIN and require manual/reconciliation approval. Do not promise exactly-once unless the provider guarantees it. **[E/V1]**
- Cost controls: screening first; no evaluation for non-Retain; no research/verification without a trigger/requirement; budget guard; dry-run zero calls; unknown cost not zero. Record actual/estimated cost and provenance. **[V1]**

No event sourcing, distributed transactions, elaborate state machines, or unnecessary infrastructure. **[V1]**

### K. Data protection **[V1]**

Use proportionate local-project safeguards, not an enterprise security programme.

- Candidate profile/resume: treat as private. Store only what is needed for evaluation, with access restricted to the local application/OS user. Do not commit private profiles or credentials. The resume remains the primary document; JobQuest must not modify it. **[E]**
- LLM request/response records: prefer storing structured outputs, hashes, and metadata by default. If full text must be retained for audit, mark it private/restricted, limit retention, and avoid logging full prompts/responses. Do not log secrets or unnecessary personal data. **[V1]**
- Employer research: store sources/URLs and findings relevant to the opportunity; avoid unrelated personal data or speculative company information. **[V1]**
- Credentials/API keys: environment/secret manager or ignored local config; never in source, logs, plugin state, or committed files. Rotate if exposed. **[E]**
- Database backups/logs: restrict access, encrypt backups at rest where practical, test restore, and apply a simple retention policy. Redact sensitive fields from logs; do not log full resumes, LLM prompts, or secrets. **[V1]**
- Plugin state and Sheets: they contain opportunity/candidate data; protect them like the database. Do not create a third worksheet or send Gmail without authorization. **[E]**

## 3. Complete evaluation matrix and ranking methodology

### 3.1 Complete matrix

Rows are Technical Alignment. Columns are Experience Eligibility. Cells are Overall Suitability, subject to the mandatory eligibility-barrier override in 3.2.

| Technical Alignment \ Experience Eligibility | Strong | Moderate | Weak | Insufficient Evidence |
|---|---|---|---|---|
| **Strong** | Strong Match | Potential Match | Weak Match* | Insufficient Evidence |
| **Moderate** | Potential Match | Potential Match | Weak Match* | Insufficient Evidence |
| **Weak** | Weak Match* | Weak Match | **Weak Match** | Insufficient Evidence |
| **Insufficient Evidence** | Insufficient Evidence | Insufficient Evidence | Insufficient Evidence | Insufficient Evidence |

\* Subject to the mandatory eligibility-barrier override. A cell is not a final answer if a genuinely mandatory requirement is categorically unmet.

The matrix is deterministic and uses no numerical scores. It is a starting mapping; the LLM's evidence, requirement priority, alternative-acceptance evidence, and professional-versus-project analysis determine whether the mapped category is appropriate. **[V1]**

### 3.2 Mandatory eligibility-barrier override

A mandatory eligibility-barrier override can change any cell to **Not Suitable** only when all of the following are true:

1. The requirement is genuinely mandatory and explicitly stated (not inferred, preferred, ambiguous, or merely a typical expectation).
2. The candidate's documented record categorically fails that requirement after assessing the actual responsibilities, scope, technical expectations, and accepted alternatives.
3. The failure is not plausibly satisfiable through an alternative that the employer explicitly accepts. If alternatives could plausibly satisfy the requirement, uncertainty is outcome-determinative: use Insufficient Evidence, Defer, or Further Review rather than Not Suitable.
4. The evidence supports the barrier, and confidence is recorded separately. A categorical barrier can support Not Suitable even with limited evidence, but low confidence must be explicit.

Examples: a mandatory licence/certification/eligibility condition that is categorically absent; a mandatory professional-software-employment requirement that the candidate categorically does not meet and the employer has not accepted project/internship/equivalent experience. A numerical years mismatch alone is not a barrier. A preferred/ambiguous requirement is not. If the requirement is not genuinely mandatory, or ambiguity remains, no override is applied. **[E]**

### 3.3 Evidence type and employer acceptance

- **Technical capability:** what the candidate can do, from professional work, projects, internships, open-source, training, or transferable experience.
- **Professional software engineering experience:** actual employment responsibilities. Projects/internships/OSS/transferable experience do not automatically equal professional software employment.
- **Projects, internships, OSS, transferable experience:** may demonstrate capability and may satisfy a requirement that is specifically about that experience, but they do not automatically replace a mandatory professional-employment requirement.
- **Employer-confirmed acceptance:** explicit acceptance of an alternative for the exact requirement. It can make a barrier non-blocking only when it addresses that requirement. Acceptance of equivalent qualifications is not automatically acceptance of project experience in place of professional employment.
- Experience Eligibility is the eligibility judgment for the requirement, not a proxy for the amount of professional experience. Record evidence type alongside the category. **[E]**

### 3.4 Recommendation mapping

| Overall Suitability | Final recommendation |
|---|---|
| Strong Match | Recommended |
| Potential Match | Further Review |
| Weak Match | Further Review |
| Insufficient Evidence | Further Review |
| Not Suitable | Not Recommended |

A confirmed mandatory eligibility barrier maps to Not Recommended. The independent fundamental-mismatch/substantial-conflict route is deferred for V1 unless `job-evaluation.md` is confirmed to define it sufficiently explicitly; it is not enabled by default. There are no quotas and no recommendation targets. **[V1]**

### 3.5 Simple, explainable ranking

Use only final persisted assessments. Ranking is a display order, not a score.

1. **Overall Suitability tier:** Strong Match first; then Potential Match; then Weak Match; then Insufficient Evidence. Not Suitable is separated as Not Recommended and is not ranked as an active opportunity.
2. **Experience flexibility for the key requirement:** Confirmed Flexible > Potentially Flexible > Not Established. This is a tie-breaker, not a penalty: Not Established means unknown, not negative. It should not override a materially better suitability tier.
3. **Evidence completeness/confidence:** Complete/high confidence > Partial/medium > Snippet-only/low. Use this to order further-review items when suitability is otherwise equal.
4. **Employer research findings where relevant:** explicit acceptance/flexibility that resolves a material uncertainty can move an item within its suitability tier; otherwise it is neutral. Contrary evidence is already reflected in suitability/eligibility, not used as a hidden score.
5. **Stable deterministic tie-breaker:** opportunity ID (or canonical URL) ascending. Exact ties are broken deterministically; do not leave the order ambiguous.

Store `rank` and `rank_basis` (for example: “Overall Suitability; key-requirement flexibility; evidence completeness; opportunity_id”). Ranking must be reproducible from persisted final data. No weights, cutoffs, or hidden formula. **[V1]**

Presentation:
- **Recommended:** Strong Match.
- **Further Review — assessed:** Potential Match and Weak Match.
- **Further Review — needs more information:** Insufficient Evidence.
- **Not Recommended:** Not Suitable; keep for history/review if useful, but do not present as an active recommendation.

This preserves the three final recommendation categories while making information-poor items visible and distinguishable. **[V1]**

## 4. Clarified workflow and state semantics

### 4.1 Workflow **[V1]**

1. Discovery and incremental persistence: existing planner/adapters execute; completed tasks/pages/batches commit raw listings and run state incrementally. Preserve partial/failed/blocked work. **[E/V1]**
2. Normalization and identity: normalize, derive keys, resolve high-confidence identity, create/update opportunities and source relationships, retain ambiguous/unidentified records, and reconcile counts. **[E/V1]**
3. L1 screening: deterministic hard rules only, with unambiguous evidence. Every confirmed opportunity gets one current L1 result. **[E]**
4. L2 screening: contextual LLM screening for non-L1-hard-excluded opportunities; L2 may Exclude only under the approved configured-requirement model; otherwise Retain/Defer/Not Evaluated. Uncertainty -> Defer. **[E/A]**
5. Preliminary evaluation: Retain only; exact categories; evidence gaps; research/verification triggers. **[E]**
6. Triggered employer research and URL verification: only when useful/necessary; three independent URL statuses; blocked/inconclusive handling. **[E]**
7. Final evaluation and recommendation: derive/update final from enriched evidence; final becomes authoritative when finalized; pending/failed triggered work keeps preliminary labeled and run Partial/Failed. **[V1]**
8. Ranking: deterministic order from final persisted assessments. **[V1]**
9. Reporting and checklist: additive Sheets projection, separate Sheets/Gmail validation, mandatory checklist against actual persisted records and post-write Sheets. **[E]**
10. Status: Completed/Partial/Failed per 4.3; offline acceptance before live pilot. **[E]**

### 4.2 Screening and evaluation state semantics

| Artifact | Current record | Authoritative? | Notes |
|---|---|---|---|
| L1 result | One current L1 per opportunity/candidate/policy; historical retained | L1 stage result | HARD_EXCLUDED -> final Exclude; PASSED -> L2; NOT_EVALUATED -> final Not Evaluated. |
| L2 result | One current L2 when L1=PASSED; historical retained | L2 stage result | Exclude only under approved configured-requirement model; uncertainty -> Defer. |
| Final screening decision | Exactly one current final per opportunity/candidate/policy; historical/superseded retained | Authoritative screening outcome | Derived from current L1/L2; Not Evaluated for pending/unfinished processing, not exclusion. |
| Preliminary evaluation | Latest PRELIMINARY; historical retained | Not final | Shown as preliminary; may identify gaps/triggers and a provisional recommendation labeled provisional. |
| Final evaluation | Latest FINAL; historical retained | Authoritative only when FINALIZED | Pending/blocked final does not become authoritative; run Partial/Failed. |
| Ranking | Based on final persisted assessments | Display order only | No scores/quotas; final-only. |

A valid Defer with evidence/reason/confidence is completed screening and does not automatically make the run Partial. It is not evaluated. Not Evaluated or pending/unfinished processing is not a completed screening decision. **[E]**

### 4.3 Run status semantics **[E]**

- **Completed:** all mandatory processing, coverage, reconciliation, and quality checks pass; confirmed population reconciled; no material unresolved identity work; 100% L1; L2 for every non-L1-hard-excluded confirmed opportunity; one current final decision per confirmed opportunity/candidate/policy; every Retain has a completed final evaluation; triggered research/URL verification complete as required; ranking complete; checklist passes; Sheets validation passes; Gmail either completed/authorized or explicitly disabled/out of scope with a separate valid status.
- **Partial:** material work remains pending, deferred for processing, failed, unresolved, or otherwise incomplete. Includes any Retain pending/failed final evaluation, triggered research/verification pending/failed, required URL verification not attempted or not checked without documented reason, L2 Not Evaluated due to interruption, material unresolved identity, checklist failure that does not invalidate all results, or partial Sheets write.
- **Failed:** fundamental integrity, data-loss, unrecoverable errors, missing required schema/references preventing a trustworthy result, or security/credential failure affecting integrity. Transient errors are normally Partial, not Failed.
- A recorded processing failure/pending evaluation for a Retain is not successful completion. A valid Defer is not automatically Partial. Not Evaluated/pending prevents Completed. Deferred/Not Evaluated remain visible. **[E]**

### 4.4 External operations

Sheets/Gmail writes use intent/response persistence and read-back reconciliation where supported. Uncertain operations are marked UNCERTAIN, not success. Sheets upserts are idempotent by job ID/URL; Run History uses a run-ID guard; Gmail send needs dedupe/read-back and explicit retry/approval. No exactly-once promise unless the provider guarantees it. **[E/V1]**

## 5. Simplified implementation phases

1. **Design approval.** Settle the genuine approvals in Section 6; freeze the V1 scope, config keys, schemas and policies. Exit: explicit approval and a frozen short scope list. **[E]**
2. **PostgreSQL and persistence foundation.** Create/apply ordinary migrations; add connection/transaction helpers, `raw_listings`, `opportunities`, `opportunity_sources`, `identity_reviews`, runs/stages, minimal LLM/external call records, and the reference context tool. Add an optional discovery persistence hook. Ingest/backup the existing 1,360 raw records and produce the identity/reconciliation report; do not treat 1,138 as verified. Exit: migrations up/down/rollback, constraints, backup/restore, identity dispositions, counts reconcile, existing 433 tests pass. **[V1]**
3. **L1 screening.** Implement configured hard rules only, unambiguous evidence checks, prohibited-reason guardrails, reason codes, one-current-L1, and derivation to final/Not Evaluated. Exit: all L1 outcomes, prohibited reasons never exclude, 100% L1 coverage, idempotency. **[E]**
4. **L2 contextual screening.** Add the LLM/prepare/persist path, reference context, schema/evidence/rule validation, one-current-L2, final decision derivation/supersession, minimal call ledger and uncertain handling. Exit: fake-LLM success/invalid/duplicate/uncertain, no L2 for L1-excluded, coverage, resume/no repeats. L2 exclusion only under the approved model. **[E/A]**
5. **Preliminary evaluation, research, and URL verification.** Implement Retain-only preliminary evaluation, exact categories, professional-versus-project evidence, per-requirement flexibility evidence, attribution, triggered research, and the three URL statuses. Exit: exact taxonomies, evidence types, contrary/conflict preservation, separate URL statuses, blocked not invalid, preliminary/final versioning. **[E]**
6. **Final evaluation and ranking.** Implement final derivation/update, finalization authority, supersession, recommendation mapping, and deterministic ranking with stored rank/basis. Exit: final authoritative when finalized; pending/failed keeps preliminary labeled and run Partial/Failed; ranking reproducible; no scores/quotas. **[V1]**
7. **Google Sheets reporting and checklist.** Implement additive schema v2, PostgreSQL-to-Sheets projection, counts/status derivation, separate Sheets/Gmail validation, mandatory checklist, and the approved 30-row preservation/backfill with Unknown/Not Evaluated/Not Established. Exit: base 22/20 preserved, 30 rows preserved, user-managed fields untouched, sync-success-not-completion, checklist blocks mandatory failures, counts equal PostgreSQL. **[E]**
8. **Offline end-to-end acceptance.** Full pipeline with fake LLM/Sheets/HTTP, reference context, crash/resume, idempotency, uncertain external operations, cost limits, partial sources, checklist failures, and sync-only success. Use the existing dataset/backup as fixtures; no live calls/writes. Exit: all new and 433 existing tests pass; Section 4 acceptance criteria and Section 6 approvals are satisfied. **[E]**
9. **Separately authorized live pilot.** Only after offline acceptance and explicit live approval. Small monitored runs; backups/rollback; optional Gmail pilot per approval; no applications/contact actions. Exit: operational acceptance and explicit continue/adjust/disable-Gmail decision. **[E]**

Do not combine unrelated phases. The live pilot remains separate and authorized. **[E]**

## 6. Approval record and decisions still requiring approval

### Approval 1 — L2 Exclusion Authority: APPROVED

L2 is LLM-based contextual screening, orchestrated and validated by Python.

- LLM/Hermes: interprets job requirements in the context of the candidate profile; evaluates responsibilities, technical expectations, experience requirements, accepted alternatives, and available employer-flexibility evidence; applies the approved contextual screening policy; returns Pass, Exclude, or Defer with supporting evidence, applicable configured rule IDs, reasoning, and confidence.
- Python: supplies the validated candidate profile, job information, policy, instructions, and relevant evidence; validates the structured output, permitted decision, configured rule IDs, evidence references, and required fields; rejects invalid or unsupported decisions; persists results and controls workflow progression.
- L2 may return Exclude only when: (1) the requirement is explicitly configured as an exclusion-eligible contextual requirement; (2) the available evidence conclusively establishes that the requirement is unmet; (3) the decision is supported by the configured policy and documented evidence; and (4) Python validation confirms that the decision is permitted.
- Uncertainty, ambiguity, insufficient evidence, or an unsupported inference must result in Defer, not Exclude. L2 must not invent mandatory requirements or exclusion criteria. A numerical experience mismatch alone is not sufficient grounds for exclusion.
- L1 remains the deterministic hard-exclusion stage. Every L1 PASSED opportunity must proceed to L2 and receive a completed L2 result. An L2 Exclude is a completed L2 result; it does not bypass L2.

### Approval 2 — Evaluation Matrix and Not Suitable Basis: APPROVED

The approved evaluation policy is:

1. Weak Technical Alignment + Weak Experience Eligibility = Weak Match, not Not Suitable.
2. Weak Match maps to Further Review.
3. Insufficient Evidence remains a distinct outcome. Missing information alone must never result in Not Suitable.
4. The primary Not Suitable route is a conclusive mandatory eligibility barrier under §3.2.
5. The independent fundamental-mismatch/substantial-conflict route is permitted in V1 only if the existing authoritative `.agents/skills/jobquest/references/job-evaluation.md` defines sufficiently explicit criteria. Otherwise, the route is deferred for V1.
6. The LLM must not invent rejection criteria or use subjective impressions as grounds for Not Suitable.
7. A numerical experience mismatch alone is not sufficient grounds for exclusion.
8. Preserve the recommendation mapping: Strong Match → Recommended; Potential Match → Further Review; Weak Match → Further Review; Insufficient Evidence → Further Review; Not Suitable → Not Recommended.

The independent mismatch route is not silently enabled. On review, `job-evaluation.md` defines the Not Suitable category but does not provide sufficiently explicit operational criteria for a standalone fundamental-mismatch/substantial-conflict determination, so that route is recorded as deferred for V1. Not Suitable in V1 therefore rests on the conclusive mandatory eligibility-barrier override. The matrix Weak/Weak cell is Weak Match; the recommendation mapping is unchanged.

### Approval 3 — Identity Closure and Material Unresolved Records: APPROVED

The approved identity rules are:

1. Every raw listing has exactly one disposition: Linked to a confirmed opportunity, Ambiguous, or Unidentified.
2. A raw listing may be closed without linking it to an opportunity only when a valid, documented closure reason exists, such as: confirmed duplicate of an existing opportunity; confirmed irrelevant or out of scope; invalid/non-job record; or explicitly withdrawn/no longer a job.
3. A resolved identity is linked to a confirmed opportunity using reliable evidence.
4. A potentially relevant ambiguous or unidentified listing must remain unresolved until it is reliably resolved or validly closed.
5. Source unavailability alone must never close a potentially relevant identity ambiguity; it remains an open/deferred review.
6. Material unresolved records must remain visible and prevent a run from being marked Completed.
7. Irrelevant, invalid, confirmed duplicate, and out-of-scope records may be closed with documented reasons and do not block Completed.
8. Keep the simple V1 identity model: `raw_listings`, `opportunities`, `opportunity_sources`, and `identity_reviews`. Do not introduce an identity graph or elaborate resolution framework.
9. Reporting must distinguish raw listings, distinct confirmed opportunities, open identity reviews, and material unresolved records; these counts must not be conflated.

### Approval 4 — Schema v2, Historical Backfill, and URL Display: APPROVED

Recorded 2026-12-10. The approved design is documented in `docs/jobquest-v1-approval-4-proposal.md`.

- Tracker: 32 columns total. Existing columns 1–22 are retained verbatim in their existing positions. Appended columns 23–32 are: Record Source; Screening Outcome; Screening Note; Technical Alignment; Experience Eligibility; Overall Suitability; Experience Flexibility; Recommendation; Employer Attribution; Evaluation Status.
- Run History: 24 columns total. Existing columns 1–20 are retained verbatim in their existing positions. Appended columns 21–24 are: Record State; Coverage Summary; Screening Counts; Recommendation Counts.
- Field ownership: 28 Overall Suitability is authoritative for assessment; 14 Suitability is a legacy compatibility field, not a strict one-to-one mirror. 15 Confidence is a display summary of authoritative confidence. 16–20 are explanatory/research summaries. 26–29 are display summaries of authoritative evaluation dimensions. 30 Recommendation is final-only. 31 Employer Attribution is a display/structured summary. 32 Evaluation Status governs preliminary versus final authority. Reports and filters must use 28; if 14 and 28 differ, 28 wins and the mismatch is logged.
- Screening mapping: `Retain` means L1 PASSED plus L2 Pass and proceeds to detailed evaluation; it is not Recommended. L2 completed Exclude → `Exclude`; L2 completed Defer → `Defer`; L2 pending, not started, failed, interrupted, or invalid output → `Not Evaluated`. A failed or incomplete L2 must never be written as a completed `Defer` or `Retain`.
- Historical Tracker: remain Sheets-only. Original 22 values remain unchanged; appended sentinels are Record Source `Legacy`; Screening Outcome `Not Evaluated`; Screening Note `Unknown`; Technical Alignment `Not Evaluated`; Experience Eligibility `Not Evaluated`; Overall Suitability `Not Evaluated`; Experience Flexibility `Not Established`; Recommendation `Not Established`; Employer Attribution `Unknown`; Evaluation Status `Not Evaluated`. Date Discovered, Application Status, and Notes remain protected. Legacy Suitability and URL display values are not semantically remapped or decomposed.
- Historical Run History: original 1–20 values remain unchanged. Appended sentinels are Record State `Legacy v1`; Coverage Summary `Unknown`; Screening Counts `Unknown`; Recommendation Counts `Unknown`. No historical row count is asserted.
- New records: Record Source `JobQuest`; Record State `Current v2`; Recommendation `Not Established` before a final recommendation; Screening Outcome `Not Evaluated` before a valid L2 decision.
- Migration safety: additive columns only; full backup; protected-field and base-hash verification; idempotent audit manifests; no destructive rollback; separate authorization for local PostgreSQL migrations and live Google Sheets changes.

This is approval of the design only. It does not authorize implementation, database objects, migrations, Google Sheets changes, Gmail, provider/Apify/LLM/URL-verification/employer-research calls, or other live operations.

### Approval 5 — Gmail Pilot: APPROVED

Recorded 2026-12-10. This approves the Gmail pilot design and pilot policy only.

1. Pilot duration: the first 3 live JobQuest runs.
2. Recipient: the single approved recipient only, configured via
   `JOBQUEST_GMAIL_APPROVED_RECIPIENT` and validated when sending is enabled.
3. Authorization: one bounded authorization covering a maximum of 3 reports.
4. Frequency: maximum one report per live run.
5. Before each send, validate the recipient and report contents.
6. Do not send reports for Failed runs or reports containing unexpected or sensitive information without review.
7. After the third pilot report or the third live pilot attempt, automatically disable Gmail sending while retaining its implementation and configuration for future reactivation.
8. Google Sheets remains the primary opportunity tracker.

Implementation note: the pilot period is the first 3 live runs, and the send authorization is capped at 3 reports. Auto-disable occurs when the third pilot report is sent or the third live pilot attempt is consumed. If fewer than 3 reports are sent within the pilot period, Gmail remains bounded by the 3-report cap and any further send requires explicit review; this does not expand the pilot.

This approval does not authorize implementation, Gmail configuration changes, credential changes, email sending, Google Sheets changes, external provider calls, or any live operations. Gmail implementation/configuration may be retained for future reactivation only under separate authorization.

### Remaining pending approvals (none)

No approval items remain. Gmail is approved as Approval 5; implementation, configuration changes, and live sending remain separately gated.

Other choices have sensible V1 defaults and do not need separate approval unless you disagree: L1/L2 boundary; minimal LLM states; context-builder mechanism; ranking tie-breakers; URL statuses; flexibility per-requirement derivation; data-protection defaults; and phase sequencing.

## 7. Items deliberately deferred beyond V1

- **Distributed transaction/event-sourcing infrastructure:** V1 uses short transactions, intents, and recovery; a full event ledger is unnecessary for one user. Deferred unless reliability failures prove otherwise.
- **Redis/queue/worker cluster:** not needed for a single-user synchronous/short-lived workflow.
- **Identity graph or elaborate resolution engine:** raw/opportunity/source/review tables are sufficient for V1.
- **Elaborate reference manifest/dependency graph:** a stage map, hashes, and simple invalidation are sufficient; section-level dependency analysis can be added if reference churn becomes frequent.
- **Numerical scoring/ML suitability models:** prohibited by the product requirements; deterministic ordinal mapping is preferable.
- **Automated applications, recruiter/employer contact, or resume modification:** outside JobQuest's advisory boundary.
- **Third worksheet, full Gmail automation, or multi-candidate/multi-tenant platform:** beyond V1 scope; Gmail is a limited pilot.
- **Advanced employer-research automation or deep company profiling:** V1 triggers research only when materially relevant; extensive profiling is deferred.
- **Real-time monitoring/continuous scraping or unrestricted workarounds for access restrictions:** V1 uses existing adapters/contracts and records access limits; bypass attempts are deferred and unsafe.
- **Comprehensive analytics/dashboards:** Sheets and Run History are sufficient for V1 review.

## 8. Readiness assessment

Yes. The refined V1 design is sufficiently clear to begin implementation. All five design approvals — Approval 1 — L2 Exclusion Authority, Approval 2 — Evaluation Matrix and Not Suitable Basis, Approval 3 — Identity Closure and Material Unresolved Records, Approval 4 — Schema v2, Historical Backfill, and URL Display, and Approval 5 — Gmail Pilot — are recorded as APPROVED. No approval items remain. All other choices have recommended defaults, and the existing assets/contracts remain the base. No implementation, live run, migration, provider call, URL check, LLM call, Sheets write, Gmail configuration change, or email send should occur until the separate offline acceptance/live-pilot gates and any implementation authorization are satisfied.
