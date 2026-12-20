# Commit 5 requirement-to-test traceability matrix

Status: **test-only Commit 5**. No production behavior was changed. The matrix
maps the approved Commit 5 requirements to the focused regression tests and to
the PostgreSQL integration coverage. Results are from the final validation run
before this matrix was written.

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
| 1. Assessment invariant / reporting | Reporting defect: remaining count without opportunity ID for an unresolved provisional identity. | `tests/test_commit5_invariant_offline.py` | `test_reporting_defect_remaining_assessment_count_without_opportunity_ids` | xfailed (strict, D1) | Reproduces `remaining_assessments == 1` with `remaining_assessment_opportunity_ids == []`; final contract assertion is the xfailed one. See `docs/commit5_defect_report.md`. |
| 2. Completion authority | No component other than the authorized finalization path can mark a run Completed. | `tests/test_commit5_authority_dimensions_offline.py` | `test_only_finalize_completes_and_status_dimensions_remain_independent` | Passed | Finalize is the only completion authority; status dimensions remain independent. |
| 2. L1/L2 enforcement and terminal outcome validity | L1 cannot bypass individual assessment; valid L2 EXCLUDE and DEFER outcomes map correctly. | `tests/test_commit5_l1_l2_offline.py` | `test_l1_hard_exclusion_requires_l2_and_valid_l2_outcomes_map` | Passed | L1 hard exclusion still requires L2; valid L2 outcomes map to the expected terminal states. |
| 2. L1/L2 enforcement | Mixed valid L2 EXCLUDE/DEFER outcomes and terminal validity. | `tests/test_commit5_invariant_offline.py` | `test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes` | Passed | Uses valid EXCLUDE and DEFER submissions and asserts terminal outcome counts. |
| 2. L1/L2 enforcement | Protected + new work finalizes with protected and newly assessed counts. | `tests/test_assessment_postgres_integration.py` | `test_pg_protected_plus_new_finalize_readback_and_idempotent_replay` | PG passed | Finalization is authorized; protected and new counts are checked; idempotent replay does not duplicate ledger rows. |
| 3. Deduplication, raw provenance and identity reconciliation | Duplicates, provenance and ambiguous identities block completion and are accounted for. | `tests/test_commit5_dedup_provenance_offline.py` | `test_deduplication_provenance_and_ambiguous_identity_block_completion` | Passed | Duplicate records, provenance links, ambiguous identity and reconciliation classifications are covered; completion is blocked. |
| 3. Deduplication, raw provenance and identity reconciliation | Missing company remains assessable rather than scope-fatal. | `tests/test_commit5_dedup_provenance_offline.py` | `test_missing_company_is_assessable_instead_of_scope_fatal` | xfailed (strict, D2) | Current behavior is `INVALID_SCOPE` / `"raw listing is missing company"`; desired behavior is assessable insufficient information. See defect report. |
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
| D1 — remaining assessment count without opportunity ID | 1, 6 | `test_reporting_defect_remaining_assessment_count_without_opportunity_ids`; also reproduced by `test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes` | strict xfail | Open; production correction requires separate approval |
| D2 — missing company scope-fatal | 3 | `test_missing_company_is_assessable_instead_of_scope_fatal` | strict xfail | Open; production correction requires separate approval |

## Validation results (final)

- Focused Commit 5 suite (`tests/test_commit5_*.py`): **11 passed, 1 skipped,
  2 xfailed in 119.02s**.
- Full offline suite, default environment (`env -u HERMES_HOME`):
  **442 passed, 1 skipped, 2 xfailed in 239.54s**.
- Full offline suite, isolated `HERMES_HOME=/tmp/jobquest-no-active-hermes`:
  **442 passed, 1 skipped, 2 xfailed in 240.04s**.
- PostgreSQL integration suite (disposable Commit 4 database):
  **18 passed in 14.53s**.
- Pyright: **0 errors, 0 warnings, 0 informations**.
- `python -m compileall -q scripts plugins tests`: exit 0, no output.
- `git diff --check`: clean.
- `hermes plugins validate plugins/hermes`: **Validation passed**.
- `JOBQUEST_PLUGIN_ROOT=/home/pranav/Den/JobQuest hermes plugins doctor
  plugins/hermes`: manifest `jobquest 0.1.0`, **10 tools, 0 hooks**, runtime
  discovery/import/registration OK.
- CLI smoke: `assessment.prepare` returned structured `ok: true`,
  `status: Partial`, one scope item, remaining 1; `assessment.status` returned
  `ok: true` with the same scope/remaining state. This is a prepared-but-not
  completed run, not a full workflow smoke.

## Known coverage gaps and risks

- The full 1,108 submission test is opt-in and was not executed. Default
  validation includes the 1,108 preparation/protection test only.
- D1 and D2 remain open production defects. Their tests are strict xfails; they
  are not presented as passing or fixed behavior.
- The PostgreSQL suite uses the disposable Commit 4 database
  `jobquest_it_commit4_20261219t130500z`, not the production database.
- No historical processing, external discovery, live Sheets/Gmail operations, or
  production database changes were performed.
- The full offline suite includes the opt-in skip and both strict xfails; the
  pass counts exclude those three items.
- Plugin doctor requires `JOBQUEST_PLUGIN_ROOT` to point at the repository root;
  without it, doctor reports the plugin root not found. This is an operational
  invocation detail, not a validation failure.
- The CLI smoke is a prepare/status smoke, not a completed workflow; the full
  workflow and completion coverage is in the offline Commit 5 tests.