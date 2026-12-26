"""JobQuest CLI bridge and Hermes tool handlers."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .schemas import (
    JOBQUEST_ASSESSMENT_STATUS,
    JOBQUEST_PREPARE_ASSESSMENT,
    JOBQUEST_SUBMIT_ASSESSMENT,
)


def _resolve_project_root() -> Path:
    """Resolve the JobQuest checkout root for source or installed copies.

    Installed copies live outside the repository, so the operator supplies
    ``JOBQUEST_PLUGIN_ROOT``; a bad value fails closed rather than importing
    from the wrong location.
    """

    configured = os.environ.get("JOBQUEST_PLUGIN_ROOT")
    default_root = Path(__file__).resolve().parents[2]
    if (default_root / "scripts" / "jobquest_cli.py").is_file():
        return default_root
    if configured:
        root = Path(configured).expanduser().resolve()
        if not (root / "scripts" / "jobquest_cli.py").is_file():
            raise RuntimeError(
                "JobQuest plugin root not found at "
                f"{root}; set JOBQUEST_PLUGIN_ROOT to the JobQuest repository root"
            )
        return root
    raise RuntimeError(
        "JobQuest plugin root not found; set JOBQUEST_PLUGIN_ROOT to the "
        "JobQuest repository root"
    )


# This resolves to the JobQuest repository root by default.
PROJECT_ROOT = _resolve_project_root()

CLI_COMMAND = ["uv", "run", "jobquest"]
CLI_TIMEOUT_SECONDS = 300


def _run_cli(operation: str, payload: dict) -> dict:
    """Send one JSON request to the JobQuest CLI."""

    request = {
        "version": 1,
        "operation": operation,
        "payload": payload,
    }

    try:
        # Hermes runtime module; intentionally not resolvable by the JobQuest project type checker.
        from agent.session_client_env import bound_client_env  # pyright: ignore[reportMissingImports]
    except ImportError:
        return {
            "ok": False,
            "error": {
                "code": "SESSION_ENVIRONMENT_INVALID",
                "message": (
                    "JobQuest bridge cannot import the Hermes session client "
                    "environment; refusing to run without explicit session-bound "
                    "database settings"
                ),
            },
        }

    session_environment = bound_client_env()
    if not isinstance(session_environment, dict):
        return {
            "ok": False,
            "error": {
                "code": "SESSION_ENVIRONMENT_INVALID",
                "message": (
                    "JobQuest bridge received an invalid Hermes session "
                    "environment; refusing to run without explicit session-bound "
                    "database settings"
                ),
            },
        }

    database_url = session_environment.get("JOBQUEST_DATABASE_URL")
    pgpassfile = session_environment.get("JOBQUEST_PG_FILE")
    if not isinstance(database_url, str) or not database_url.strip():
        return {
            "ok": False,
            "error": {
                "code": "SESSION_ENVIRONMENT_INVALID",
                "message": (
                    "JobQuest bridge missing or invalid session-bound setting: "
                    "JOBQUEST_DATABASE_URL; refusing to run without explicit "
                    "environment"
                ),
            },
        }
    if not isinstance(pgpassfile, str) or not pgpassfile.strip():
        return {
            "ok": False,
            "error": {
                "code": "SESSION_ENVIRONMENT_INVALID",
                "message": (
                    "JobQuest bridge missing or invalid session-bound setting: "
                    "JOBQUEST_PG_FILE; refusing to run without explicit environment"
                ),
            },
        }
    if not os.path.isabs(pgpassfile) or not os.path.isfile(pgpassfile) or not os.access(pgpassfile, os.R_OK):
        return {
            "ok": False,
            "error": {
                "code": "SESSION_ENVIRONMENT_INVALID",
                "message": (
                    "JobQuest bridge requires JOBQUEST_PG_FILE to name an absolute, "
                    "readable regular file; refusing to run"
                ),
            },
        }

    cli_environment = os.environ.copy()
    cli_environment["JOBQUEST_DATABASE_URL"] = database_url
    cli_environment["PGPASSFILE"] = pgpassfile
    cli_environment.pop("JOBQUEST_PG_FILE", None)

    try:
        completed = subprocess.run(
            CLI_COMMAND,
            cwd=PROJECT_ROOT,
            env=cli_environment,
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT_SECONDS,
            check=False,
        )

    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": {
                "code": "CLI_TIMEOUT",
                "message": (
                    "JobQuest CLI exceeded its execution time limit."
                ),
            },
        }

    except OSError:
        return {
            "ok": False,
            "error": {
                "code": "CLI_LAUNCH_ERROR",
                "message": (
                    "Unable to launch the JobQuest CLI. "
                    "Check that uv is installed and available."
                ),
            },
        }

    try:
        response = json.loads(completed.stdout)

    except (json.JSONDecodeError, TypeError):
        return {
            "ok": False,
            "error": {
                "code": "INVALID_CLI_RESPONSE",
                "message": (
                    "JobQuest CLI did not return a valid JSON response."
                ),
            },
        }

    if not isinstance(response, dict):
        return {
            "ok": False,
            "error": {
                "code": "INVALID_CLI_RESPONSE",
                "message": "JobQuest CLI returned an invalid response.",
            },
        }

    return response


def _error(message: str, code: str = "PLUGIN_ERROR") -> str:
    return json.dumps({
        "ok": False,
        "error": {
            "code": code,
            "message": message,
        },
    })


def _success(data: dict) -> str:
    return json.dumps(
        {"ok": True, **data},
        ensure_ascii=False,
    )


def _execute_plan(
    plan: dict,
    *,
    allow_apify_execution: bool = False,
) -> dict:
    """Execute a planner-generated discovery plan."""

    return _run_cli(
        "discovery.execute",
        {
            "plan": plan,
            "allow_apify_execution": allow_apify_execution,
            "allow_apify_collection": True,
        },
    )


def _save_execution_result(state, result: dict) -> None:
    """Persist only the data required to resume or expand discovery."""

    execution_state = result.get("execution_state")

    if isinstance(execution_state, dict):
        state.set("execution_state", execution_state)

    observations = result.get("observations", [])

    if isinstance(observations, list):
        state.set("observations", observations)


def _discovery_output(result: dict) -> dict:
    """Return the useful discovery result to Hermes."""

    return {
        "jobs": result.get("jobs", []),
        "job_count": result.get("job_count", 0),
        "summary": result.get("summary", {}),
        "pending_tasks": result.get("pending_tasks", []),
        "failed_tasks": result.get("failed_tasks", []),
        "observations": result.get("observations", []),
    }


def build_handlers(state):
    """Create tool handlers bound to Hermes persistent plugin state."""

    def jobquest_search(args: dict, **kwargs) -> str:
        """Start an initial discovery cycle."""

        try:
            allow_apify_execution = args.get(
                "allow_apify_execution",
                False,
            )

            if not isinstance(allow_apify_execution, bool):
                return _error(
                    "allow_apify_execution must be a boolean.",
                    "INVALID_ARGUMENT",
                )

            previous_state = state.get(
                "execution_state",
                default={"tasks": []},
            )

            planner_response = _run_cli(
                "planner.initial",
                {
                    "execution_state": previous_state,
                },
            )

            if not planner_response.get("ok"):
                return _success({
                    "stage": "planning",
                    "cli_response": planner_response,
                })

            plan = planner_response.get("result")

            if not isinstance(plan, dict):
                return _error(
                    "Planner did not return a valid plan.",
                    "INVALID_PLAN",
                )

            discovery_response = _execute_plan(
                plan,
                allow_apify_execution=allow_apify_execution,
            )

            if not discovery_response.get("ok"):
                return _success({
                    "stage": "execution",
                    "cli_response": discovery_response,
                })

            result = discovery_response.get("result", {})

            _save_execution_result(state, result)

            return _success({
                "operation": "jobquest_search",
                **_discovery_output(result),
            })

        except Exception:
            return _error(
                "An unexpected error occurred during JobQuest search."
            )

    def jobquest_resume(args: dict, **kwargs) -> str:
        """Collect results from previously started searches."""

        try:
            allow_apify_collection = args.get(
                "allow_apify_collection",
                True,
            )

            if not isinstance(allow_apify_collection, bool):
                return _error(
                    "allow_apify_collection must be a boolean.",
                    "INVALID_ARGUMENT",
                )

            execution_state = state.get(
                "execution_state",
                default=None,
            )

            if not isinstance(execution_state, dict):
                return _error(
                    "No saved discovery state exists. "
                    "Run jobquest_search first.",
                    "NO_EXECUTION_STATE",
                )

            response = _run_cli(
                "discovery.execute",
                {
                    "execution_state": execution_state,
                    "allow_apify_execution": False,
                    "allow_apify_collection": allow_apify_collection,
                },
            )

            if not response.get("ok"):
                return _success({
                    "stage": "collection",
                    "cli_response": response,
                })

            result = response.get("result", {})

            _save_execution_result(state, result)

            return _success({
                "operation": "jobquest_resume",
                **_discovery_output(result),
            })

        except Exception:
            return _error(
                "An unexpected error occurred while resuming JobQuest."
            )

    def jobquest_expand(args: dict, **kwargs) -> str:
        """Create and execute an adaptive expansion plan."""

        try:
            allow_apify_execution = args.get(
                "allow_apify_execution",
                False,
            )

            if not isinstance(allow_apify_execution, bool):
                return _error(
                    "allow_apify_execution must be a boolean.",
                    "INVALID_ARGUMENT",
                )

            execution_state = state.get(
                "execution_state",
                default=None,
            )

            if not isinstance(execution_state, dict):
                return _error(
                    "No saved discovery state exists. "
                    "Run jobquest_search first.",
                    "NO_EXECUTION_STATE",
                )

            observations = state.get(
                "observations",
                default=[],
            )

            planner_response = _run_cli(
                "planner.expand",
                {
                    "execution_state": execution_state,
                    "observations": observations,
                },
            )

            if not planner_response.get("ok"):
                return _success({
                    "stage": "planning",
                    "cli_response": planner_response,
                })

            plan = planner_response.get("result")

            if not isinstance(plan, dict):
                return _error(
                    "Expansion planner did not return a valid plan.",
                    "INVALID_PLAN",
                )

            discovery_response = _execute_plan(
                plan,
                allow_apify_execution=allow_apify_execution,
            )

            if not discovery_response.get("ok"):
                return _success({
                    "stage": "execution",
                    "cli_response": discovery_response,
                })

            result = discovery_response.get("result", {})

            _save_execution_result(state, result)

            return _success({
                "operation": "jobquest_expand",
                **_discovery_output(result),
            })

        except Exception:
            return _error(
                "An unexpected error occurred during JobQuest expansion."
            )

    def _assessment_response(operation: str, cli_response: dict) -> str:
        result = cli_response.get("result", cli_response)
        if not isinstance(result, dict):
            return _error("Assessment response was not an object.", "INVALID_RESPONSE")
        return json.dumps(
            {"operation": operation, **result},
            ensure_ascii=False,
        )

    def _resume_response(operation: str, cli_response: dict) -> str:
        result = cli_response.get("result", cli_response)
        if not isinstance(result, dict):
            return _error("Resume Intelligence response was not an object.", "INVALID_RESPONSE")
        return json.dumps(
            {"operation": operation, **result},
            ensure_ascii=False,
        )

    def jobquest_prepare_resume(args: dict, **kwargs) -> str:
        """Prepare deterministic Resume Intelligence context and contract.

        Hermes Agent generates the analysis and any correction. This tool only
        builds/persists the prompt, evidence and attempt ledger.
        """

        try:
            required = ("run_id", "candidate", "preferences")
            missing = [key for key in required if key not in args]
            if missing:
                return _error(
                    "Missing required prepare fields: " + ", ".join(missing),
                    "INVALID_ARGUMENT",
                )
            cli_response = _run_cli("resume.prepare", args)
            return _resume_response("jobquest_prepare_resume", cli_response)
        except Exception:
            return _error(
                "An unexpected error occurred while preparing Resume Intelligence."
            )

    def jobquest_submit_resume(args: dict, **kwargs) -> str:
        """Validate and persist a Hermes-generated Resume Intelligence result."""

        try:
            required = ("run_id", "completion")
            missing = [key for key in required if key not in args]
            if missing:
                return _error(
                    "Missing required submit fields: " + ", ".join(missing),
                    "INVALID_ARGUMENT",
                )
            cli_response = _run_cli("resume.submit", args)
            return _resume_response("jobquest_submit_resume", cli_response)
        except Exception:
            return _error(
                "An unexpected error occurred while submitting Resume Intelligence."
            )

    def jobquest_prepare_assessment(args: dict, **kwargs) -> str:
        """Prepare deterministic assessment context and contracts.

        This is an application-facing tool. It does not invoke a model or
        provider; Hermes supplies the generated submissions separately.
        """

        try:
            required = (
                "run_id",
                "raw_listings",
                "candidate",
                "preferences",
                "manifest",
            )
            missing = [key for key in required if key not in args]
            if missing:
                return _error(
                    "Missing required prepare fields: " + ", ".join(missing),
                    "INVALID_ARGUMENT",
                )
            cli_response = _run_cli(
                "assessment.prepare",
                args,
            )
            return _assessment_response("jobquest_prepare_assessment", cli_response)
        except Exception:
            return _error(
                "An unexpected error occurred while preparing assessments."
            )

    def jobquest_submit_assessment(args: dict, **kwargs) -> str:
        """Validate and persist Hermes-generated assessment submissions.

        Structured correction requests are returned to Hermes. JobQuest does
        not generate correction text and never invokes a model.
        """

        try:
            required = (
                "run_id",
                "raw_listings",
                "submissions",
                "candidate",
                "preferences",
                "manifest",
            )
            missing = [key for key in required if key not in args]
            if missing:
                return _error(
                    "Missing required submit fields: " + ", ".join(missing),
                    "INVALID_ARGUMENT",
                )
            submissions = args.get("submissions")
            if not isinstance(submissions, list) or not submissions:
                return _error(
                    "submissions must be a non-empty array.",
                    "INVALID_ARGUMENT",
                )
            cli_response = _run_cli(
                "assessment.submit",
                args,
            )
            return _assessment_response("jobquest_submit_assessment", cli_response)
        except Exception:
            return _error(
                "An unexpected error occurred while submitting assessments."
            )

    def jobquest_submit_continuation_assessment(args: dict, **kwargs) -> str:
        """Submit L2 results against an approved continuation scope revision.

        The continuation path never calls run_pipeline, never upserts raw
        listings, never resolves identities and never evaluates L1.
        """

        try:
            required = (
                "run_id",
                "expected_scope_id",
                "expected_context_fingerprint",
                "expected_raw_listing_ids",
                "expected_opportunity_ids",
                "expected_l1_ids",
                "candidate",
                "preferences",
                "manifest",
                "submissions",
            )
            missing = [key for key in required if key not in args]
            if missing:
                return _error(
                    "Missing required continuation submission fields: "
                    + ", ".join(missing),
                    "INVALID_ARGUMENT",
                )
            cli_response = _run_cli(
                "assessment.submit_continuation",
                args,
            )
            return _assessment_response(
                "jobquest_submit_continuation_assessment", cli_response
            )
        except Exception:
            return _error(
                "An unexpected error occurred while submitting continuation assessments."
            )

    def jobquest_assessment_status(args: dict, **kwargs) -> str:
        """Read durable assessment scope and work status without writes."""

        try:
            required = ("run_id",)
            missing = [key for key in required if key not in args]
            if missing:
                return _error(
                    "Missing required status fields: " + ", ".join(missing),
                    "INVALID_ARGUMENT",
                )
            cli_response = _run_cli("assessment.status", args)
            return _assessment_response("jobquest_assessment_status", cli_response)
        except Exception:
            return _error(
                "An unexpected error occurred while reading assessment status."
            )

    def jobquest_database_health(args: dict, **kwargs) -> str:
        """Read-only PostgreSQL health and identity through the CLI bridge."""

        try:
            if not isinstance(args, dict) or args:
                return json.dumps({"ok": False})
            cli_response = _run_cli("database.health", {})
            result = cli_response.get("result", cli_response)
            if not isinstance(result, dict):
                return json.dumps({
                    "ok": False,
                    "error": {"code": "DATABASE_HEALTH_FAILED"},
                })
            allowed = {
                "ok",
                "database",
                "user",
                "server_version",
                "schema_migrations",
                "schema_version",
                "persistence_mode",
            }
            sanitized = {
                key: value for key, value in result.items() if key in allowed
            }
            if sanitized.get("ok") is not True:
                error_code = "DATABASE_HEALTH_FAILED"
                for response in (cli_response, result):
                    error = response.get("error")
                    code = error.get("code") if isinstance(error, dict) else None
                    if isinstance(code, str) and re.fullmatch(
                        r"[A-Z][A-Z0-9_]{0,63}", code
                    ):
                        error_code = code
                        break
                sanitized = {
                    "ok": False,
                    "error": {"code": error_code},
                    **{
                        key: value
                        for key, value in sanitized.items()
                        if key == "persistence_mode"
                    },
                }
            return json.dumps(sanitized, ensure_ascii=False)
        except Exception:
            return json.dumps({
                "ok": False,
                "error": {"code": "DATABASE_HEALTH_FAILED"},
            })

    def jobquest_protect_historical_assessments(args: dict, **kwargs) -> str:
        """Explicitly preserve valid terminal results predating a prepared scope."""

        try:
            if not args.get("run_id") or not isinstance(args.get("assessments"), list):
                return _error("run_id and assessments are required.", "INVALID_ARGUMENT")
            cli_response = _run_cli("assessment.protect", args)
            return _assessment_response("jobquest_protect_historical_assessments", cli_response)
        except Exception:
            return _error("An unexpected error occurred while protecting historical assessments.")

    def jobquest_finalize_assessment(args: dict, **kwargs) -> str:
        """Finalize assessment, then synchronize persisted rows to Sheets."""

        try:
            if not args.get("run_id"):
                return _error("run_id is required.", "INVALID_ARGUMENT")
            cli_response = _run_cli("assessment.finalize", args)
            result = cli_response.get("result", cli_response)
            if not isinstance(result, dict):
                return _error("Assessment response was not an object.", "INVALID_RESPONSE")
            if (
                cli_response.get("ok") is not True
                or result.get("ok") is False
                or result.get("status") != "Completed"
            ):
                return _assessment_response("jobquest_finalize_assessment", cli_response)

            try:
                sync_response = _run_cli(
                    "assessment.reporting_sync",
                    {"run_id": args["run_id"]},
                )
                sync_result = sync_response.get("result", sync_response)
                if not isinstance(sync_result, dict):
                    sync_result = {
                        "ok": False,
                        "run_id": args["run_id"],
                        "status": "FAILED",
                        "error": {
                            "code": "INVALID_SYNC_RESPONSE",
                            "message": "Google Sheets sync returned a non-object response.",
                        },
                    }
                elif sync_response.get("ok") is not True and sync_result.get("ok") is not False:
                    sync_result = {
                        "ok": False,
                        "run_id": args["run_id"],
                        "status": "FAILED",
                        "error": {
                            "code": "SHEETS_SYNC_FAILED",
                            "message": "Google Sheets synchronization failed at the CLI boundary.",
                        },
                    }
            except Exception as exc:
                sync_result = {
                    "ok": False,
                    "run_id": args["run_id"],
                    "status": "FAILED",
                    "error": {
                        "code": "SHEETS_SYNC_FAILED",
                        "message": str(exc)[:500] or type(exc).__name__,
                    },
                }
            result["reporting"] = sync_result
            result["reporting_status"] = sync_result.get("status", "FAILED")
            return json.dumps(
                {"operation": "jobquest_finalize_assessment", **result},
                ensure_ascii=False,
            )
        except Exception:
            return _error(
                "An unexpected error occurred while finalizing assessment."
            )

    return {
        "jobquest_search": jobquest_search,
        "jobquest_resume": jobquest_resume,
        "jobquest_expand": jobquest_expand,
        "jobquest_prepare_resume": jobquest_prepare_resume,
        "jobquest_submit_resume": jobquest_submit_resume,
        "jobquest_prepare_assessment": jobquest_prepare_assessment,
        "jobquest_submit_assessment": jobquest_submit_assessment,
        "jobquest_submit_continuation_assessment": (
            jobquest_submit_continuation_assessment
        ),
        "jobquest_assessment_status": jobquest_assessment_status,
        "jobquest_database_health": jobquest_database_health,
        "jobquest_protect_historical_assessments": jobquest_protect_historical_assessments,
        "jobquest_finalize_assessment": jobquest_finalize_assessment,
    }
