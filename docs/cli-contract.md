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

Diagnostic logs must go to stderr. Credentials and secrets must never appear in requests, responses or logs.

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

### planner.initial

Payload:

```json
{
  "config": {},
  "execution_state": {
    "tasks": []
  }
}
```

Creates the initial search plan.

### planner.expand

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

Creates an adaptive expansion plan using execution observations and existing task state.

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
| INVALID_JSON | Input is not valid JSON |
| INVALID_REQUEST | Missing or invalid request fields |
| UNSUPPORTED_OPERATION | Operation is not implemented |
| INPUT_ERROR | CLI input could not be read |
| INTERNAL_ERROR | Unexpected internal failure |

## Process exit codes

| Code | Meaning |
|---|---|
| 0 | Successful operation |
| 2 | Invalid input or request |
| 3 | Unsupported operation |
| 5 | Unexpected internal error |

The JSON response is authoritative. Hermes should not depend on Python traceback text or internal exception names.

## Compatibility

New operations may be added without changing the request and response envelopes.

Breaking changes to the envelope require a contract version change.

Provider credentials must be obtained from the Python runtime's configured environment, never supplied by Hermes in the request payload.

The CLI must not initiate unapproved paid usage.
