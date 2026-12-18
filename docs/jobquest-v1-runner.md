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
- `reporting.gmail_dry_run` defaults to false. It builds and validates the
  report with the existing Gmail policy and returns status `DryRun` with exit
  code 0 without sending, creating ledger entries, incrementing authorization
  or pilot counts, or changing the state file. It requires a state path and a
  positive run number and fails closed with exit code 5 if either is missing or
  invalid. It does not require a sender or read-back adapter.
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

## Handlers and external adapters

`run_pipeline` requires L2 and evaluation handlers for an operational run. The
runner itself does not contain provider transport code. Supply approved
callable adapters through `handlers.l2` and `handlers.evaluation`
(`module:attribute`), or inject them through the library API. If either is
missing with the real pipeline, the runner fails closed with a missing-handler
configuration error.

JobQuest also ships a built-in Hermes proxy adapter selected by setting both handler fields to `hermes_proxy`:

```json
{"handlers": {"l2": "hermes_proxy", "evaluation": "hermes_proxy"}}
```

For an operational run, the runner starts the existing local Hermes Nous proxy with `hermes proxy start --provider nous` on `127.0.0.1:8645`, waits for its authenticated health endpoint, builds the existing L2/evaluation handlers, sends the prompts through that OpenAI-compatible endpoint, and stops the proxy in a `finally` block. The proxy carries the existing Hermes Nous OAuth credential. JobQuest sends no API key, receives no credential, and stores none. The model name is read from the existing Hermes TUI/configuration (`hermes config get model.default`); the current fixed selection is `upstage/solar-mini-4-5:free`. JobQuest does not select a provider, model, endpoint credential, or fallback model. The runner refuses to bind an occupied port, never adopts an unmanaged proxy, and waits for the port to be released before reporting cleanup success. A mixed built-in/module handler selection is rejected. Explicit handler
objects cannot be mixed with the built-in `hermes_proxy` handler; use one or
the other.

The handlers build the existing prompts, call the minimal proxy client, validate structured output, and record cost/usage in the ledger. The direct `"nous"` handler spec is removed. This adapter is offline-tested with injected transports and a fake occupied-port/process check; a real Hermes-authenticated model invocation is verified outside pytest because the Hermes CLI refuses to touch the real auth store under pytest. The complete real-model L2/evaluation pipeline has not been run.

## Recovery, ledger states and run locking

Operational persistence uses PostgreSQL migrations `0001`–`0004`; `0004` adds the per-attempt ledger columns and a unique `(scope, logical_call_id, attempt)` key. The disposable PostgreSQL integration database in this repository has `0001`–`0004` applied and schema-verified; the operational database remains at whatever version was separately approved and migrated.

- A provider 429 with a declared `Retry-After`/reset is persisted as a `DEFERRED` attempt, and the run returns `Partial`. The runner does not retry early, sleep through the reset, or treat the deferral as a terminal failure. Re-running the same run ID after eligibility records a new attempt and resumes; successful snapshots and completed checkpoints are reused. Logical call IDs stay stable; attempt 1 may use the logical ID when new, while later attempts include the run ID so a resumed run cannot collide with another run's attempt.
- Invalid structured L2 output gets one focused correction. The original attempt becomes `INVALID_OUTPUT`; a successful correction is `SUCCEEDED`. Transport failures, timeouts and 429s are not corrected. Without a correction the opportunity is `Not Evaluated`/`Partial`; the ledger preserves the error provenance and attempt history.
- `run_request` acquires a PostgreSQL session advisory lock when it owns the connection and its opportunity repository is `PostgresOpportunityRepository`. If another session holds the same run ID, the runner returns exit code `5` with `another run is active for run_id ...` and does not invoke the pipeline. The lock is released in `finally`; caller-provided connections and offline paths skip it. Migration processes do not take the lock.
- The full offline suite passed `864 passed, 12 skipped` when the PostgreSQL integration DSNs are unset; the native plugin unit suite passed `8 passed`, the native plugin PostgreSQL suite passed `4 passed`, the direct PostgreSQL suite passed `6 passed` with `0004` applied, and the new no-URL identity regression passed `2 passed`. These are hermetic/disposable-database results, not a live operational run.

## Native Hermes plugin path

The repository includes a separate thin plugin at `plugins/hermes_broker` (manifest name `jobquest-broker`). It is not a JobQuest-owned LLM broker or subsystem. It registers one strictly validated tool, `jobquest_run`, and auxiliary tasks `jobquest_l2` and `jobquest_evaluation`. The handler validates the tool schema, builds the existing PostgreSQL `PipelineDependencies`, supplies L2/evaluation/correction handlers that call the host-owned `ctx.llm.complete_structured(...)` with those task names, and invokes the existing `scripts.jobquest_run` dependency builder and `scripts.pipeline.run_pipeline`. Advisory locking, transaction ownership, commit/rollback, ledger and checkpoint semantics remain in the existing runner/pipeline. The plugin exposes no database, Sheets or Gmail operation and does not select providers, models, fallback routes, retries or proxy lifecycle.

The operator supplies the database connection (`JOBQUEST_DATABASE_URL` or discrete `JOBQUEST_DB_*` settings) and the existing candidate/preferences/manifest paths. The plugin defaults to `config/local/candidate.yaml`, `config/local/preferences.yaml` and `references/manifest.yaml`. For an installed copy outside the repository checkout, set `JOBQUEST_PLUGIN_ROOT` to the JobQuest repository root; without it the plugin fails closed with a clear root-resolution error. Do not request provider/model/task overrides from the plugin.

