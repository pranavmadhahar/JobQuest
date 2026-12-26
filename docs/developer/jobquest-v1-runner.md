# JobQuest standalone pipeline runner

`scripts/jobquest_run.py` is the thin operational bridge between Hermes
discovery and the existing `scripts.pipeline.run_pipeline()` evaluation and
reporting workflow.

It does **not** discover jobs and does **not** contain source adapters. It
consumes the raw listings and discovery metadata produced by the Hermes/plugin
discovery flow, loads the approved candidate/preferences YAML files, builds one
shared PostgreSQL dependency set, and invokes `run_pipeline()`.

## Invocation

```bash
uv run python scripts/jobquest_run.py --request-json request.json
```

Or read one JSON request from stdin:

```bash
uv run python scripts/jobquest_run.py < request.json
```

The process writes one JSON document to stdout and returns a documented exit
code. It does not print a human-facing report; the JSON is the contract.

## Request schema

Version 1 request (all paths are resolved relative to the JobQuest project root
when relative; absolute paths are allowed):

```json
{
  "schema_version": 1,
  "run_id": "run-2026-12-11-001",
  "discovery_id": "run-2026-12-11-001",
  "request_id": "optional-request-id",
  "candidate_path": "config/local/candidate.yaml",
  "preferences_path": "config/local/preferences.yaml",
  "manifest": "references/manifest.yaml",
  "raw_listings": [
    {
      "source_id": "jooble",
      "source_job_id": "123",
      "job_url": "https://example.com/jobs/123",
      "canonical_url": "https://example.com/jobs/123",
      "linked_opportunity_id": "1",
      "job_title": "Engineer",
      "company": "Acme",
      "location": "Remote",
      "description": "Python FastAPI PostgreSQL",
      "employment_type": "Full-time"
    }
  ],
  "discovery": {
    "job_count": 1,
    "summary": {"sources": 1},
    "pending_tasks": [],
    "failed_tasks": [],
    "blocked_tasks": [],
    "observations": []
  },
  "reporting": {
    "sheets_config": "config/local/sheets.json",
    "sheets_enabled": true,
    "gmail_enabled": false,
    "gmail_state_path": "config/local/gmail-state.json",
    "gmail_run_number": 1
  },
  "handlers": {
    "l2": "approved_adapter:l2_handler",
    "evaluation": "approved_adapter:evaluation_handler"
  },
  "research": {
    "1": {
      "basis": "approved_research_record",
      "employer": "Acme",
      "flexibility_evidence": "Confirmed Flexible"
    }
  },
  "verification_attempts": {
    "1": [
      {
        "dimension": "application_destination",
        "attempted": true,
        "outcome": "verified_accepting",
        "evidence": {"checked_at": "2026-12-11T00:00:00Z"}
      }
    ]
  },
  "research_adapter": "adapters.research_sources:acer_research_adapter",
  "verification_adapter": "adapters.verification_sources:check_job_urls",
  "optional_verification_opportunities": [],
  "l1_rules": []
}
```

To disable Sheets, omit `"sheets_config"` and either omit
`"sheets_enabled"` or set it to false. With no `sheets_config`, Sheets is
disabled by default; setting `"sheets_enabled": false` also disables Sheets
when a `sheets_config` is supplied. Do not use
`"google_sheets": {"enabled": false}`; that is not a valid runner reporting
field and is rejected as an unknown field.

The research/verification example assumes a pre-existing opportunity linked by
`linked_opportunity_id`. A brand-new listing has no generated opportunity ID
until the first pipeline run; supply evidence on a rerun/recovery with that
linked ID, or provide an explicit opportunity link.

Fields:

- `schema_version` must be integer `1`.
- `run_id` is required, non-empty, and at most 128 characters.
- `candidate_path` and `preferences_path` default to the existing
  `config/local/candidate.yaml` and `config/local/preferences.yaml` paths.
  Both must be readable YAML mappings with `schema_version: 1`. The runner does
  not substitute example values.
- `manifest` defaults to `references/manifest.yaml` and must exist.
- `raw_listings` is required unless the Hermes-compatible `jobs` alias is
  supplied. Both may be supplied only when they contain identical listings.
  `discovery.jobs` is also accepted as the raw-listing source.
