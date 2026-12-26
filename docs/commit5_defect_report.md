# Commit 5 defect report

Status: **Commit 5 historical reproduction record. D1/D2 were resolved in Commit 7 with production fixes and passing commit7 regression tests; this report preserves the original reproductions and is not a current-status claim.**

This report records defects reproduced by Commit 5 regression coverage. The tests
use synthetic JSON persistence only. They do not call a model, provider, external
service, live Sheets/Gmail integration, or the production PostgreSQL database.

## D1 — `assessment_status` reports a remaining assessment without an opportunity ID

**Severity:** Medium (reporting/accounting inconsistency).

**Affected behavior:** `assessment_status` can report
`counts.remaining_assessments == 1` while
`counts.remaining_assessment_opportunity_ids == []` when the remaining work is an
unresolved provisional identity reconciliation.

**Reproduction:** `tests/test_commit5_invariant_offline.py::
test_reporting_defect_remaining_assessment_count_without_opportunity_ids` was
marked `xfail(strict=True)` in the historical Commit 5 tree because the desired
reporting contract failed. Running that historical tree with `--runxfail` reached
the reproduction assertions and failed only at the contract assertion:

```text
assert current["counts"]["remaining_assessment_opportunity_ids"] == []
# passes: the list is empty

assert current["counts"]["remaining_assessment_opportunity_ids"] != []
# fails: [] != []
```

**Observed fixture:**

- Two raw listings: one normal `Report Backend Engineer` at Globex, and one
  identity-less `Engineer` at Acme with no URL/source posting ID.
- The fixture seeds two existing `Engineer` / Acme candidates so the ambiguous
  raw has candidate matches.
- `prepare` reports one scoped opportunity ID, `declared_unique_count == 2`,
  `remaining_assessments == 2`, and one L2 plus at least one identity work item.
- Submitting a terminal assessment for the scoped opportunity yields
  `terminal_assessments == 1`, `remaining_assessments == 1`, and
  `remaining_assessment_opportunity_ids == []`.
- The status contains one or more `IDENTITY_RECONCILIATION` work items with
  status `UNRESOLVED_IDENTITY`; in the small reproduction, the status contains
  two such items after submission, but the remaining-assessment count is still
  one and the opportunity-ID list is empty.

**Why it matters:** A consumer that follows the opportunity-ID list cannot find
the remaining work, even though the count says one assessment remains. The same
inconsistency can make Tracker/Run History reporting appear to have no remaining
assessment while the status says one remains. This is not concealed: the test is
an explicit strict xfail and this report preserves the reproduction.

**Proposed correction (applied in Commit 7):** include unresolved provisional/work-item IDs in `remaining_assessment_opportunity_ids`, set `remaining_assessments` to that list length, and include `identity_reconciliation:<opportunity_id>` entries in `required_submission_ids` for unresolved identity work items. The production status path now uses `AssessmentWorkItem` rows rather than only scope opportunity IDs. The commit7 regression `tests/test_commit7_d1_d2_offline.py::test_d1_multiple_unresolved_identities_remain_visible_and_block_completion` prepares one resolved opportunity plus two unresolved identities, submits the resolved opportunity, and asserts the two provisional IDs, remaining count 2, exactly two required submission IDs, and finalize rejection. The old strict xfail was removed and replaced by this passing test.

**Status:** Resolved in Commit 7; the original strict xfail no longer exists and no xfail remains in the D1/D2 regression set.

## D2 — Missing company is a scope-fatal instead of assessable insufficient information

**Severity:** Medium (scope-failure handling; may block otherwise usable runs).

**Affected behavior:** `prepare` rejects a raw listing with a missing company
with `INVALID_SCOPE` / `"raw listing is missing company"` instead of treating the
missing company as assessable insufficient information or as a scoped work item
with explicit missing data.

**Reproduction:** `tests/test_commit5_dedup_provenance_offline.py::
test_missing_company_is_assessable_instead_of_scope_fatal` was marked
`xfail(strict=False)` in the historical Commit 5 tree. Running that historical
test with `--runxfail` produced:

```text
AssertionError: {'code': 'INVALID_SCOPE', 'message': 'raw listing is missing company'}
assert False
```

**Why it matters:** A single missing company can make the entire scope fatal
rather than producing an assessable `INSUFFICIENT_INFORMATION` outcome (or an
explicit scoped work item with `missing_information`). The user's requirement is
that missing company names remain correctly accounted for, not that one field
invalidates the whole scope.

**Proposed correction (applied in Commit 7):** allow a missing company as an assessment input when title, URL and identity evidence are resolvable; map it to an assessable `SUITABLE`, `NOT_SUITABLE`, or `INSUFFICIENT_INFORMATION` outcome with explicit `missing_information`; if the missing company contributes to an unresolved identity, keep an `IDENTITY_RECONCILIATION` item; and keep missing title/malformed listings as invalid scope. The commit7 suite covers missing-company suitable (with empty company preserved on raw and opportunity), final not-suitable/barrier, incomplete identity unresolved, shared-URL duplicate provenance, in-memory parity, and final insufficient-information. The old non-strict xfail was replaced or expanded by these passing tests.

**Status:** Resolved in Commit 7; the old non-strict xfail no longer exists and no xfail remains in the D1/D2 regression set.

## Related observation under D1

The small D1 reproduction also showed that one ambiguous raw with multiple
candidate matches can produce more than one unresolved identity work item while
`remaining_assessments` remained one and the opportunity-ID list was empty.
Commit7 uses one resolved opportunity plus two unresolved identities and asserts
the two provisional IDs are returned, the remaining count is 2, the required
submission IDs are exactly the two `identity_reconciliation:<id>` entries, and
finalization is rejected. The mixed-scope test still asserts that
`remaining_work_items` equals the number of identity work items; it no longer
exposes an unresolved count/list divergence. The D1 issue is resolved.

## Test inventory and current results

- The historical Commit 5 focused suite recorded `11 passed, 1 skipped, 2 xfailed`; the two xfails have been removed by Commit 7.
- Commit 7 D1/D2 regression suite: **10 passed**.
- Broader Commit 5/7 offline set used for this closure: **32 passed, 1 skipped**.
- Full offline suite, default and isolated `HERMES_HOME` with PostgreSQL DSNs unset: **1099 passed, 28 skipped**.
- PostgreSQL integration suite against the historical disposable Commit 4/0008 database: **18 passed**; it was not rerun against the operational 0009 database because its fixture truncates application tables. The operational run's committed ledger, protections, finals, work items and reconciliation were read back directly.
- The full 1,108 submission test is opt-in and was not executed; default validation includes the 30 + 1,108 preparation/protection test and the 30 + 5 workflow/completion test.
- Plugin doctor reports 12 tools/0 hooks with a documented private-core import warning; Pyright reports 0 errors/0 warnings/0 informations.

## Defect summary

| ID | Original defect | Current regression test | Current result | Production change |
|---|---|---|---|---|
| D1 | `remaining_assessments` was 1 while `remaining_assessment_opportunity_ids` was empty for an unresolved provisional identity; `required_submission_ids` omitted identity items. | `test_d1_multiple_unresolved_identities_remain_visible_and_block_completion` in `tests/test_commit7_d1_d2_offline.py` | Passed; 10/10 commit7 D1/D2 tests pass. | Production status now includes provisional/work-item IDs and `identity_reconciliation:<id>` required submission IDs; old strict xfail removed. |
| D2 | Missing company made the whole scope `INVALID_SCOPE` instead of assessable insufficient information. | `tests/test_commit7_d1_d2_offline.py` missing-company suite; old `test_missing_company_is_assessable_instead_of_scope_fatal` also passes. | Passed; no xfail remains. | Production permits missing company when title/URL/identity are resolvable; incomplete identity remains unresolved; missing title/malformed remains invalid. |

No other Commit 5 test failures were observed. The xfails are gone; the current full offline suite is `1099 passed, 28 skipped`, and the Commit 7 D1/D2 suite is `10 passed`. The full 1,108 submission test remains opt-in and unexecuted; its synthetic payloads are not a live evaluation or historical ingestion.
