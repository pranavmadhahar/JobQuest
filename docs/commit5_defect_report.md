# Commit 5 defect report

Status: **known defects only; no production behavior was changed in this test-only commit.**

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
test_reporting_defect_remaining_assessment_count_without_opportunity_ids` is
marked `xfail(strict=True)` because the desired reporting contract currently
fails. Running it with `--runxfail` reaches the reproduction assertions and fails
only at the contract assertion:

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

**Proposed correction (not applied):** include unresolved provisional
opportunity IDs in `remaining_assessment_opportunity_ids`, or add a distinct
identity-reconciliation ID list and define `remaining_assessments` as the count
of that list, while keeping `remaining_work_items` aligned. Add a passing
status-level invariant test after the fix. This requires a separate production
change and approval.

**Status:** Open. Strict xfail; not a passing test. No production modification.

## D2 — Missing company is a scope-fatal instead of assessable insufficient information

**Severity:** Medium (scope-failure handling; may block otherwise usable runs).

**Affected behavior:** `prepare` rejects a raw listing with a missing company
with `INVALID_SCOPE` / `"raw listing is missing company"` instead of treating the
missing company as assessable insufficient information or as a scoped work item
with explicit missing data.

**Reproduction:** `tests/test_commit5_dedup_provenance_offline.py::
test_missing_company_is_assessable_instead_of_scope_fatal` is marked
`xfail(strict=False)`. Running it with `--runxfail` produces:

```text
AssertionError: {'code': 'INVALID_SCOPE', 'message': 'raw listing is missing company'}
assert False
```

**Why it matters:** A single missing company can make the entire scope fatal
rather than producing an assessable `INSUFFICIENT_INFORMATION` outcome (or an
explicit scoped work item with `missing_information`). The user's requirement is
that missing company names remain correctly accounted for, not that one field
invalidates the whole scope.

**Proposed correction (not applied):** allow a missing company as an assessment
input, map it to an assessable insufficient-information outcome with explicit
missing data, and do not auto-exclude the opportunity. Alternatively, introduce
an explicit scope policy for missing company. This requires a separate production
change and approval.

**Status:** Open. Non-strict xfail; not a passing test. No production modification.

## Related observation under D1

The small D1 reproduction also shows that one ambiguous raw with multiple
candidate matches can produce more than one unresolved identity work item while
`remaining_assessments` remains one and the opportunity-ID list is empty. This is
the same reporting/accounting inconsistency; the additional identity work items
are not separately counted in `remaining_assessments` or in
`remaining_assessment_opportunity_ids`. The mixed-scope test asserts that
`remaining_work_items` equals the number of identity work items, which exposes
the divergence between `remaining_assessments` and the work-item list.

## Test inventory and known non-passes

- Commit 5 focused suite: **11 passed, 1 skipped, 2 xfailed**.
  - One opt-in skip: full 1,108 submission
    (`test_historical_30_plus_1108_full_completion_opt_in`), not executed by
    default and not authorized.
  - One strict xfail: D1 (reporting defect).
  - One non-strict xfail: D2 (missing-company scope fatal).
  - Both are known defects, not passing coverage.
- Full suite, both `HERMES_HOME` configurations:
  **904 passed, 21 skipped, 2 xfailed**.
- PostgreSQL integration suite against the disposable Commit 4 database:
  **18 passed**.
- The 1,108 historical protection test is included in default validation and
  completes the preparation/protection phase; the full 1,108 submission test
  remains opt-in and was not executed.

## Defect summary

| ID | Defect | Test | Current result | Production change |
|---|---|---|---|---|
| D1 | `remaining_assessments` is 1 while `remaining_assessment_opportunity_ids` is empty for an unresolved provisional identity | `test_reporting_defect_remaining_assessment_count_without_opportunity_ids` | strict xfail (reproduced with `--runxfail`) | None applied; proposed correction needs approval |
| D2 | Missing company makes the whole scope `INVALID_SCOPE` instead of assessable insufficient information | `test_missing_company_is_assessable_instead_of_scope_fatal` | non-strict xfail (reproduced with `--runxfail`) | None applied; proposed correction needs approval |

No other Commit 5 test failures were observed. The two xfails are intentional
known-defect records, not ignored failures: D1 is strict and D2 is non-strict.