- `discovery` is optional metadata. `job_count` defaults to the number of raw
  listings. `summary` must be an object; `pending_tasks`, `failed_tasks`,
  `blocked_tasks`, and `observations` must be arrays when present. The runner
  echoes the normalized metadata in the output. `run_pipeline`'s existing
  contract does not persist discovery metadata, so the runner preserves it in
  the JSON result rather than inventing a database column.
- `reporting.sheets_config` is required when Sheets reporting is enabled. The
  runner uses the existing `scripts/jobquest_sheets.py` config loader and
  adapters; it never creates a replacement spreadsheet.
- `reporting.sheets_enabled` defaults to true only when `sheets_config` is
  supplied; without a Sheets configuration no Sheets adapter is built. This is
  a runner-side safety default, not a silent JSON fallback.
- To disable Sheets, omit `reporting.sheets_config` and either omit
  `reporting.sheets_enabled` or set it to false; with no `sheets_config`,
  Sheets is disabled by default. `reporting.google_sheets.enabled` is not a
  valid runner reporting field and is rejected as unknown.
- `reporting.gmail_enabled` defaults to false. Enabling it requires
  `gmail_state_path` and a positive `gmail_run_number`. If the Gmail state is
  enabled but no authorized sender is supplied, the runner fails closed. When
  Gmail is not explicitly enabled, an existing enabled state is ignored and
  Gmail remains `Disabled`.
`- reporting.gmail_dry_run` defaults to false. It builds and validates the
  report with the existing Gmail policy and returns status `DryRun` with exit
  code 0 without sending, creating ledger entries, incrementing authorization
  or pilot counts, or changing the state file. It requires a state path and a
  positive run number and fails closed with exit code 5 if either is missing or
  invalid. It does not require a sender or read-back adapter.
- `reporting.gmail_send_authorized` defaults to false and is required for a
  live send. It is an explicit per-run authorization; omission or false returns
  `Disabled`/denied without creating a ledger intent or consuming a pilot
  attempt. A live send also requires the global `JOBQUEST_GMAIL_ENABLED`
  kill switch to be enabled, `gmail_enabled` true, an enabled state file, a
  valid sender and all other recipient/sender/cap/duplicate/content policies.
  `gmail_dry_run` does not require this flag.
- `reporting.gmail_artifact` optionally supplies an exact approved `.xlsx`
  artifact instead of a generated report. It must contain exactly `path`,
  `sha256` and `run_id`; the path must resolve inside the trusted reports root
  without symlinks/outside-root/`..`, the exact bytes must match SHA256, and
  the workbook must pass the 32-column, Run Summary, final-recommendation and
  URL-verification checks before attachment. `gmail_artifact` cannot be used
  with a generated report; either the report or the artifact is accepted.
  Gmail OAuth/reauthorization details are in
  [../integrations/jobquest-v1-gmail-api.md](../integrations/jobquest-v1-gmail-api.md).
- `handlers` is optional for library callers and must contain both `l2` and
  `evaluation` when present. Each value is a `module:attribute` callable spec.
  The real `run_pipeline` requires both handlers. `handlers.*: "default"` is
  accepted only by library callers that explicitly pass
  `allow_offline_handlers=True`; it uses the existing offline fixtures and is
  not an operational mode. The CLI has no offline-handler flag.
- `discovery_id` is optional. When supplied it must equal `run_id`; that is the
  correlation between the Hermes discovery identifier and the pipeline run.
  When absent, the runner uses the `run_id` as the explicit correlation and
  records `"correlation": "run_id"` in the echoed discovery metadata. It does
  not invent a separate identifier.
- `research` is an optional object keyed by `opportunity_id`. Each value must
  be a non-empty object and must reference a supplied listing. It supplies
  the employer-research record that the pipeline would otherwise fetch; the
  runner does not perform research.
- `verification_attempts` is an optional object keyed by `opportunity_id`.
  Each value must be an array of attempt objects with `dimension`, `attempted`
  (boolean), and `outcome` (non-empty); `http_status`, `blocked_reason`,
  `error_category`, and `evidence` are optional and validated when present.
  It supplies URL-verification attempts for the pipeline; the runner does not
  perform URL checks.
- `optional_verification_opportunities` is an optional array of `opportunity_id`
  values. It marks verification as optional for those opportunities. This
  preserves the distinction between mandatory verification (which blocks
  Completed while missing) and optional verification (whose omission is
  recorded as a limitation and does not block).
