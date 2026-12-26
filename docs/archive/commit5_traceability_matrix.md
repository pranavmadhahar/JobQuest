# Commit 5 requirement-to-test traceability matrix

Status: **historical test-only Commit 5 snapshot**. No production behavior changed in that commit. The matrix maps the approved Commit 5 requirements to the focused regression tests and PostgreSQL integration coverage as recorded at the time. D1/D2 were resolved later in Commit 7; current evidence is in the “Commit 7 current closure” section below.

## Result legend

- **Passed** — passed in the final focused or full offline run.
- **Skipped (opt-in)** — explicitly not executed by default; requires separate
  authorization.
- **xfailed (strict)** — intentional known-defect record; the test fails when
  run with `--runxfail` and is reported as xfailed in the default suite.
- **PG passed** — passed against the disposable Commit 4 PostgreSQL database.

## Requirement matrix

| Requirement | Acceptance criterion | Test file | Test | Result | Coverage notes |
|---|---|---|---|---|---|
| 1. Assessment invariant | Every unique opportunity in scope receives a valid terminal assessment or remains explicitly unresolved; no false completion. | `tests/test_commit5_invariant_offline.py` | `test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes` | Passed | 14 terminal opportunities plus one ambiguous raw; status is Partial, all 14 L2 items are ASSESSED, all terminal results are valid, and finalize is rejected because identity reconciliation is unresolved. |
| 1. Assessment invariant | Historical protection preserves existing assessments and scopes new work without rediscovery or reassessment. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_1108_protects_existing_and_scopes_new_work` | Passed | Synthetic 30 historical + 1,108 new preparation/protection coverage; existing protected IDs remain unchanged; new work is scoped; no false completion. |
| 1. Assessment invariant | Historical 30 + 5 full workflow and completion. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_5_protects_and_finalizes_new_batch` | Passed | 30 protected assessments plus 5 new full workflow/completion coverage. |
| 1. Assessment invariant | Full 1,108 submission completion, opt-in only. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_1108_full_completion_opt_in` | Skipped (opt-in) | Not executed by default and not separately authorized. The 1,108 preparation/protection test is included in default validation. |
| 1. Assessment invariant / reporting | Reporting defect: remaining count without opportunity ID for an unresolved provisional identity; required submission IDs omitted identity items. | `tests/test_commit7_d1_d2_offline.py` | `test_d1_multiple_unresolved_identities_remain_visible_and_block_completion` | Resolved / passed | Commit7 asserts two provisional IDs, remaining count 2, exactly two `identity_reconciliation:<id>` required submission IDs, and finalize rejection. The old strict xfail was removed. |
| 2. Completion authority | No component other than the authorized finalization path can mark a run Completed. | `tests/test_commit5_authority_dimensions_offline.py` | `test_only_finalize_completes_and_status_dimensions_remain_independent` | Passed | Finalize is the only completion authority; status dimensions remain independent. |
| 2. L1/L2 enforcement and terminal outcome validity | L1 cannot bypass individual assessment; valid L2 EXCLUDE and DEFER outcomes map correctly. | `tests/test_commit5_l1_l2_offline.py` | `test_l1_hard_exclusion_requires_l2_and_valid_l2_outcomes_map` | Passed | L1 hard exclusion still requires L2; valid L2 outcomes map to the expected terminal states. |
| 2. L1/L2 enforcement | Mixed valid L2 EXCLUDE/DEFER outcomes and terminal validity. | `tests/test_commit5_invariant_offline.py` | `test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes` | Passed | Uses valid EXCLUDE and DEFER submissions and asserts terminal outcome counts. |
| 2. L1/L2 enforcement | Protected + new work finalizes with protected and newly assessed counts. | `tests/test_assessment_postgres_integration.py` | `test_pg_protected_plus_new_finalize_readback_and_idempotent_replay` | PG passed | Finalization is authorized; protected and new counts are checked; idempotent replay does not duplicate ledger rows. |
| 3. Deduplication, raw provenance and identity reconciliation | Duplicates, provenance and ambiguous identities block completion and are accounted for. | `tests/test_commit5_dedup_provenance_offline.py` | `test_deduplication_provenance_and_ambiguous_identity_block_completion` | Passed | Duplicate records, provenance links, ambiguous identity and reconciliation classifications are covered; completion is blocked. |
| 3. Deduplication, raw provenance and identity reconciliation | Missing company remains assessable rather than scope-fatal. | `tests/test_commit7_d1_d2_offline.py` | `test_d2_missing_company_with_url_title_and_sufficient_evidence_is_suitable` (and the other commit7 D2 cases) | Resolved / passed | Commit7 covers suitable, not-suitable, unresolved identity, duplicate provenance, in-memory parity, and final insufficient; old company was not invented. The old non-strict xfail was replaced/expanded. |
| 3. Deduplication, raw provenance and identity reconciliation | Ambiguous raw mixed with terminal opportunities. | `tests/test_commit5_invariant_offline.py` | `test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes` | Passed | Ambiguous raw creates unresolved identity work; terminal opportunities remain valid; finalize is rejected. |
| 4. Failure, interruption, retry and recovery | Failed work blocks completion and recovers on resubmission. | `tests/test_commit5_failure_recovery_offline.py` | `test_failed_work_item_blocks_completion_and_recovers_on_resubmission` | Passed | Failed/retryable work cannot complete; successful resubmission recovers. |
| 4. Failure, interruption, retry and recovery | Historical protection and new batch completion do not falsely complete. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_5_protects_and_finalizes_new_batch` | Passed | Protected 30 plus 5 new work; completion counts and ledger are checked. |
| 4. Failure, interruption, retry and recovery | Ambiguous identity blocks false completion. | `tests/test_commit5_dedup_provenance_offline.py` | `test_deduplication_provenance_and_ambiguous_identity_block_completion` | Passed | Unresolved identity prevents completion; no false success. |
| 5. PostgreSQL persistence, readback and idempotency | Protected historical assessments and new work persist, read back, finalize, and replay idempotently. | `tests/test_assessment_postgres_integration.py` | `test_pg_protected_plus_new_finalize_readback_and_idempotent_replay` | PG passed | Assesses/protects 2 historical + 2 new PostgreSQL opportunities; finalizes; reads back protected assessment IDs; checks ledger and run status; replays finalize without duplication. |
| 5. PostgreSQL persistence | PostgreSQL work-item, ledger and jobquest integration behavior. | Existing PG integration tests | Full PostgreSQL integration suite (`tests/test_assessment_postgres_integration.py`, `tests/test_assessment_work_items_postgres_integration.py`, `tests/test_jobquest_postgres_integration.py`) | PG passed (18 tests) | Includes the new protected-plus-new test; all 18 passed against the disposable Commit 4 database. |
| 6. Independent status dimensions | Assessment, research, verification, enrichment, reporting and synchronization remain independent. | `tests/test_commit5_authority_dimensions_offline.py` | `test_only_finalize_completes_and_status_dimensions_remain_independent` | Passed | Status dimensions are asserted independently; completion does not collapse unrelated dimensions. |
| 6. Independent status dimensions | Mixed scope status dimensions and terminal outcomes. | `tests/test_commit5_invariant_offline.py` | `test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes` | Passed | Status is Partial with terminal and unresolved components; outcome counts are asserted. |
| 6. Independent status dimensions | L1/L2 status and terminal validity. | `tests/test_commit5_l1_l2_offline.py` | `test_l1_hard_exclusion_requires_l2_and_valid_l2_outcomes_map` | Passed | L1/L2 statuses and terminal outcomes remain consistent. |
| 7. CLI and Hermes plugin contracts | Plugin prepare dispatches full context and requires full context before CLI. | `tests/test_commit5_plugin_cli_reporting_offline.py` | `test_plugin_prepare_assessment_dispatches_full_context` | Passed | Plugin dispatch/fake boundary coverage. |
| 7. CLI and Hermes plugin contracts | Plugin prepare requires full context before CLI. | `tests/test_commit5_plugin_cli_reporting_offline.py` | `test_plugin_prepare_assessment_requires_full_context_before_cli` | Passed | Missing-context rejection before CLI dispatch. |
| 7. CLI and Hermes plugin contracts | CLI prepare/submit dispatch to the workflow. | `tests/test_commit5_plugin_cli_reporting_offline.py` | `test_cli_prepare_and_submit_dispatch_to_workflow` | Passed | CLI request/response dispatch coverage. |
| 7. CLI and Hermes plugin contracts | Plugin/CLI contracts and 10-tool registration | `plugins/hermes` validation/doctor and CLI smoke | `hermes plugins validate plugins/hermes`; `JOBQUEST_PLUGIN_ROOT=... hermes plugins doctor plugins/hermes`; CLI prepare/status smoke | Passed | Validation passed; doctor reports 10 tools, 0 hooks, OK; CLI prepare/status returned structured `ok: true`, `Partial`, remaining 1, scope 1. |
| 8. Tracker and Run History reporting compatibility | Tracker remains 22 columns; Run History remains 20 columns. | `tests/test_commit5_plugin_cli_reporting_offline.py` | `test_base_tracker_is_22_columns_and_run_history_is_20` | Passed | Base schema compatibility check. |
| 9. Historical protection | 30 existing assessments preserved and 1,108 new opportunities prepared without rediscovery/reassessment. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_1108_protects_existing_and_scopes_new_work` | Passed | Synthetic 30 + 1,108 preparation/protection coverage. |
| 9. Historical protection | 30 + 5 full workflow/completion coverage. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_5_protects_and_finalizes_new_batch` | Passed | Synthetic 30 + 5 full workflow/completion coverage. |
| 9. Historical protection | Full 1,108 submission opt-in. | `tests/test_commit5_invariant_offline.py` | `test_historical_30_plus_1108_full_completion_opt_in` | Skipped (opt-in) | Not executed; requires separate authorization. |
| 10. Tracker and Run History reporting compatibility | Base schemas remain 22/20. | `tests/test_commit5_plugin_cli_reporting_offline.py` | `test_base_tracker_is_22_columns_and_run_history_is_20` | Passed | Same test as row 8; recorded here for requirement 10. |

