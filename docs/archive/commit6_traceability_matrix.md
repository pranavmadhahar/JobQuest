# Commit 6 Traceability Matrix

**Commit subject:** `docs: document complete-assessment invariant, completion semantics, and historical 1,108 procedure`

**Status:** Documentation-only changes prepared for review. The commit is **not staged, committed, or pushed**; it is awaiting explicit approval. No commit was made for this working set.

**Commit plan:** Commits 1–5 were the implementation/verification commits; Commit 6 is the final documentation commit of the approved six-commit plan.

**Boundaries for Commit 6 at the time:** no production code, migration, schema, or runtime-behavior changes; no historical processing, external discovery, live Sheets/Gmail operation, or production database change; D1 and D2 had not yet been fixed; the full 1,108 submission test remained opt-in and unexecuted; pre-existing working-tree changes were preserved. `_load_project_env` in `scripts/jobquest_cli.py` is present in HEAD from commit `0a64dcb` (36 insertions/0 deletions) and has no working-tree or staged diff. These are historical Commit 6 boundaries, not current closure status.

## 1. Historical Commit 6 changed files

| File | Purpose in Commit 6 | Key content |
|---|---|---|
| `README.md` | Current repository overview and operational limits | Ten plugin tools (three discovery, two Resume, five assessment); ten PostgreSQL migrations `0001`–`0008` with production recorded at `0004`; Doctor 10 tools; D1/D2 open; links to the new guide and this matrix; Sheets/Gmail/C8 historical evidence without presenting it as a live full run. |
| `docs/developer/assessment-completion-and-operations.md` | Current architecture/operations guide | The complete-assessment invariant; canonical terminal vs. pending/failed/blocked/unresolved states; L1 validation and L2 contextual screening; finalization gates, scope completeness, reconciliation, committed-row readback, and idempotency; the 30 + 1,108 historical procedure and dedup views; preparation/submission/finalization/status, batching/checkpoint/resume, partial/failed/completed semantics, database prerequisites; independent status dimensions and Sheets/Gmail compatibility; D1/D2 and opt-in limitations; commands and warnings. |
| `docs/archive/commit6_traceability_matrix.md` | This review matrix | Changed files, requirement-to-document/test map, validation results, defect/limitation status, review checklist, and commit/boundary state. |
| `docs/jobquest-v1-implementation-status.md` | Historical/superseded snapshot (retained locally; not part of this publication) | Adds a snapshot note, a pointer to the current architecture/operations guide, and a Commit 6 current-evidence line while preserving the 2026-12-19 historical rows. |
| `docs/developer/jobquest-v1-runner.md` | Runner/plugin path accuracy | Ten tool registrations instead of seven; migrations `0001`–`0008` with production at `0004`; current offline/PostgreSQL results (`904/21/2`, `11/1/2`, `18`); notes the 2026-12-18 evidence was at seven tools and the active gateway remains stale/unverified. |
| `docs/archive/commit5_defect_report.md` | Documentation correction for the Commit 5 defect report | Corrects D2's classification from strict to non-strict xfail in the reproduction, status, test inventory, and defect-summary table; D1 remains strict. No production behavior or test change. |

Six files are changed by Commit 6: the six rows above. No production code, migrations, schemas, fixtures, or runtime behavior are changed.

## 2. Requirement-to-documentation/test traceability

