# JobQuest Development and Completion Rules

**Status:** Project development rules\
**Purpose:** Ensure JobQuest is completed through disciplined,
evidence-based implementation, integration, execution and
validation---not repeated redesign or isolated feature development.

## 1. Overriding objective

The overriding objective is to complete and validate one integrated
JobQuest workflow:

**Discovery → durable persistence → contextual assessment → career
intelligence → reporting → delivery → reconciliation and recovery.**

All development, testing, troubleshooting, prioritisation and technical
decisions must advance this objective.

JobQuest is an existing product with substantial implementation already
in place. The default approach is to inspect and reuse existing
capabilities, not recreate them.

## 2. Core development principles

1.  **Reuse before rebuilding.** Inspect existing code, schemas, tools
    and integrations before proposing replacements.
2.  **Diagnose before changing.** Establish the actual root cause and
    supporting evidence before modifying code or data.
3.  **Fix the smallest real problem.** Prefer the minimum correction
    that resolves a demonstrated defect.
4.  **Integrate continuously.** Validate how each capability connects to
    the next; do not treat isolated component success as product
    completion.
5.  **Test before declaring success.** Code presence, configuration,
    successful unit tests and status flags are not proof of operational
    completion.
6.  **Preserve established decisions.** Do not reopen or redesign
    settled architecture, safeguards or product boundaries without
    evidence of a defect or an explicit change request.
7.  **Avoid speculative work.** Do not add features, abstractions,
    tables, frameworks or production-style complexity unless necessary
    to meet a demonstrated requirement.
8.  **Keep the work focused.** Historical-data recovery and future
    enhancements are separate workstreams unless explicitly brought into
    the current objective.

## 3. Product boundaries and established decisions

-   JobQuest is a focused, candidate-controlled, on-demand
    career-intelligence assistant.
-   Hermes is the runtime and supervisory agent; JobQuest owns its
    career-domain workflows, persistence, orchestration, validation,
    recovery and reporting.
-   Do not introduce a separate JobQuest LLM adapter, provider-selection
    or model-management layer.
-   Preserve the existing authorization, security, production and
    external-integration safeguards. Verify them when relevant; do not
    repeatedly redesign or reimplement them.
-   Resume Intelligence v1 is read-only. It uses existing candidate,
    opportunity, assessment and research evidence. It must not trigger
    unnecessary discovery or reassessment, or automatically modify the
    canonical resume/profile.
-   JobQuest does not submit applications, contact recruiters, make
    hiring decisions or autonomously recruit.
-   Evidence-backed reasoning is mandatory. Outputs must distinguish
    evidence, inference, uncertainty and unavailable information.
-   Assess experience contextually: responsibilities, technical
    expectations, mandatory requirements, transferable experience,
    projects and evidenced employer flexibility. Do not use
    years-of-experience or keyword matching as a substitute for
    contextual evaluation, and do not assume flexibility without
    evidence.

## 4. Root-cause analysis rules

For every identified gap or defect:

1.  State the observed behaviour and the evidence establishing it.
2.  Classify it as one of:
    -   implementation defect;
    -   integration or workflow defect;
    -   data-quality or data-retention defect;
    -   deployment or migration gap;
    -   configuration or environment issue;
    -   operational failure;
    -   unverified capability (no defect established yet).
3.  Identify when and where it originated, if evidence permits.
4.  Identify the design decision, omission, dependency or execution step
    that caused it.
5.  Identify which existing test should have detected it and why that
    test did not.
6.  Determine whether the same cause affects other components or
    workflow stages.
7.  Propose the smallest corrective action.
8.  Define the test and observable evidence that will prove the
    correction.

Do not present hypotheses as confirmed causes. Mark unknowns explicitly
and investigate only what is needed to decide the next action.

## 5. Mandatory workflow and phase gates

Work through the following phases in order. A phase is complete only
when its exit criteria are supported by evidence. A phase gate must not
be passed merely because code exists or tests pass.

### Phase 1 --- Environment and schema

-   Inspect the current repository, branch, worktree, plugin and
    configuration.