## Defect traceability

| Defect | Requirement(s) | Test | Result | Status |
|---|---|---|---|---|
| D1 — remaining assessment count without opportunity ID | 1, 6 | `test_d1_multiple_unresolved_identities_remain_visible_and_block_completion` in `tests/test_commit7_d1_d2_offline.py` | Resolved / passed | Commit7 asserts provisional IDs, count 2, two `identity_reconciliation:<id>` required submission IDs, and finalize rejection. Old strict xfail removed. |
| D2 — missing company scope-fatal | 3 | `tests/test_commit7_d1_d2_offline.py` D2 suite; old `test_missing_company_is_assessable_instead_of_scope_fatal` also passes | Resolved / passed | Commit7 covers suitable, not-suitable, unresolved identity, duplicate provenance, in-memory parity, and final insufficient. Old non-strict xfail replaced/expanded. |

## Commit 7 current closure

- Full offline suite, default and isolated `HERMES_HOME`, PostgreSQL DSNs unset: **1099 passed, 28 skipped**.
- Commit 7 D1/D2 suite: **10 passed**; broader Commit 5/7 offline set: **32 passed, 1 skipped**; plugin/CLI focused set: **63 passed**.
- Pyright: **0 errors, 0 warnings, 0 informations**. Plugin validation passes; doctor reports **12 tools, 0 hooks** with a documented private-core import warning at `plugins/hermes/tools.py:62`.
- Schema: disposable 0009 database and repository head are **`0009`**; production remains recorded at `0004`. The full 1,108 submission test is opt-in and not executed. PostgreSQL integration 18 passed against the historical Commit 4/0008 database; it was not rerun against the operational 0009 database because its fixture truncates application tables.
- Operational `jq-step2-20261224t131500z` readback: Completed/COMPLETE, ledger COMPLETE, one protection row, three current/final detailed finals, 10/10 work items assessed, scope revisions 0 rows (the original scope is in reconciliation metrics and the ledger; see the assessment guide §1.6). No completed assessment record was modified.
- D1/D2 are resolved; no xfails remain. No staging, commit, push, reset or destructive database operation was performed.