| Requirement | Implemented behavior / evidence | Documentation | Tests |
|---|---|---|---|
| **1. Core assessment invariant** | Every unique opportunity in declared scope receives an individual assessment; deduplication preserves raw provenance; no silent caps/top-N/relevance/early-stop bypass. Tests synthesize 30 protected + 1,108 new cases and assert reconciliation/scope completeness. | Guide §§2, 5, 6; README assessment paragraph; status matrix pointer | `tests/test_commit5_invariant_offline.py`; `tests/test_commit5_dedup_provenance_offline.py`; `tests/test_assessment_work_items_offline.py`; `tests/test_commit5_plugin_cli_reporting_offline.py`; full offline suite |
| **2. Canonical assessment outcomes** | `SUITABLE`, `NOT_SUITABLE` (evidence/rule), `INSUFFICIENT_INFORMATION` (missing information/significance); pending/failed/blocked/unresolved remain distinct and block finalization. | Guide §§2, 3; README assessment paragraph; D1/D2 section | `tests/test_commit5_l1_l2_offline.py`; `tests/test_completion_authority_offline.py`; full offline suite |
| **3. L1/L2 semantics** | L1 is validation, not a terminal exclusion; L2 contextual screening produces `RETAIN`/`EXCLUDE`/`DEFER`/`NOT_EVALUATED`; only `RETAIN` proceeds to detailed final evaluation; evidence/retry rules documented. | Guide §§2–4; README assessment paragraph; runner/plugin section | `tests/test_commit5_l1_l2_offline.py`; `tests/test_commit5_failure_recovery_offline.py`; full offline suite |
| **4. Completion semantics** | Finalization is the authorized completion path; deterministic gates, scope completeness, reconciliation, committed-row readback, and idempotency; a run cannot be `Completed` while unresolved assessment work remains. | Guide §§4, 6; README assessment paragraph; status matrix pointer | `tests/test_completion_authority_offline.py`; `tests/test_commit5_invariant_offline.py`; `tests/test_commit5_failure_recovery_offline.py`; `tests/test_assessment_postgres_integration.py`; `tests/test_assessment_work_items_postgres_integration.py`; `tests/test_jobquest_postgres_integration.py`; `tests/test_commit5_plugin_cli_reporting_offline.py` |
| **5. Historical 30 + 1,108 population** | 30 protected historical assessments + 1,108 new = 1,138 URL-unique records/declared unique; in the no-duplicate synthetic fixture the raw count is also 1,138; historical matching by exact assessment ID/reason; no reassessment or rediscovery; raw records, URL-unique records, and other dedup views distinguished. | Guide §5; README assessment/status paragraphs; status matrix historical section | `tests/test_assessment_work_items_offline.py::test_completion_ledger_accounts_for_30_protected_plus_1108_new`; `tests/test_commit5_dedup_provenance_offline.py`; full offline suite; PostgreSQL assessment/work-item suites |
| **6. Operational execution and recovery** | Preparation, submission, finalization, status inspection; safe batching/checkpoint/resume; partial/failed/completed semantics; PostgreSQL/migration prerequisites. | Guide §§6–7; runner operational notes; README migrations/operations; status matrix | `tests/test_commit5_failure_recovery_offline.py`; `tests/test_commit5_plugin_cli_reporting_offline.py`; full PostgreSQL integration suite (`18 passed`); offline suite |
| **7. Independent status dimensions and reporting** | Assessment, research, verification, enrichment, reporting, and synchronization are independent; PostgreSQL is operational persistence; Sheets base Tracker 22 / Run History 20 compatibility; Gmail safeguards and boundaries. | Guide §§7–8; README Sheets/Gmail/status dimensions; status matrix historical sections; runner plugin notes | `tests/test_commit5_plugin_cli_reporting_offline.py`; Gmail/CLI/planner tests; full offline suite; PostgreSQL integration suite |
| **8. Known defects and limitations (Commit 6 snapshot)** | Historical Commit 6 documented D1/D2 as open; full 1,108 submission opt-in; live gateway stale/unverified; production snapshot `0004` while then-repository head was `0008`. These statuses are superseded by current closure evidence below. | Historical guide/README/status/runner as of Commit 6 | Commit 5 defect report and historical xfail tests; see Commit 7 current closure section for resolution. |
| **Documentation quality / validation** | README/status/runner updated coherently; commands verified against the current CLI; warnings for historical/production use; links to related documents/tests; no code/migrations/schema/runtime changes. | New guide, this matrix, README, status pointer, runner corrections | `git diff --check`; Pyright 0; compileall; offline suite; focused Commit 5 suite; full PostgreSQL suite; CLI JSON smoke; link/path checks |