- `research_adapter` and `verification_adapter` are optional
  `module:attribute` callable specs. Each callable receives the normalized
  opportunity and returns either a non-empty research evidence object or a
  list of URL-attempt objects. The adapters are used only when the corresponding
  evidence is missing and the work is triggered/required; explicit
  `research` or `verification_attempts` values take precedence. A malformed
  spec or non-callable attribute is a configuration error (exit 5); a malformed
  spec string is an invalid request (exit 2). The runner does not perform a live
  fetch by itself; the adapter supplies the authorized source/transport.

The research adapter must return the validated shape documented by
`scripts/research_verification_adapters.py`: employer/attribution, summary,
source URLs/details, limitations, employer-flexibility evidence, accepted
alternatives, and a completed status. The URL adapter must return attempts for
`accessibility`, `listing_activity`, and `application_destination`; duplicate
or unknown dimensions and uncorrelated opportunity IDs are rejected. Results
are validated before they enter the pipeline.

Evidence keys must match a raw listing's `linked_opportunity_id` when the
listing is already linked to an existing opportunity (a rerun/recovery). A
bare `opportunity_id` on a new listing is not authoritative: the pipeline
generates the persisted opportunity ID after identity resolution. Evidence
for a brand-new job therefore cannot be correlated before the first run; it
is supplied on a rerun/recovery with the linked ID, or the caller must
provide an explicit opportunity link. Without a correlation, missing
mandatory evidence produces `Partial`, never a false `Completed`.
- `l1_rules` is an optional list of L1 rule mappings passed to the existing
  pipeline.

The runner rejects unknown top-level, discovery, reporting, and handler fields,
duplicate JSON keys, non-object listings, empty listing arrays, invalid schema
versions, and invalid Gmail enablement before executing anything.

### Discovery metadata normalization

`job_count` must equal the number of raw listings. The runner checks both
`discovery.job_count` and `discovery.summary.job_count` when present and rejects
an inconsistent request with `INVALID_REQUEST`; it never silently trusts a count
that disagrees with the actual listings. The echoed `discovery.job_count` is
rewritten to the verified actual count.

`blocked_tasks` is derived from the actual discovery payload. Entries already
present in `failed_tasks` with status `blocked` (or an error category of
`blocked`) are merged into `blocked_tasks` while remaining in `failed_tasks`.
`pending_tasks`, `failed_tasks`, and `observations` are preserved as supplied.
This ensures blocked work is visible without dropping it from the failure
record or losing the original task list.

The discovery identifier and pipeline `run_id` share one explicit value. If
`discovery_id` is supplied, it must equal `run_id`; if both are present and
differ, the request is rejected. If discovery has no identifier, the runner
does not invent one: it records `"correlation": "run_id"` in the echoed
metadata and uses `run_id` as the correlation key.

An empty `raw_listings`/`jobs` array is an invalid request (`INVALID_REQUEST`,
exit 2), not a pipeline run and not a silent zero-job success. This keeps the
failure explicit before persistence or evaluation.

### Research and verification inputs

`research` and `verification_attempts` are optional, validated runner inputs.
Research is keyed by `opportunity_id` and must be a non-empty object that
references a supplied listing. Verification attempts are keyed by
`opportunity_id`, each an array of attempts with `dimension`, `attempted`, and
`outcome`; optional fields are validated when present. Evidence keys must
match a raw listing's `linked_opportunity_id` for an existing opportunity.
A bare `opportunity_id` on a new listing is not authoritative because the
pipeline generates its persisted ID after identity resolution; evidence for
a brand-new job is therefore applied on a rerun/recovery with the linked ID
or via an explicit opportunity link. Listings without a linked ID are not
eligible for evidence lookup. The runner only forwards explicit evidence and
optional `module:attribute` adapter callables to `run_pipeline`; it does not
perform a live research fetch or URL request by itself.

The pipeline retains the mandatory/optional distinction. Mandatory missing
research or verification keeps a Preliminary evaluation, leaves the final
unset, and produces `Partial` (or `Failed` if the pipeline determines a hard
failure); it never produces a false `Completed`. Optional verification
omission is recorded as a limitation and does not block. Missing evidence is
therefore observable in `result.evaluations`, `result.decisions`, and the
checklist failures rather than being masked by a successful status.

### Handler safeguards