-   Use the existing readiness inventory; do not repeat broad audits
    without a specific unanswered question.
-   Establish a clean, disposable integration database.
- Apply and verify the repository's required migrations (currently
    0001–0009, confirmed on the disposable 0009 database).
-   Investigate known test-data or ledger inconsistencies sufficiently
    to determine whether they are fixture artefacts or implementation
    defects.
-   Confirm the plugin is using the intended configuration and database.

**Exit evidence:** clean integration environment, expected schema,
working plugin/configuration, and no unexplained state that invalidates
the test.

### Phase 2 --- Discovery and durable persistence

Validate the real handoff:

`jobquest_search → discovery results → jobquest_prepare_assessment → PostgreSQL`

Verify: - all discovered records are passed to preparation; - raw
listings, canonical opportunities, source links, provenance and
assessment work items are correctly persisted; - duplicates and identity
conflicts are handled without silently losing opportunities or source
provenance; - descriptions and retained evidence are adequate for
meaningful assessment; - incomplete, ambiguous, blocked or failed
records remain visible and recoverable.

**Exit evidence:** every discovered opportunity is either persisted and
ready for assessment or explicitly accounted for with a nonterminal
status and reason.

### Phase 3 --- Assessment

Use the existing assessment pipeline. Verify: - L1 does not bypass
required L2 or final assessment; - screening decisions are not mistaken
for canonical final assessments; - every unique in-scope opportunity
receives the required contextual assessment; - technical fit,
responsibilities, experience expectations, mandatory requirements,
transferable experience, projects and employer flexibility are assessed
using evidence; - the canonical outcomes are Suitable, Not Suitable or
Insufficient Information; - pending, failed, deferred, blocked, invalid
and unresolved states are not silently converted into successful
terminal outcomes; - protected and previously finalised assessments are
handled correctly.

**Exit evidence:** every in-scope opportunity has a valid final result
or an explicitly reconciled outstanding state. Scope and result counts
agree with the underlying records.

### Phase 4 --- Career intelligence

Validate the existing implementations:

-   **Employer Intelligence:** useful employer research, provenance,
    evidence and clear limitations.
-   **Career Decision Support:** meaningful comparisons, priorities,
    trade-offs and recommendations grounded in JobQuest evidence.
-   **Resume Intelligence:** useful resume-to-opportunity insights using
    existing evidence, remaining read-only and avoiding unnecessary
    discovery or reassessment.

**Exit evidence:** each capability produces an accessible, meaningful
output, or explicitly records why an output could not be produced.

### Phase 5 --- Reporting and delivery

Validate the actual operations:

-   generate and inspect the Excel workbook; verify contents and file
    integrity;
-   synchronize the existing Google Sheets Tracker and accurately
    reconcile Run History;
-   preserve user-owned spreadsheet data and existing ownership
    boundaries;
-   execute authorised Gmail delivery with the correct validated
    attachment;
-   verify delivery outcomes and safe retry behaviour.

Database completion must not be treated as proof that external
publication or delivery succeeded.

**Exit evidence:** workbook validation, Sheets reconciliation and Gmail
outcome are supported by actual operation results and records.

### Phase 6 --- Recovery, reconciliation and complete acceptance

Verify: - declared scope against discovered and persisted scope; -
unique opportunities against duplicates and source records; - work items
against actual assessment results; - protected and newly assessed
work; - pending, failed, blocked and unresolved obligations; -
intelligence and delivery obligations; - recovery after interruption and
safe replay; - completion ledger and final report against underlying
records and actual external outcomes.

Then execute the complete workflow again after corrections to
demonstrate that all capabilities work together.

**Exit evidence:** the end-to-end acceptance criteria in Section 10 are
satisfied, or every remaining limitation is explicitly documented and
the run is not falsely declared complete.

## 6. Testing rules

Use complementary levels of testing:

1.  **Component tests** verify individual functions and capabilities.
2.  **Integration tests** verify data handoffs and interactions between
    components and systems.
3.  **End-to-end acceptance tests** execute the complete workflow from
    discovery through final reconciliation and delivery.