## 3. Commit 7 current closure evidence

- Default and isolated `HERMES_HOME` full offline suites, PostgreSQL integration DSNs unset: **1099 passed, 28 skipped** each.
- Commit 7 D1/D2 suite: **10 passed**; broader Commit 5/7 offline set: **32 passed, 1 skipped**; plugin/CLI focused set: **63 passed**.
- Pyright: **0 errors, 0 warnings, 0 informations**. Plugin validation passed; doctor: **12 tools, 0 hooks**, with private-core import compatibility warning at `plugins/hermes/tools.py:62`.
- Repository head and disposable database: schema `0009`; production remains recorded at `0004`. The 18-test PostgreSQL integration suite passed against the historical disposable 0008 database; it was not rerun against the operational 0009 database because its test fixture truncates application tables.
- D1 and D2 are resolved with production changes and passing tests; no D1/D2 xfails remain. The full 1,108 submission remains opt-in and was not executed.
- Controlled run `jq-step2-20261224t131500z`: Completed/COMPLETE, ledger COMPLETE, 1 protected + 3 newly assessed, 4 terminal assessments, 10/10 work items assessed; no completed record was modified during closure. Scope revision table has 0 rows for this original single scope; reconciliation metrics and ledger contain its scope ID/fingerprints. See `docs/developer/assessment-completion-and-operations.md` §1.6.
- No production database migration, external discovery, Sheets write, Gmail send/draft/OAuth refresh, gateway use, staging, commit, push or destructive cleanup occurred.

## 3. Historical Commit 6 validation results

| Check | Command / scope | Result |
|---|---|---|
| Diff whitespace | `git diff --check` | Clean |
| Static typing | Pyright configured scope | 0 errors |
| Syntax | `python -m compileall -q scripts plugins` | OK |
| Full suite, default active `HERMES_HOME` | `.venv/bin/pytest -q` with PostgreSQL integration DSNs unset | `904 passed, 21 skipped, 2 xfailed` |
| Full suite, isolated `HERMES_HOME` | `HERMES_HOME=$(mktemp -d /tmp/jobquest-isolated-XXXXXX) .venv/bin/pytest -q` with PostgreSQL integration DSNs unset | `904 passed, 21 skipped, 2 xfailed` |
| Focused Commit 5 suite | `.venv/bin/pytest -q tests/test_commit5_*.py` | `11 passed, 1 skipped, 2 xfailed` in 118.83s |
| Full PostgreSQL integration suite | `JOBQUEST_IT_DATABASE_URL` against a disposable PostgreSQL 0008 database | `18 passed` |
| CLI JSON smoke | `JOBQUEST_PERSISTENCE=json` minimal one-raw prepare/status/finalize | Prepare: `Partial`, total 1, remaining 1; status: `Partial`, remaining 1; finalize rejected while assessment work remains. This is a minimal smoke, not a 1,108 run. |
| Documentation links/references | 34 markdown links and 370 repo path references checked against the working tree | 0 missing links; 0 missing current paths; 6 historical retired references documented as removed; 0 trailing-whitespace lines |
| Database connectivity/migration check | `scripts.jobquest_db` connectivity/schema check and `scripts.migrate --check` against a disposable PostgreSQL 0008 database | `schema_version: "0008"`, `ok: true`, `schema_migrations: true`; `migration check: OK` |

The full 1,108 submission test remains opt-in and was not executed. Historical Commit 6 evidence used strict D1/non-strict D2 xfails; Commit 7 resolves both with production fixes and passing commit7 regression tests. Current closure evidence is below. The full suite and focused suite are the validation evidence for the documentation-only Commit 6 changes; no live discovery, model, Sheets write, Gmail send, or production database operation was performed here.

## 4. D1/D2 resolution and opt-in limitations

Commit 7 resolves D1 and D2 with production fixes and passing commit7 regression tests. The full 1,108 submission test remains opt-in and was not executed.