The pipeline itself refuses omitted or offline-default L2/evaluation handlers
in operational mode. Passing the existing `_default_l2_handler` or
`_default_evaluation_handler` without explicit `allow_offline_handlers=True`
raises `HandlerConfigurationError` before any opportunity is evaluated. The
runner applies the same rule: `handlers.*: "default"` is rejected in the CLI
and in library calls without explicit offline allowance, and a resolved default
handler is rejected even if it arrives through a callable spec or dependency.

Library callers may inject a custom `pipeline_runner`, but the runner still
validates and passes approved handlers before invoking it. A custom runner
cannot suppress the runner's handler precondition; if no approved handlers are
supplied, execution fails with `MISSING_HANDLER` before the runner is called.
The offline fixtures remain available only through the explicit
`allow_offline_handlers=True` library path.

Invalid L2 output is not converted into a successful evaluation. With a
correction handler available, the existing one-shot correction path runs;
without one, the opportunity remains `NOT_EVALUATED`, the run is not
`Completed`, and the failure remains visible.

## Dependencies and persistence

The operational runner always builds PostgreSQL dependencies:

- one shared connection owned by the runner;
- `PostgresOpportunityRepository`;
- `PostgresRunCheckpointRepository`;
- `PostgresLLMCallLedger`.

The runner closes the connection exactly once in a `finally` block, including
on pipeline failure. `run_pipeline` is given dependencies with
`owns_connection=False` so the runner remains the single connection owner.

`JOBQUEST_PERSISTENCE=json` is not honored by this operational runner: it does
not construct JSON or in-memory repositories and does not silently fall back.
If PostgreSQL configuration or connection construction fails, the runner exits
with a configuration error and runs nothing.

The runner supports library callers injecting prebuilt dependencies, a
`connection`, fake reporting adapters, and fake pipelines for offline tests.
Those injections do not change the CLI contract.

## Handler ownership and Hermes-supplied assessments

The supported assessment and Resume Intelligence path is the native plugin at `plugins/hermes`. Hermes Agent owns all reasoning, model execution, structured completion generation and corrections. JobQuest exposes prepare/submit operations, validates the supplied completion, persists results and ledger attempts, and returns coverage/remaining work. No JobQuest-side proxy, broker, provider adapter, or internal model is used.

The standalone runner has no JobQuest-side model or provider execution. Direct `scripts/jobquest_run.py` is not the supported assessment path; use the `jobquest_prepare_assessment` / `jobquest_submit_assessment` and `jobquest_prepare_resume` / `jobquest_submit_resume` plugin tools.

For a plugin installed outside the source checkout, set `JOBQUEST_PLUGIN_ROOT` to the repository root. For installation tests, use an isolated `HERMES_HOME`; do not activate a plugin without explicit approval. The current plugin manifest/source registers 12 tools; `hermes plugins validate` passes with a warning about the retained private-core import in `plugins/hermes/tools.py:62`, and `hermes plugins doctor` reports 12 tools/0 hooks. The long-lived gateway remains unverified and was not restarted. The wheel includes `plugins/hermes` and `plugin.yaml`; remote GitHub installation remains unverified.

### One-shot tool-loading gap and clean-home fix (2026-12-18)

The historical active-default `HERMES_HOME` one-shot exposed only the 3 discovery tools: `tool_search` reported `jobquest` tool count 3, and a direct `jobquest_submit_assessment` call returned `'jobquest_submit_assessment' is not a known tool name`. At that time, plugin source/manifest/doctor evidence reported 10 tools and the clean-home evidence had 7; these were historical registrations, not current counts. Current validation and doctor results are recorded in the current native Hermes plugin section above; the long-running gateway remains unverified and was not restarted.

Minimal fix: use a dedicated clean one-shot home, `${HOME}/.local/share/jobquest/hermes-one-shot`, with symlinks to the active config/auth, the repo plugin, and active skills. Run one-shot workflows with:

```bash
cd <jobquest-repo>
HERMES_HOME="${HOME}/.local/share/jobquest/hermes-one-shot" \
JOBQUEST_PLUGIN_ROOT="$PWD" \
hermes chat --query-file <request> --oneshot --toolsets jobquest \
  --max-turns <N> --format stream-json
```