Rules: - A passing component test does not establish integration
success. - A passing integration test does not establish complete
workflow success. - Synthetic fixtures must not be represented as real
operational execution. - Use controlled, representative data and actual
configured integrations where the test objective requires them. - Add
regression coverage for each confirmed defect. - When a fix affects a
shared dependency or workflow contract, rerun the relevant downstream
integration tests and the complete acceptance workflow as appropriate. -
Keep test environments and test data clearly distinguished from
production.

## 7. Evidence and truthful status

For every phase and material operation, record as applicable:

-   run identifier and execution scope;
-   input received and its provenance;
-   operation/tool executed;
-   output produced and its location or identifier;
-   records persisted or updated;
-   validation performed and result;
-   errors, retries, limitations and unresolved work;
-   external publication or delivery outcome;
-   recovery/reconciliation evidence.

Do not infer success from: - code or configuration being present; - a
tool returning without an exception; - a run or stage status alone; -
ledger arithmetic alone; - synthetic tests alone; - an attempted
external write without confirmation.

Use precise status language: implemented, tested, executed, verified,
blocked, failed, not attempted or unverified. Do not conflate these
states.

## 8. Defect correction and change management

For each confirmed defect:

1.  Record the root cause and affected workflow stages.
2.  Identify the smallest correction.
3.  Reuse the existing architecture and interfaces.
4.  Implement only the necessary change.
5.  Add or update regression tests.
6.  Run relevant tests and inspect the resulting evidence.
7.  Review the complete diff for unintended changes.
8.  Commit separately using an appropriate conventional commit type
    (`fix`, `feat`, `chore`, `docs`, `test`, etc.).
9.  Update relevant documentation only when the behaviour, contract or
    operating procedure changes.
10. Continue from the last passed phase gate; do not restart completed
    work without a reason.

Do not push commits until the changes have been reviewed and are ready
under the established Git workflow.

## 9. Execution discipline

-   Be execution-oriented. Do not stop after producing another broad
    readiness report.
-   Do not repeat an investigation whose answer is already established
    in the current evidence.
-   Ask only the questions necessary to resolve a genuine ambiguity or
    obtain required authorisation.
-   Do not make the user reapprove routine investigation or testing in a
    disposable integration environment.
-   Respect existing safeguards and approval requirements for production
    and external actions.
-   If blocked, state the exact blocker, evidence, minimum action needed
    and whether other independent work can proceed.
-   Report phase progress concisely: executed, passed, failed/blocked,
    evidence, correction and next gate.
-   Do not expand scope to historical recovery, speculative enhancements
    or unrelated refactoring.

## 10. Definition of Done

The current JobQuest completion objective is achieved only when the
complete workflow has been demonstrated with evidence:

1.  Discovery completed and all results accounted for.
2.  Opportunities and provenance durably persisted.
3.  Every unique in-scope opportunity assessed or explicitly reconciled.
4.  Employer Intelligence validated.
5.  Career Decision Support validated.
6.  Resume Intelligence validated.
7.  Excel workbook generated and validated.
8.  Google Sheets Tracker synchronized and Run History reconciled.
9.  Gmail delivery and the correct attachment verified where delivery is
    required and authorised.
10. Recovery, retry and idempotency behaviour validated.
11. Final reconciliation and completion reporting agree with underlying
    records and external outcomes.
12. A complete end-to-end run demonstrates that the capabilities work
    together.

If a required obligation remains pending, failed, blocked or unverified,
do not report overall completion. Report the exact remaining obligation.

## 11. First action under these rules

Use the existing readiness inventory and current repository state.
Identify the immediate blockers to Phase 1 and Phase 2, then proceed
with clean integration-environment validation and a controlled
discovery-to-persistence execution.

Do not return another general audit in place of execution. Do not
rebuild existing capabilities. Report evidence, correct demonstrated
defects and advance through the phase gates towards the complete
end-to-end acceptance run.

**Guiding rule: Finish and prove the JobQuest that already exists. Reuse
first, diagnose precisely, change minimally, integrate continuously and
declare completion only on evidence.**
