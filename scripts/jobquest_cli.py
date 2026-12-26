"""JobQuest JSON CLI boundary.

Reads one JSON request from stdin and writes one JSON response to stdout.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

try:
    from . import (
        adaptive_search_planner as planner,
        discovery_orchestrator as discovery,
        planner_config_adapter,
        assessment_workflow,
        career_decision_support,
        employer_intelligence,
        jobquest_reporting,
        resume_intelligence_workflow,
    )
    from . import jobquest_db
except ImportError:
    import adaptive_search_planner as planner
    from scripts import discovery_orchestrator as discovery
    from scripts import planner_config_adapter
    from scripts import (
        assessment_workflow,
        career_decision_support,
        employer_intelligence,
        jobquest_reporting,
        resume_intelligence_workflow,
    )
    from scripts import jobquest_db


CLI_VERSION = 1

EXIT_SUCCESS = 0
EXIT_INVALID_REQUEST = 2
EXIT_UNSUPPORTED_OPERATION = 3
EXIT_INTERNAL_ERROR = 5

SUPPORTED_OPERATIONS = {
    "planner.initial",
    "planner.expand",
    "discovery.execute",
    "assessment.prepare",
    "assessment.submit",
    "assessment.submit_continuation",
    "assessment.status",
    "assessment.finalize",
    "assessment.reporting_sync",
    "assessment.protect",
    "career_decision_support.report",
    "employer_intelligence.persist",
    "resume.prepare",
    "resume.submit",
    "resume.readback",
    "database.health",
}


def _load_project_env() -> None:
    """Load KEY=VALUE pairs from the project's .env into os.environ.

    The CLI reads provider credentials from the process environment. The
    project stores them in .env, so load those values without overriding
    anything already present in the real environment.
    """

    env_path = Path(__file__).resolve().parents[1] / ".env"

    if not env_path.is_file():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        if (
            len(value) >= 2
            and value[0] == value[-1]
            and value[0] in {"'", '"'}
        ):
            value = value[1:-1]

        if key and key not in os.environ:
            os.environ[key] = value


def error_response(
    code: str,
    message: str,
    request_id=None,
) -> dict:
    return {
        "version": CLI_VERSION,
        "request_id": request_id,
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "retryable": False,
        },
    }



def handle_request(request: dict) -> tuple[dict, int]:
    """Validate and dispatch one JSON CLI request."""

    request_id = None

    if not isinstance(request, dict):
        return (
            error_response(
                "INVALID_REQUEST",
                "Request must be a JSON object",
            ),
            EXIT_INVALID_REQUEST,
        )

    request_id = request.get("request_id")

    if request_id is not None and (
        not isinstance(request_id, str)
        or not request_id.strip()
        or len(request_id) > 128
    ):
        return (
            error_response(
                "INVALID_REQUEST",
                "request_id must be a non-empty string of at most 128 characters",
            ),
            EXIT_INVALID_REQUEST,
        )

    if (
        type(request.get("version")) is not int
        or request["version"] != CLI_VERSION
    ):
        return (
            error_response(
                "INVALID_REQUEST",
                f"Unsupported or missing contract version; expected {CLI_VERSION}",
                request_id,
            ),
            EXIT_INVALID_REQUEST,
        )

    operation = request.get("operation")

    if not isinstance(operation, str) or not operation:
        return (
            error_response(
                "INVALID_REQUEST",
                "operation must be a non-empty string",
                request_id,
            ),
            EXIT_INVALID_REQUEST,
        )

    if operation not in SUPPORTED_OPERATIONS:
        return (
            error_response(
                "UNSUPPORTED_OPERATION",
                f"Unsupported operation: {operation}",
                request_id,
            ),
            EXIT_UNSUPPORTED_OPERATION,
        )

    payload = request.get("payload")

    if not isinstance(payload, dict):
        return (
            error_response(
                "INVALID_REQUEST",
                "payload must be a JSON object",
                request_id,
            ),
            EXIT_INVALID_REQUEST,
        )

    try:
        if operation == "database.health":
            if payload:
                return (
                    error_response(
                        "INVALID_REQUEST",
                        "database.health accepts an empty object only",
                        request_id,
                    ),
                    EXIT_INVALID_REQUEST,
                )
            workflow_result = jobquest_db.database_health()
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS
                if workflow_result.get("ok")
                else EXIT_INVALID_REQUEST,
            )
        elif operation in {"planner.initial", "planner.expand"}:
            config = payload.get("config")

            if config is None:
                config = planner_config_adapter.load_planner_config()

            elif not isinstance(config, dict):
                raise ValueError(
                    "payload.config must be an object"
                )

            known_tasks = planner._load_execution_state({
                "execution_state": payload.get(
                    "execution_state",
                    {"tasks": []},
                )
            })

            if operation == "planner.initial":
                result = planner.build_initial_plan(
                    config,
                    known_tasks=known_tasks,
                )

            else:
                observations = payload.get("observations", [])

                if not isinstance(observations, list):
                    raise ValueError(
                        "payload.observations must be a list"
                    )

                result = planner.build_expansion_plan(
                    config,
                    observations,
                    known_tasks=known_tasks,
                )

        elif operation == "assessment.reporting_sync":
            workflow_result = jobquest_reporting.sync_finalized_assessment(payload)
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS if workflow_result.get("ok") else EXIT_INVALID_REQUEST,
            )
        elif operation in {
    "assessment.prepare",
    "assessment.submit",
    "assessment.submit_continuation",
    "assessment.status",
    "assessment.finalize",
    "assessment.protect",
}:
            operation_function = {
                "assessment.prepare": assessment_workflow.prepare_assessment,
                "assessment.submit": assessment_workflow.submit_assessment,
                "assessment.submit_continuation": (
                    assessment_workflow.submit_continuation_assessment
                ),
                "assessment.status": assessment_workflow.assessment_status,
                "assessment.finalize": assessment_workflow.finalize_assessment,
                "assessment.protect": assessment_workflow.protect_historical_assessments,
            }[operation]
            workflow_result = operation_function(payload)
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS if workflow_result.get("ok") else EXIT_INVALID_REQUEST,
            )
        elif operation == "career_decision_support.report":
            workflow_result = career_decision_support.report_career_decision_support(
                payload
            )
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS if workflow_result.get("ok") else EXIT_INVALID_REQUEST,
            )
        elif operation == "employer_intelligence.persist":
            workflow_result = employer_intelligence.persist_employer_intelligence(
                payload
            )
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS if workflow_result.get("ok") else EXIT_INVALID_REQUEST,
            )
        elif operation == "resume.readback":
            workflow_result = (
                resume_intelligence_workflow.read_resume_intelligence(payload)
            )
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS if workflow_result.get("ok") else EXIT_INVALID_REQUEST,
            )
        elif operation in {"resume.prepare", "resume.submit"}:
            operation_function = (
                resume_intelligence_workflow.prepare_resume_intelligence
                if operation == "resume.prepare"
                else resume_intelligence_workflow.submit_resume_intelligence
            )
            workflow_result = operation_function(payload)
            return (
                {
                    "version": CLI_VERSION,
                    "request_id": request_id,
                    "ok": bool(workflow_result.get("ok")),
                    "result": workflow_result,
                },
                EXIT_SUCCESS if workflow_result.get("ok") else EXIT_INVALID_REQUEST,
            )
        else:
            plan = payload.get("plan")

            if plan is None and "execution_state" in payload:
                execution_state = payload["execution_state"]

                if not isinstance(execution_state, dict):
                    raise ValueError(
                        "payload.execution_state must be an object"
                    )

                plan = {
                    "tasks": execution_state.get("tasks")
                }

            if not isinstance(plan, dict):
                raise ValueError(
                    "payload.plan must be an object"
                )

            allow_apify_execution = payload.get(
                "allow_apify_execution",
                False,
            )

            allow_apify_collection = payload.get(
                "allow_apify_collection",
                True,
            )

            if not isinstance(allow_apify_execution, bool):
                raise ValueError(
                    "payload.allow_apify_execution must be a boolean"
                )

            if not isinstance(allow_apify_collection, bool):
                raise ValueError(
                    "payload.allow_apify_collection must be a boolean"
                )

            api_keys = {
                "jooble": os.environ.get("JOOBLE_API_KEY"),
                "apify": os.environ.get("APIFY_API_TOKEN"),
            }

            result = discovery.execute_discovery(
                plan,
                allow_apify_execution=allow_apify_execution,
                allow_apify_collection=allow_apify_collection,
                api_keys=api_keys,
            )

        return (
            {
                "version": CLI_VERSION,
                "request_id": request_id,
                "ok": True,
                "result": result,
            },
            EXIT_SUCCESS,
        )

    except ValueError as exc:
        return (
            error_response(
                "INVALID_REQUEST",
                str(exc),
                request_id,
            ),
            EXIT_INVALID_REQUEST,
        )

    except Exception:
        return (
            error_response(
                "INTERNAL_ERROR",
                "An unexpected internal error occurred",
                request_id,
            ),
            EXIT_INTERNAL_ERROR,
        )



def main() -> int:
    """Read one request and emit exactly one JSON response."""

    _load_project_env()

    try:
        raw = sys.stdin.read()
        request = json.loads(raw)

    except json.JSONDecodeError:
        response = error_response(
            "INVALID_JSON",
            "Input is not valid JSON",
        )
        exit_code = EXIT_INVALID_REQUEST

    except OSError:
        response = error_response(
            "INPUT_ERROR",
            "Unable to read CLI input",
        )
        exit_code = EXIT_INVALID_REQUEST

    else:
        response, exit_code = handle_request(request)

    sys.stdout.write(
        json.dumps(response, indent=2, ensure_ascii=False) + "\n"
    )

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