Do not pass `--run-budget`: Hermes rejects it as an unsupported gateway CLI option and exits 2 before doing work. Do not restart the active gateway or change provider/plugin settings for this fix; the active gateway's loaded-tool state remains unverified and unchanged. This historical one-shot evidence initially exposed seven tool names/schemas. The source/manifest/doctor evidence later recorded in that historical period showed 10 registrations; the current published plugin manifest registers 12 tools. Because `--toolsets jobquest` defers plugin tools, invoke them through the documented `tool_call` bridge with `calls=[{"name":"<exact tool name>","arguments":{...}}]`; a prior malformed call used the candidate's name instead of the tool name. Harmless prepare/submit calls reached their handlers. `jobquest_submit_assessment` requires `run_id`, `raw_listings`, `submissions`, `candidate`, `preferences`, and `manifest`, matching its workflow re-entry contract. The active gateway remains stale/unverified and was not restarted.



Operational persistence uses PostgreSQL migrations `0001`–`0010` in the repository; the disposable integration database is verified at `0010`. Production is recorded at `0004`; migrations `0005`–`0010` have not been applied to production and require separate approval/backup/verification. The assessment workflow has also been verified on fresh disposable PostgreSQL databases at schema `0010`.

- A provider 429 with a declared `Retry-After`/reset is persisted as a `DEFERRED` attempt, and the run returns `Partial`. The runner does not retry early, sleep through the reset, or treat the deferral as a terminal failure. Re-running the same run ID after eligibility records a new attempt and resumes; successful snapshots and completed checkpoints are reused. Logical call IDs stay stable; attempt 1 may use the logical ID when new, while later attempts include the run ID so a resumed run cannot collide with another run's attempt.
- Invalid structured L2 output gets one focused correction. The original attempt becomes `INVALID_OUTPUT`; a successful correction is `SUCCEEDED`. Transport failures, timeouts and 429s are not corrected. Without a correction the opportunity is `Not Evaluated`/`Partial`; the ledger preserves the error provenance and attempt history.
- `run_request` acquires a PostgreSQL session advisory lock when it owns the connection and its opportunity repository is `PostgresOpportunityRepository`. If another session holds the same run ID, the runner returns exit code `5` with `another run is active for run_id ...` and does not invoke the pipeline. The lock is released in `finally`; caller-provided connections and offline paths skip it. Migration processes do not take the lock.
- Historical validation snapshot recorded for the earlier publication revision: offline suite `1099 passed, 28 skipped` with default and isolated `HERMES_HOME`, PostgreSQL integration DSNs unset; focused Commit 7 D1/D2 suite `10 passed`; broader Commit 5/7 offline set `32 passed, 1 skipped`; plugin/CLI focused set `63 passed`; Pyright configured scope 0 errors/0 warnings/0 informations. The separate 18-test PostgreSQL integration result is historical evidence against disposable schema `0008`; it was not rerun against the preserved operational database. Production was recorded at historical schema `0004` and was not migrated. These results do not represent a live discovery/model/reporting run. D1/D2 were resolved and xfails removed. The current cleanup validation on this tree ran the full offline suite with database DSNs and live provider credentials unset: `1166 passed, 36 skipped` in 297.70 seconds. This does not represent a live discovery/model/reporting run.

## Native Hermes plugin path

The single supported plugin is `plugins/hermes` (manifest name `jobquest`). It registers twelve tools: three discovery tools (`jobquest_search`, `jobquest_resume`, `jobquest_expand`), two Resume Intelligence prepare/submit tools (`jobquest_prepare_resume`, `jobquest_submit_resume`), six assessment tools (`jobquest_prepare_assessment`, `jobquest_submit_assessment`, `jobquest_submit_continuation_assessment`, `jobquest_assessment_status`, `jobquest_protect_historical_assessments`, `jobquest_finalize_assessment`), and the read-only `jobquest_database_health` check. Hermes Agent owns reasoning, model execution, structured completion generation and correction. JobQuest prepares deterministic context, validates Hermes-supplied output, persists results and ledger attempts, and returns remaining work.

For installed copies outside the checkout, configure `JOBQUEST_PLUGIN_ROOT` to the repository root. Current `hermes plugins validate` passes with a warning that `plugins/hermes/tools.py:62` imports private Hermes core API `agent.session_client_env.bound_client_env`; this compatibility seam is retained for closure and may break on Hermes releases. Doctor reports 12 registrations and zero hooks. Historical 2026-12-18 installation evidence showed 7 registrations and is not current. The wheel contains plugin files and manifest. Remote GitHub installation and live tool execution remain unverified.

