# JobQuest JSON CLI Contract

## Purpose

The CLI is the stable boundary between Hermes and the JobQuest Python engine.

Hermes sends one JSON request through stdin and receives one JSON response through stdout.

The contract is independent of provider APIs and internal Python implementation details.

## Invocation

```bash
uv run jobquest
```

The CLI reads exactly one JSON request from stdin.

It writes exactly one JSON response to stdout.

Diagnostic logs must go to stderr. Credentials and secrets must never appear in requests, responses, or logs.

## Request envelope

Every request must contain:

| Field | Type | Required |
|---|---|---|
| version | integer | Yes |
| request_id | string | No |
| operation | string | Yes |
| payload | object | Yes |

The current contract version is `1`.

## Supported operations

### 1. planner.initial

Creates the initial search plan.

Payload:

```json
{
  "config": {},
  "execution_state": {
    "tasks": []
  }
}
```

Fields:

- `config`: Candidate, search, and source configuration.
- `execution_state`: Optional state from a previous discovery cycle. Defaults to an empty task list.

### 2. planner.expand

Creates an adaptive expansion plan using execution observations and existing task state.

Payload:

```json
{
  "config": {},
  "observations": [],
  "execution_state": {
    "tasks": []
  }
}
```

Fields:

- `config`: Candidate, search, and source configuration.
- `observations`: Discovery observations used to guide further searches. Defaults to an empty list.
- `execution_state`: Optional state from a previous discovery cycle.

### 3. discovery.execute

Executes planned searches and collects results from eligible sources. It can also resume collection of previously started Apify Actor runs.

Payload:

```json
{
  "plan": {
    "tasks": []
  },
  "allow_apify_execution": false,
  "allow_apify_collection": true
}
```

Alternatively, an existing execution state can be supplied:

```json
{
  "execution_state": {
    "tasks": []
  },
  "allow_apify_execution": false,
  "allow_apify_collection": true
}
```

The CLI converts the supplied execution state into a discovery plan for processing.

#### Payload fields

| Field | Type | Required | Default |
|---|---|---|---|
| `plan` | object | One of `plan` or `execution_state` | — |
| `execution_state` | object | One of `plan` or `execution_state` | — |
| `allow_apify_execution` | boolean | No | `false` |
| `allow_apify_collection` | boolean | No | `true` |

Both permission fields must be actual JSON booleans.

#### Apify permission behaviour

Apify execution and collection are controlled independently.

**`allow_apify_execution`**

Controls whether new Apify Actor runs may be started.

- Defaults to `false`.
- Must be explicitly enabled to start new Actor runs.
- The shared daily Apify execution quota remains in force.

**`allow_apify_collection`**

Controls whether previously started, running Apify Actor runs may be collected.

- Defaults to `true`.
- Can be disabled independently.
- Collection checks the existing run status and, when completed, retrieves its dataset.
- Collection is bounded: it does not poll repeatedly or retry automatically.
- Collection does not start a new Actor run or consume an additional daily Actor execution quota slot.
- Collection still makes external API requests.

The daily execution quota does not enforce the monthly $5 Apify compute allowance. The monthly allowance must therefore be monitored separately.

These permissions apply to Apify tasks. Other providers follow their respective execution and credential requirements.

#### Example: allow new Apify executions

```json
{
  "plan": {
    "tasks": []
  },
  "allow_apify_execution": true,
  "allow_apify_collection": true
}
```

#### Example: collect existing runs without starting new ones

```json
{
  "execution_state": {
    "tasks": []
  },
  "allow_apify_execution": false,
  "allow_apify_collection": true
}
```

#### Example: disable all Apify interaction

```json
{
  "plan": {
    "tasks": []
  },
  "allow_apify_execution": false,
  "allow_apify_collection": false
}
```

## Provider credentials

Provider credentials are obtained from the Python runtime's configured environment.

Currently supported environment variables include:

| Provider | Environment variable(s) |
|---|---|
| Jooble | `JOOBLE_API_KEY` |
| Adzuna | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |
| Apify (Naukri and Indeed Actors) | `APIFY_API_TOKEN` |

Credentials must never be supplied by Hermes in the JSON request payload.

Missing credentials or provider-specific failures must be represented through the discovery result rather than exposing secrets.

### Environment loading

The JSON CLI calls `_load_project_env()` before reading its request from stdin. The loader sets only keys that are not already present in the process environment, so process environment variables take precedence over `.env` values. Provider credentials can therefore be supplied through either the process environment or the private project `.env`; they are never supplied by Hermes in the JSON request payload. A missing `.env` is not an error.

## Discovery result

A successful `discovery.execute` response contains a result with the following structure:

| Field | Description |
|---|---|
| `jobs` | Collected job records |
| `job_count` | Number of collected jobs |
| `task_results` | Results from tasks processed during this execution |
| `execution_state` | Updated task state, including task status and metadata |
| `observations` | Observations derived from task outcomes |
| `pending_tasks` | Tasks still planned or running |
| `failed_tasks` | Tasks that failed or were blocked |
| `summary` | Aggregate task and job counts |

The execution state should be preserved between discovery cycles. It allows subsequent calls to resume eligible running tasks without unnecessarily starting new Actor runs.

The result may contain additional fields as the discovery engine evolves.

### 4. career_decision_support.report

Builds a read-only Career Decision Support report from persisted candidate, assessment, opportunity and Employer Intelligence evidence for an existing run. It does not write database records, rerun discovery/L1/L2, rebuild Employer Intelligence, or change assessment outcomes.

Payload:

```json
{
  "run_id": "jq-fresh-20261222t102600z",
  "write_report": false,
  "report_path": "reports/JobQuest_Career_Decision_Support_<run_id>.md"
}
```

Fields:

- `run_id`: string; required; must identify one run with current L2 work items.
- `opportunity_ids`: optional string array; when omitted, all L2-scope opportunities in the run are included. Unknown IDs or IDs outside the run fail closed.
- `write_report`: optional boolean; default `false`. When true, writes the Markdown report to `report_path` or a default `reports/JobQuest_Career_Decision_Support_<run_id>.md` path.
- `report_path`: optional string; must be a string when supplied. Defaults to the reports path when `write_report` is true and no path is supplied.

The result contains `ok`, `run_id`, `count`, `report` (structured evidence and recommendations) and `markdown`. The report is information-gated when all scoped assessments are `INSUFFICIENT_INFORMATION`; it does not rank opportunities or recommend applications.

## Success response

```json
{
  "version": 1,
  "request_id": "run-001",
  "ok": true,
  "result": {}
}
```

## Error response

```json
{
  "version": 1,
  "request_id": "run-001",
  "ok": false,
  "error": {
    "code": "INVALID_REQUEST",
    "message": "Description of the error",
    "retryable": false
  }
}
```

## Error codes

| Code | Meaning |
|---|---|
| `INVALID_JSON` | Input is not valid JSON |
| `INVALID_REQUEST` | Missing or invalid request fields |
| `UNSUPPORTED_OPERATION` | Operation is not implemented |
| `INPUT_ERROR` | CLI input could not be read |
| `INTERNAL_ERROR` | Unexpected internal failure |

## Process exit codes

| Code | Meaning |
|---|---|
| 0 | Successful operation |
| 2 | Invalid input or request |
| 3 | Unsupported operation |
| 5 | Unexpected internal error |

The JSON response is authoritative. Hermes should not depend on Python traceback text or internal exception names.

## Compatibility and safety

- New operations may be added without changing the request and response envelopes.
- Breaking changes to the envelope require a contract version change.
- Provider credentials must be obtained from the Python runtime's configured environment, never supplied by Hermes in the request payload.
- New paid Apify Actor executions must remain opt-in.
- Existing Actor collection must remain independently controllable.
- The CLI must not silently initiate unapproved paid usage.
- Execution state should be retained by the calling integration so that discovery can resume across separate invocations.