This path is implemented and isolated-tested only. It was verified with an isolated `HERMES_HOME`, a fake `ctx.llm`, disposable migrated PostgreSQL databases, and an installed-copy location outside the checkout with `JOBQUEST_PLUGIN_ROOT` set. It is not installed, enabled, trusted or activated in the active Hermes environment, and no live model, provider/fallback, operational discovery, Sheets write or Gmail send was performed. The direct runner's built-in proxy remains the interim bridge; do not remove it until the native path and any fallback are separately verified.

The no-URL identity fix is in `scripts/opportunity_repository.py::resolve_raw_listing`: the identity-review INSERT now has five parameters for five placeholders. URL-present linking and source behavior is unchanged. `tests/test_postgres_identity_no_url.py` covers URL-present linking/repeats and URL-absent ambiguity/repeats on PostgreSQL, including duplicate open-review behavior and no speculative merge.


## Lifecycle and cleanup

The managed proxy is owned by `run_request`: it starts only for a request that
selects both `hermes_proxy` handlers and stops it in a `finally` block. If
stopping fails or the proxy remains bound to its port, the runner does not
report success. For an otherwise successful pipeline it exits `6` and appends
`Hermes proxy cleanup failed: ...` to the result. If the pipeline also failed,
the original pipeline exit code is preserved and both failures are reported. The request's database connection is
closed and the proxy port release is confirmed before a successful cleanup is
returned.

## Live verification (outside pytest)

A real Hermes-authenticated model call can be checked without the normal
hermetic test suite:

```bash
python scripts/check_hermes_proxy_live.py
```

The script starts and stops the managed proxy, sends one ordinary completion,
and runs the real L2/final evaluation handlers against a minimal fixture. It
prints the model, content, usage, cost, and structured outputs. It has been
verified with `upstage/solar-mini-4-5:free` (content `OK`; L2 `RETAIN`;
evaluation schema-valid with `Insufficient Evidence`/Further Review for the
minimal fixture). It is not part of the pytest suite, does not require network
in ordinary tests, and does not run the full production pipeline.

## Reporting and Gmail

The Gmail workbook uses the base 22-column `Tracker` headers and rows; any v2
32-column row is projected to base 22 before xlsx construction, with the
assessment fields kept pipeline-internal and not written as workbook columns.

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

`tests/test_hermes_broker_plugin.py` covers plugin registration, the strict tool
schema, unknown-field rejection, delegation to the existing runner, task/tool
registration, L2/evaluation/correction handler schemas, provider-error
propagation, and schema-failure handling with a fake `ctx.llm`.
`tests/test_hermes_broker_integration.py` covers normal completion, invalid L2
correction, deferred/resume, provider-error persistence/lock release, and
ledger/checkpoint rows on a disposable migrated PostgreSQL database.
`tests/test_postgres_identity_no_url.py` covers URL-present and URL-absent
identity resolution, repeat ingest keys, duplicate open reviews and no
speculative merge.

`tests/test_research_verification_adapters_offline.py` covers research and URL
adapter normalization, missing/malformed/uncorrelated evidence, bounded retry
of transient failures without retrying malformed results, mandatory
blocking, optional omission/recovery, and runner adapter spec resolution.

## Limitations

- The runner and native plugin are offline/isolated-tested; the dedicated `jobquest` database/role are provisioned and TCP connectivity is verified, but no live JobQuest run via either path, repository/ledger write, or live Sheets/Gmail call has been executed. PostgreSQL migrations `0001`–`0004` were applied and schema-verified on a disposable integration database; the operational database remains at its separately approved version. Live pipeline/repository/ledger runtime remains unverified. The native plugin is not installed/enabled in the active Hermes environment and has no live provider/fallback verification. Historical base-schema Sheets execution is documented separately; it did not use this runner. Research/verification adapters are offline-tested with injected sources; the runner does not perform live fetches by itself. A real Hermes-authenticated proxy invocation with `upstage/solar-mini-4-5:free`,
a real L2/evaluation handler check, and a runner proxy-lifecycle check were
verified outside pytest, but the complete real-model pipeline was not run.
- The handler safeguards described above are implemented and offline-tested:
  omitted/offline-default handlers and `"default"` specs are rejected without
  explicit offline allowance, and invalid L2 without correction remains
  `NOT_EVALUATED`/Partial. The built-in adapter uses the managed local Hermes
  Nous proxy and is selected with `handlers.l2="hermes_proxy"` and
  `handlers.evaluation="hermes_proxy"`; it is offline-tested with injected
  transports and a fake managed-proxy lifecycle. A real model invocation was
  verified outside pytest; live uncertain-call reconciliation, live billing,
  and the complete real-model pipeline remain unverified.
- JobQuest does not add a multi-provider abstraction or model-selection option.
  Explicit `module:attribute` handlers remain available for a caller-supplied
  approved completion source, but no alternative provider is bundled.
- The Sheets adapter is wired to the existing base 22/20 and v2 32/24 functions and is offline-tested with the actual `_SheetsTrackerWriter`/`_SheetsRunHistoryWriter` adapters, including base/v2 row widths, protected fields, duplicate handling, header mismatch, and failure handling; it has not been exercised against a live workbook in this offline pass.
- Database/role provisioning and TCP connectivity are complete; migrations `0001`–`0004` have been applied and schema-verified on a disposable integration database, with no synthetic data. The operational database remains at its separately approved version. Migration execution, schema validity, constraints, and application connectivity are therefore complete for the applied disposable schema; live PostgreSQL pipeline/repository/ledger runtime remains an operational prerequisite.
- Gmail Approval 5 restrictions remain in `scripts/gmail.py`; the runner only
  enables the existing policy when explicitly authorized.