The no-URL identity fix is in `scripts/opportunity_repository.py::resolve_raw_listing`: the identity-review INSERT has five parameters for five placeholders. URL-present linking and source behavior is unchanged. `tests/test_postgres_identity_no_url.py` covers URL-present linking/repeats and URL-absent ambiguity/repeats on PostgreSQL, including duplicate open-review behavior and no speculative merge.

## Reporting and Gmail

The Gmail workbook uses the base 22-column `Tracker` headers and rows; any v2 32-column row is projected to base 22 before xlsx construction, with the assessment fields kept pipeline-internal and not written as workbook columns.

Sheets reporting uses the existing base 22/20 and v2 32/24 upsert and Run History append paths through small adapters in `scripts/jobquest_run.py`. The adapters inspect the existing `Tracker` and `Run History` headers, convert rows, and call `upsert_opportunities`/`upsert_opportunities_v2` and `append_run_history`/`append_run_history_v2` as appropriate; they do not reimplement URL preservation, protected-column rules, or Run History idempotency. The Sheets service is built by `scripts/jobquest_sheets.get_service` through JobQuest's project-owned Google OAuth credential integration; a global Hermes credential fallback is not used.

**Disabling Sheets.** Sheets is optional. For a standalone runner run without Sheets, omit `reporting.sheets_config` and either omit `reporting.sheets_enabled` or set it to false. With no `sheets_config`, Sheets is disabled by default; setting `sheets_enabled: false` also disables Sheets when a `sheets_config` is supplied, and the runner then builds no Sheets service. This is independent of Gmail. Do not use `reporting.google_sheets.enabled`; it is not part of the runner request schema and is rejected as an unknown reporting field. The `google_sheets` object inside a `sheets_config` file is the credential/worksheet schema (`spreadsheet_id`, `tracker_sheet`, `run_history_sheet`), not the runner enablement flag.

The request keys above control the standalone runner's adapter construction. A library caller that injects both `sheets_writer` and `run_history_writer` uses those adapters directly and does not consult `reporting.sheets_enabled`; supplying only one falls back to request-based construction. Inject both or neither.

Gmail remains disabled by default. When explicitly enabled, the existing
`scripts/gmail.py` pilot policy, state file, caps, recipient validation, content
validation, and uncertain-send reconciliation are used. The runner does not
create credentials or a sender. If Gmail is enabled but no authorized sender is
available, it fails closed before the pipeline runs.

## Output

Successful execution returns:

```json
{
  "schema_version": 1,
  "ok": true,
  "run_id": "run-2026-12-11-001",
  "discovery_id": "run-2026-12-11-001",
  "status": "Completed",
  "exit_code": 0,
  "result": {
    "run_id": "run-2026-12-11-001",
    "status": "Completed",
    "stages": {},
    "coverage": {},
    "screening_counts": {},
    "recommendation_counts": {},
    "counts": {},
    "evaluations": [],
    "decisions": [],
    "ranking": [],
    "tracker_rows": [],
    "run_row": [],
    "checklist": [],
    "checklist_failures": [],
    "gmail_status": "Disabled",
    "errors": []
  },
  "discovery": {
    "job_count": 1,
    "summary": {},
    "pending_tasks": [],
    "failed_tasks": [],
    "blocked_tasks": [],
    "observations": [],
    "discovery_id": "run-2026-12-11-001",
    "run_id": "run-2026-12-11-001",
    "correlation": "discovery_id"
  },
  "persistence": {
    "mode": "postgres",
    "connection_managed": true
  },
  "gmail_status": "Disabled"
}
```

`result` is `PipelineResult.to_dict()`. `ok` means the request was executed
successfully, not that the pipeline run was `Completed`; Partial/Failed still
return `ok: true` with their documented nonzero exit code.

Errors return:

```json
{
  "schema_version": 1,
  "ok": false,
  "error": {
    "code": "INVALID_REQUEST",
    "message": "...",
    "exit_code": 2
  }
}
```

## Exit codes

| Code | Meaning |
| ---: | --- |
| 0 | Completed |
| 2 | Invalid request (bad JSON/schema/paths/Gmail enablement) |
| 3 | Partial |
| 4 | Failed |
| 5 | Configuration/dependency error (missing PostgreSQL config, missing handler, missing Sheets/Gmail authorization, connection failure, invalid config YAML) |
| 6 | Unexpected internal runner failure |

The CLI maps `Completed` to 0, `Partial` to 3, and `Failed` to 4.