## Validation results (historical Commit 5)

- Focused Commit 5 suite (`tests/test_commit5_*.py`): **11 passed, 1 skipped,
  2 xfailed in 119.02s**.
- Full offline suite, default environment (`env -u HERMES_HOME`):
  **442 passed, 1 skipped, 2 xfailed in 239.54s**.
- Full offline suite, isolated `HERMES_HOME=$(mktemp -d)`:
  **442 passed, 1 skipped, 2 xfailed in 240.04s**.
- PostgreSQL integration suite (disposable Commit 4 database):
  **18 passed in 14.53s**.
- Pyright: **0 errors, 0 warnings, 0 informations**.
- `python -m compileall -q scripts plugins tests`: exit 0, no output.
- `git diff --check`: clean.
- `hermes plugins validate plugins/hermes`: **Validation passed**.
- `JOBQUEST_PLUGIN_ROOT="$PWD" hermes plugins doctor
  plugins/hermes`: manifest `jobquest 0.1.0`, **10 tools, 0 hooks**, runtime
  discovery/import/registration OK.
- CLI smoke: `assessment.prepare` returned structured `ok: true`,
  `status: Partial`, one scope item, remaining 1; `assessment.status` returned
  `ok: true` with the same scope/remaining state. This is a prepared-but-not
  completed run, not a full workflow smoke.

## Historical Commit 5 coverage gaps and risks

- The full 1,108 submission test remains opt-in and was not executed. Default
  validation includes the 1,108 preparation/protection test only.
- At the time of Commit 5, D1/D2 were open and their tests were xfailed. Commit 7
  resolved both; the current D1/D2 suite and status are above.
- The PostgreSQL suite used the disposable Commit 4/0008 database, not production.
- No historical processing, external discovery, live Sheets/Gmail operations, or
  production database changes were performed in Commit 5.
- The full Commit 5 offline suite included the opt-in skip and the two historical
  xfails; those results are not current-tree counts.
- Plugin doctor required `JOBQUEST_PLUGIN_ROOT` to point at the repository root;
  without it, doctor reported the plugin root not found.
- The CLI smoke was a prepare/status smoke, not a completed workflow; workflow
  and completion coverage was separate offline Commit 5 evidence.