| Item | Current behavior | Status |
|---|---|---|
| **D1** | `assessment_status` includes unresolved provisional/work-item IDs in `remaining_assessment_opportunity_ids`, sets the count to that list length, and includes `identity_reconciliation:<id>` in `required_submission_ids`. Commit7 asserts two unresolved identities, count 2, two required IDs, and finalize rejection. | Resolved / passed; old strict xfail removed. |
| **D2** | Missing company is assessable when title/URL/identity are resolvable (suitable, not suitable, or insufficient information); incomplete identity remains unresolved; missing title/malformed remains invalid. Commit7 covers these outcomes. | Resolved / passed; old non-strict xfail replaced/expanded. |
| **Full 1,108 submission test** | Opt-in; default validation uses the 30 + 1,108 preparation/protection test and the 30 + 5 workflow/completion test. The full submission test has not been executed. | Opt-in / not executed. Do not describe as verified end-to-end. |
| **Live gateway** | Active profile has the plugin symlink enabled; doctor with `JOBQUEST_PLUGIN_ROOT` reports 12 tools/0 hooks with a documented private-core import warning; the long-lived gateway was not restarted, so loaded-tool state is unverified. | Documented limitation. No gateway restart or tool reload was performed. |
| **Production schema** | Repository head and disposable database are `0009`; production is recorded at `0004`. `0005`–`0009` are not applied to production by this closure. | Separate production migration/verification required. No production migration was run here. |

## 5. Review checklist

- [x] Commit 6 was documentation-only: README, new guide, new matrix, status snapshot/current-evidence note, runner corrections, and the D2 documentation correction.
- [x] Commit 7 adds production and test changes for D1/D2; they remain uncommitted, unstaged, unpushed and not cleaned.
- [x] D1/D2 are resolved with passing commit7 tests; no xfails remain.
- [x] Full 1,108 submission is documented as opt-in and unexecuted.
- [x] No historical processing, external discovery, live Sheets/Gmail, or production database operations.
- [x] Existing working-tree changes preserved; `_load_project_env` in `scripts/jobquest_cli.py` is clean against HEAD (introduced in commit `0a64dcb`, 36 insertions/0 deletions).
- [x] Commands in the new guide are current CLI/tool invocations, not invented.
- [x] New guide links related documents and tests; README/status/runner point to the current guide.
- [x] `git diff --check` clean; Pyright 0; compileall OK; offline/focused/PostgreSQL results recorded.
- [ ] Explicit user approval to stage and commit Commit 6.

## 6. Commit preparation state

- Working tree: documentation edits are present; no staging or commit performed.
- Staged files: none for Commit 6.
- Push: not performed.
- Existing work: preserved. `_load_project_env` in `scripts/jobquest_cli.py` is clean against HEAD; it was introduced in commit `0a64dcb` (36 insertions, 0 deletions). There is no unstaged or staged `_load_project_env` diff, and Commit 6 did not modify it.
- Next action after approval: verify the exact staged-path list, run the final documentation checks, and create Commit 6 with the specified subject and body. No commit exists yet.

## 7. Related documents

- [Assessment Completion and Operations](../developer/assessment-completion-and-operations.md) — current architecture/operations guide.
- V1 Implementation Status — historical/superseded implementation/status matrix (retained locally; not part of this publication).
- [V1 Implementation Plan](jobquest-v1-implementation-plan.md) — frozen product/technical baseline.
- [Commit 5 Traceability Matrix](commit5_traceability_matrix.md) — Commit 5 implementation/defect verification.
- [Commit 5 Defect Report](commit5_defect_report.md) — D1/D2 reproduction and status.
- [Runner Documentation](../developer/jobquest-v1-runner.md) — runner/plugin path, operations, and limits.
- [CLI Contract](../developer/cli-contract.md) — CLI operations and response contracts.
- [Source Adapter Contracts](../developer/source-adapter-contracts.md) — source/provider interfaces.