## Offline verification

`tests/test_jobquest_run_offline.py` covers valid/invalid requests, missing
PostgreSQL configuration, fail-closed persistence, dependency construction and
shared-connection ownership, discovery transfer and blocked-task merging,
job-count rejection, discovery/run-id correlation, empty-listing rejection,
missing mandatory research/verification, supplied verification after
identity resolution, rejection of evidence without a linked opportunity,
invalid-L2-without-correction, direct pipeline default-handler rejection,
custom-runner injection protection, explicit offline handler use, result
serialization and exit codes, connection cleanup on success/failure, Gmail
disabled-by-default and unauthorized enablement, and the absence of
discovery/Sheets service calls in the runner. It uses fake
repositories/connections, fake reporting adapters, and offline handlers. It
does not connect to PostgreSQL or make live calls.

`tests/test_hermes_plugin_tools.py` covers the discovery, assessment, and Resume Intelligence tool bridges, including installed-copy root resolution and the assessment-submit context contract. `tests/test_assessment_postgres_integration.py` passes 5 disposable PostgreSQL tests for prepare→L2→preliminary→final supersession, correction ledger states, replay/idempotency, and advisory locking. `tests/test_resume_intelligence_workflow_offline.py` covers Hermes-supplied Resume Intelligence completion, persistence, idempotency and correction bounds. The full suite passes `904 passed, 21 skipped, 2 xfailed` with the default active and isolated `HERMES_HOME` configurations. The focused Commit 5 suite passes `11 passed, 1 skipped, 2 xfailed`. The full PostgreSQL integration suite passes `18` against the disposable Commit 4/0008 database. Gmail token refresh/safety regression tests pass 4 cases; migration legacy-checksum compatibility is covered by a dedicated regression test. Pyright configured scope 0, compileall OK, and `git diff --check` clean.

`tests/test_postgres_identity_no_url.py` covers URL-present and URL-absent
identity resolution, repeat ingest keys, duplicate open reviews and no
speculative merge.

`tests/test_research_verification_adapters_offline.py` covers research and URL
adapter normalization, missing/malformed/uncorrelated evidence, bounded retry
of transient failures without retrying malformed results, mandatory
blocking, optional omission/recovery, and runner adapter spec resolution.

## Limitations

- Production PostgreSQL 0004 was applied only after a fresh backup, restore rehearsal, and successful 0004 rehearsal. `migrate check` passes and the added schema objects were verified. The bounded live C8 run later created one raw listing/opportunity, current L1/L2/decision rows, one current FINAL evaluation id 3, and one Completed run; Tracker row 34 and completed Run History row 6 were appended, while the historical partial row 4 remains. Full-scope coverage/recovery limitations remain.
- The native plugin is an enabled symlink in the active Hermes profile; `hermes plugins doctor` with `JOBQUEST_PLUGIN_ROOT` verifies 10 source registrations/0 hooks. The 2026-12-18 installation evidence showed 7 before the assessment status/protect/finalize tools were added. The long-running gateway predates the prepare/submit changes and was not restarted because it would interrupt the active session, so its loaded tools remain unverified. The bounded C8 model calls used the existing Hermes defaults; no provider/model settings were changed.
- One live Jooble request and two Hermes model calls were made for the bounded C8 run. Sheets reads/writes were exercised on the existing workbook, including controlled test rows; no paid Actor or Gmail message was used. The final evaluation id 3 is FINALIZED; mandatory research/URL verification was blocked by URL-safety and recorded blocked/unknown, and full-scope coverage/recovery limitations remain.
- Direct `scripts/jobquest_run.py` accepts explicitly injected handler objects or offline handlers only. It does not execute an LLM. The Hermes plugin prepare/submit tools are the supported assessment workflow.
- `pyright scripts plugins/hermes` is the configured static-check scope and reports zero diagnostics. Test files are excluded from the configured Pyright include because they intentionally exercise invalid inputs and dynamic fakes; running `pyright scripts tests` yields test-fixture-only diagnostics. Pytest remains the behavioral check for those test files.
- The Sheets adapter is wired to base 22/20 and v2 32/24 functions and is offline-tested; `verify` and controlled base 22/20 syncs passed against the live workbook. V2 remains untested against a live workbook.
- Gmail Approval 5 restrictions remain in `scripts/gmail.py`; the runner only enables the existing policy when explicitly authorized.
