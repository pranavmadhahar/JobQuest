"""Tests for the JobQuest Hermes plugin CLI bridge."""

import json
from pathlib import Path

import pytest

from plugins.hermes import schemas, tools

ROOT = Path(__file__).resolve().parents[1]


class FakeState:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


def cli_success(result):
    return {
        "ok": True,
        "result": result,
    }


def test_search_creates_plan_executes_and_saves_state(monkeypatch):
    state = FakeState()
    calls = []

    plan = {
        "plan_type": "initial",
        "tasks": [{"task_id": "task-1"}],
    }

    discovery_result = {
        "jobs": [{"title": "Operations Manager"}],
        "job_count": 1,
        "execution_state": {
            "tasks": [{"task_id": "task-1", "status": "completed"}],
        },
        "observations": [{"source_id": "jooble"}],
        "pending_tasks": [],
        "failed_tasks": [],
        "summary": {"total_tasks": 1, "job_count": 1},
    }

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))

        if operation == "planner.initial":
            return cli_success(plan)

        if operation == "discovery.execute":
            return cli_success(discovery_result)

        raise AssertionError(operation)

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)

    handlers = tools.build_handlers(state)
    response = json.loads(handlers["jobquest_search"]({}))

    assert response["ok"] is True
    assert response["job_count"] == 1

    assert [call[0] for call in calls] == [
        "planner.initial",
        "discovery.execute",
    ]

    assert calls[1][1]["allow_apify_execution"] is False
    assert calls[1][1]["allow_apify_collection"] is True

    assert state.get("execution_state") == (
        discovery_result["execution_state"]
    )
    assert state.get("observations") == (
        discovery_result["observations"]
    )


def test_search_can_explicitly_allow_apify_execution(monkeypatch):
    state = FakeState()
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))

        if operation == "planner.initial":
            return cli_success({"tasks": []})

        return cli_success({
            "jobs": [],
            "execution_state": {"tasks": []},
            "observations": [],
        })

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)

    handlers = tools.build_handlers(state)
    response = json.loads(
        handlers["jobquest_search"]({
            "allow_apify_execution": True,
        })
    )

    assert response["ok"] is True
    assert calls[1][1]["allow_apify_execution"] is True


def test_search_rejects_non_boolean_apify_permission():
    handlers = tools.build_handlers(FakeState())

    response = json.loads(
        handlers["jobquest_search"]({
            "allow_apify_execution": "yes",
        })
    )

    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_ARGUMENT"


def test_resume_uses_saved_state_without_new_actor_execution(monkeypatch):
    state = FakeState()
    saved_state = {
        "tasks": [{"task_id": "task-1", "status": "running"}],
    }
    state.set("execution_state", saved_state)

    calls = []

    result = {
        "jobs": [{"title": "Business Development Manager"}],
        "job_count": 1,
        "execution_state": {
            "tasks": [{"task_id": "task-1", "status": "completed"}],
        },
        "observations": [],
        "pending_tasks": [],
        "failed_tasks": [],
        "summary": {"total_tasks": 1, "job_count": 1},
    }

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        return cli_success(result)

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)

    handlers = tools.build_handlers(state)
    response = json.loads(handlers["jobquest_resume"]({}))

    assert response["ok"] is True
    assert response["job_count"] == 1

    operation, payload = calls[0]

    assert operation == "discovery.execute"
    assert payload["execution_state"] == saved_state
    assert payload["allow_apify_execution"] is False
    assert payload["allow_apify_collection"] is True

    assert state.get("execution_state") == result["execution_state"]


def test_resume_can_disable_apify_collection(monkeypatch):
    state = FakeState()
    state.set("execution_state", {"tasks": []})

    captured = {}

    def fake_run_cli(operation, payload):
        captured.update(payload)
        return cli_success({
            "execution_state": {"tasks": []},
            "observations": [],
        })

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)

    handlers = tools.build_handlers(state)
    response = json.loads(
        handlers["jobquest_resume"]({
            "allow_apify_collection": False,
        })
    )

    assert response["ok"] is True
    assert captured["allow_apify_collection"] is False
    assert captured["allow_apify_execution"] is False


def test_resume_requires_saved_execution_state():
    handlers = tools.build_handlers(FakeState())

    response = json.loads(handlers["jobquest_resume"]({}))

    assert response["ok"] is False
    assert response["error"]["code"] == "NO_EXECUTION_STATE"


def test_expand_uses_saved_state_and_observations(monkeypatch):
    state = FakeState()

    saved_state = {
        "tasks": [{"task_id": "task-1", "status": "completed"}],
    }
    observations = [{"source_id": "jooble", "has_more": True}]

    state.set("execution_state", saved_state)
    state.set("observations", observations)

    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))

        if operation == "planner.expand":
            return cli_success({
                "plan_type": "expansion",
                "tasks": [{"task_id": "task-2"}],
            })

        return cli_success({
            "jobs": [],
            "job_count": 0,
            "execution_state": {"tasks": []},
            "observations": [],
            "pending_tasks": [],
            "failed_tasks": [],
            "summary": {"total_tasks": 0, "job_count": 0},
        })

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)

    handlers = tools.build_handlers(state)
    response = json.loads(handlers["jobquest_expand"]({}))

    assert response["ok"] is True

    assert calls[0][0] == "planner.expand"
    assert calls[0][1]["execution_state"] == saved_state
    assert calls[0][1]["observations"] == observations

    assert calls[1][0] == "discovery.execute"
    assert calls[1][1]["allow_apify_execution"] is False


def test_expand_requires_saved_execution_state():
    handlers = tools.build_handlers(FakeState())

    response = json.loads(handlers["jobquest_expand"]({}))

    assert response["ok"] is False
    assert response["error"]["code"] == "NO_EXECUTION_STATE"


def test_project_root_env_override(monkeypatch):
    monkeypatch.setenv("JOBQUEST_PLUGIN_ROOT", str(ROOT))
    assert tools._resolve_project_root() == ROOT


def test_project_root_missing_fails_closed(monkeypatch, tmp_path):
    installed_plugin = tmp_path / "plugins" / "hermes"
    installed_plugin.mkdir(parents=True)
    monkeypatch.delenv("JOBQUEST_PLUGIN_ROOT", raising=False)
    monkeypatch.setattr(tools, "__file__", str(installed_plugin / "tools.py"), raising=False)
    with pytest.raises(RuntimeError, match="JOBQUEST_PLUGIN_ROOT"):
        tools._resolve_project_root()


def test_installed_copy_can_use_configured_root(monkeypatch):
    monkeypatch.delenv("JOBQUEST_PLUGIN_ROOT", raising=False)
    monkeypatch.setattr(tools, "PROJECT_ROOT", ROOT, raising=False)
    handlers = tools.build_handlers(FakeState())
    assert callable(handlers["jobquest_search"])


def test_installed_copy_without_root_fails_closed(monkeypatch, tmp_path):
    installed_plugin = tmp_path / "plugins" / "hermes"
    installed_plugin.mkdir(parents=True)
    monkeypatch.delenv("JOBQUEST_PLUGIN_ROOT", raising=False)
    monkeypatch.setattr(tools, "__file__", str(installed_plugin / "tools.py"), raising=False)
    with pytest.raises(RuntimeError, match="JOBQUEST_PLUGIN_ROOT"):
        tools._resolve_project_root()


def test_installed_copy_uses_configured_root(monkeypatch, tmp_path):
    installed_plugin = tmp_path / "plugins" / "hermes"
    installed_plugin.mkdir(parents=True)
    monkeypatch.setenv("JOBQUEST_PLUGIN_ROOT", str(ROOT))
    monkeypatch.setattr(tools, "__file__", str(installed_plugin / "tools.py"), raising=False)
    assert tools._resolve_project_root() == ROOT


def test_submit_assessment_schema_requires_context_used_by_workflow():
    assert set(schemas.JOBQUEST_SUBMIT_ASSESSMENT["parameters"]["required"]) == {
        "run_id",
        "raw_listings",
        "submissions",
        "candidate",
        "preferences",
        "manifest",
    }


def test_database_health_tool_is_empty_input_read_only_bridge(monkeypatch):
    calls = []
    expected = {
        "ok": True,
        "database": "jobquest_it_disposable",
        "user": "jobquest",
        "server_version": "PostgreSQL 17.12",
        "schema_migrations": True,
        "schema_version": "0010",
        "persistence_mode": "postgres",
    }

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        return cli_success(
            {
                **expected,
                "dsn": "postgresql://user:password@production/db",
                "PGPASSFILE": "/secret/path",
                "password": "secret",
            }
        )

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    response = json.loads(handlers["jobquest_database_health"]({}))

    assert response == expected
    assert calls == [("database.health", {})]
    assert schemas.JOBQUEST_DATABASE_HEALTH["parameters"]["properties"] == {}
    assert schemas.JOBQUEST_DATABASE_HEALTH["parameters"]["additionalProperties"] is False
    assert "password" not in str(response)
    assert "PGPASSFILE" not in str(response)
    assert "dsn" not in str(response)


@pytest.mark.parametrize(
    ("cli_response", "expected_code"),
    [
        (
            {
                "ok": False,
                "error": {
                    "code": "SESSION_ENVIRONMENT_INVALID",
                    "message": "private session detail",
                },
            },
            "SESSION_ENVIRONMENT_INVALID",
        ),
        (
            {
                "ok": False,
                "error": {
                    "code": "CLI_LAUNCH_ERROR",
                    "message": "raw exception: postgresql://user:secret@host/db",
                },
            },
            "CLI_LAUNCH_ERROR",
        ),
    ],
)
def test_database_health_tool_preserves_safe_cli_error_code_only(
    monkeypatch,
    cli_response,
    expected_code,
):
    monkeypatch.setattr(tools, "_run_cli", lambda *_args: cli_response)
    handlers = tools.build_handlers(FakeState())

    response = json.loads(handlers["jobquest_database_health"]({}))

    assert response == {"ok": False, "error": {"code": expected_code}}
    assert "private session detail" not in str(response)
    assert "raw exception" not in str(response)
    assert "secret" not in str(response)
    assert "user" not in str(response)


def test_database_health_tool_preserves_nested_health_failure_code(monkeypatch):
    monkeypatch.setattr(
        tools,
        "_run_cli",
        lambda *_args: {
            "ok": False,
            "result": {
                "ok": False,
                "persistence_mode": "postgres",
                "error": {"code": "DATABASE_HEALTH_FAILED"},
            },
        },
    )
    handlers = tools.build_handlers(FakeState())

    response = json.loads(handlers["jobquest_database_health"]({}))

    assert response == {
        "ok": False,
        "error": {"code": "DATABASE_HEALTH_FAILED"},
        "persistence_mode": "postgres",
    }


def test_database_health_tool_rejects_database_overrides_without_cli(monkeypatch):
    calls = []
    monkeypatch.setattr(
        tools,
        "_run_cli",
        lambda operation, payload: calls.append((operation, payload)),
    )
    handlers = tools.build_handlers(FakeState())

    response = json.loads(
        handlers["jobquest_database_health"](
            {"JOBQUEST_DATABASE_URL": "postgresql://production/db"}
        )
    )

    assert response == {"ok": False}
    assert calls == []


def test_assessment_status_tool_is_read_only_cli_bridge(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        return cli_success(
            {
                "status": "Partial",
                "counts": {
                    "remaining_work_items": 4,
                    "remaining_assessments": 4,
                },
                "next_action": "submit",
            }
        )

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    response = json.loads(
        handlers["jobquest_assessment_status"]({"run_id": "status-run"})
    )

    assert response["operation"] == "jobquest_assessment_status"
    assert response["status"] == "Partial"
    assert response["counts"]["remaining_work_items"] == 4
    assert calls == [("assessment.status", {"run_id": "status-run"})]
    assert schemas.JOBQUEST_ASSESSMENT_STATUS["parameters"]["required"] == ["run_id"]


def test_finalize_reports_sheets_failure_without_relabeling_assessment(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        if operation == "assessment.finalize":
            return cli_success({"status": "Completed", "counts": {}})
        return {
            "ok": False,
            "result": {
                "ok": False,
                "run_id": "scope-run",
                "status": "FAILED",
                "error": {"code": "TRACKER_UPSERT_FAILED", "message": "upsert failed"},
            },
        }

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    finalized = json.loads(
        handlers["jobquest_finalize_assessment"]({"run_id": "scope-run"})
    )

    assert finalized["status"] == "Completed"
    assert finalized["reporting"]["status"] == "FAILED"
    assert finalized["reporting"]["error"]["code"] == "TRACKER_UPSERT_FAILED"
    assert calls == [
        ("assessment.finalize", {"run_id": "scope-run"}),
        ("assessment.reporting_sync", {"run_id": "scope-run"}),
    ]


def test_incomplete_finalize_does_not_start_sheets_sync(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        return cli_success({"ok": False, "status": "Partial"})

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    finalized = json.loads(
        handlers["jobquest_finalize_assessment"]({"run_id": "scope-run"})
    )

    assert finalized["status"] == "Partial"
    assert "reporting" not in finalized
    assert calls == [("assessment.finalize", {"run_id": "scope-run"})]


def test_finalize_and_historical_protection_tools_are_cli_bridges(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        if operation == "assessment.reporting_sync":
            return cli_success({"status": "SYNCED", "run_id": "scope-run"})
        return cli_success({"status": "Completed", "counts": {}})

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    protected_payload = {
        "run_id": "scope-run",
        "assessments": [
            {"opportunity_id": "opp-1", "assessment_id": 7, "reason": "legacy"}
        ],
    }
    finalized_payload = {"run_id": "scope-run"}
    protected = json.loads(
        handlers["jobquest_protect_historical_assessments"](protected_payload)
    )
    finalized = json.loads(
        handlers["jobquest_finalize_assessment"](finalized_payload)
    )

    assert protected["operation"] == "jobquest_protect_historical_assessments"
    assert finalized["operation"] == "jobquest_finalize_assessment"
    assert finalized["reporting"]["status"] == "SYNCED"
    assert calls == [
        ("assessment.protect", protected_payload),
        ("assessment.finalize", finalized_payload),
        ("assessment.reporting_sync", {"run_id": "scope-run"}),
    ]
    assert schemas.JOBQUEST_PROTECT_HISTORICAL_ASSESSMENTS["parameters"]["required"] == [
        "run_id",
        "assessments",
    ]
    assert schemas.JOBQUEST_FINALIZE_ASSESSMENT["parameters"]["required"] == ["run_id"]


def _bridge_failure_case(monkeypatch, session_env, *, helper_present=True):
    import sys
    from types import ModuleType, SimpleNamespace

    agent_module = ModuleType("agent")
    agent_module.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_module)
    if helper_present:
        session_env_module = ModuleType("agent.session_client_env")
        setattr(session_env_module, "bound_client_env", lambda: session_env)
        monkeypatch.setitem(sys.modules, "agent.session_client_env", session_env_module)
    else:
        monkeypatch.delitem(sys.modules, "agent.session_client_env", raising=False)

    monkeypatch.setenv(
        "JOBQUEST_DATABASE_URL",
        "postgresql://production-user:production-password@db.example/production",
    )
    monkeypatch.setenv("PGPASSFILE", "/production/credentials/pgpass")
    monkeypatch.setenv("JOBQUEST_PG_FILE", "/production/credentials/pgpass-alias")
    monkeypatch.setenv("HQ_AMBIENT_KEEP", "preserved")

    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return SimpleNamespace(
            stdout='{"ok": true}',
            stderr="",
            returncode=0,
        )

    monkeypatch.setattr(tools.subprocess, "run", fake_run)
    return captured


def _assert_bridge_rejected(result, captured, fragment):
    assert result["ok"] is False
    assert result["error"]["code"] == "SESSION_ENVIRONMENT_INVALID"
    assert fragment in result["error"]["message"]
    assert captured == {}
    message = result["error"]["message"]
    assert "production-password" not in message
    assert "production-user" not in message
    assert "/production/credentials" not in message


def _valid_session_env(pgpassfile):
    return {
        "JOBQUEST_DATABASE_URL": (
            "postgresql://jobquest@127.0.0.1:5432/"
            "jobquest_it_disposable_20261221t162000z"
        ),
        "JOBQUEST_PG_FILE": str(pgpassfile),
    }


def test_database_health_cli_bridge_maps_disposable_session_values(monkeypatch, tmp_path):
    import sys
    from types import ModuleType, SimpleNamespace

    pgpassfile = tmp_path / "disposable.pgpass"
    pgpassfile.write_text("localhost:5432:db:jobquest:do-not-leak-this-content\n")
    session_env = _valid_session_env(pgpassfile)
    agent_module = ModuleType("agent")
    agent_module.__path__ = []
    session_env_module = ModuleType("agent.session_client_env")
    setattr(session_env_module, "bound_client_env", lambda: session_env)
    monkeypatch.setitem(sys.modules, "agent", agent_module)
    monkeypatch.setitem(sys.modules, "agent.session_client_env", session_env_module)
    monkeypatch.setenv(
        "JOBQUEST_DATABASE_URL",
        "postgresql://production-user:production-password@db.example/production",
    )
    monkeypatch.setenv("PGPASSFILE", "/production/credentials/pgpass")
    monkeypatch.setenv("JOBQUEST_PG_FILE", "/production/credentials/pgpass-alias")
    monkeypatch.setenv("HQ_AMBIENT_KEEP", "preserved")

    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return SimpleNamespace(stdout='{"ok": true}', stderr="", returncode=0)

    monkeypatch.setattr(tools.subprocess, "run", fake_run)
    result = tools._run_cli("database.health", {})

    assert result == {"ok": True}
    assert captured["env"]["JOBQUEST_DATABASE_URL"] == session_env["JOBQUEST_DATABASE_URL"]
    assert captured["env"]["PGPASSFILE"] == str(pgpassfile)
    assert "JOBQUEST_PG_FILE" not in captured["env"]
    assert captured["env"]["HQ_AMBIENT_KEEP"] == "preserved"
    assert "production-password" not in str(result)
    assert "do-not-leak-this-content" not in str(result)
    assert captured["input"] == (
        '{"version": 1, "operation": "database.health", "payload": {}}'
    )


def test_cli_bridge_stops_when_session_helper_import_fails(monkeypatch):
    captured = _bridge_failure_case(monkeypatch, {}, helper_present=False)

    result = tools._run_cli("assessment.status", {"run_id": "env-probe"})

    _assert_bridge_rejected(
        result,
        captured,
        "cannot import the Hermes session client environment",
    )


@pytest.mark.parametrize(
    ("name", "value", "message_fragment"),
    [
        ("JOBQUEST_DATABASE_URL", None, "JOBQUEST_DATABASE_URL"),
        ("JOBQUEST_DATABASE_URL", "", "JOBQUEST_DATABASE_URL"),
        ("JOBQUEST_DATABASE_URL", "   ", "JOBQUEST_DATABASE_URL"),
        ("JOBQUEST_DATABASE_URL", 123, "JOBQUEST_DATABASE_URL"),
        ("JOBQUEST_PG_FILE", None, "JOBQUEST_PG_FILE"),
        ("JOBQUEST_PG_FILE", "", "JOBQUEST_PG_FILE"),
        ("JOBQUEST_PG_FILE", "   ", "JOBQUEST_PG_FILE"),
        ("JOBQUEST_PG_FILE", 123, "JOBQUEST_PG_FILE"),
    ],
)
def test_cli_bridge_rejects_missing_or_invalid_session_values(
    monkeypatch, tmp_path, name, value, message_fragment
):
    pgpassfile = tmp_path / "disposable.pgpass"
    pgpassfile.write_text("do-not-leak-this-content\n")
    session_env = _valid_session_env(pgpassfile)
    if value is None:
        session_env.pop(name)
    else:
        session_env[name] = value
    captured = _bridge_failure_case(monkeypatch, session_env)

    result = tools._run_cli("assessment.status", {"run_id": "env-probe"})

    _assert_bridge_rejected(result, captured, message_fragment)
    assert "do-not-leak-this-content" not in result["error"]["message"]


def test_cli_bridge_rejects_non_dict_session_environment(monkeypatch):
    captured = _bridge_failure_case(monkeypatch, ["not-a-dict"])

    result = tools._run_cli("assessment.status", {"run_id": "env-probe"})

    _assert_bridge_rejected(
        result,
        captured,
        "invalid Hermes session environment",
    )


@pytest.mark.parametrize("path_kind", ["relative", "nonexistent", "directory", "unreadable"])
def test_cli_bridge_rejects_invalid_pgpass_path(monkeypatch, tmp_path, path_kind):
    regular_file = tmp_path / "disposable.pgpass"
    regular_file.write_text("do-not-leak-this-content\n")
    if path_kind == "relative":
        pgpassfile = "relative.pgpass"
    elif path_kind == "nonexistent":
        pgpassfile = str(tmp_path / "missing.pgpass")
    elif path_kind == "directory":
        pgpassfile = str(tmp_path)
    else:
        pgpassfile = str(regular_file)
        monkeypatch.setattr(tools.os, "access", lambda path, mode: False)
    session_env = _valid_session_env(pgpassfile)
    session_env["JOBQUEST_DATABASE_URL"] = (
        "postgresql://session-user:session-password@db.example/disposable"
    )
    captured = _bridge_failure_case(monkeypatch, session_env)

    result = tools._run_cli("assessment.status", {"run_id": "env-probe"})

    _assert_bridge_rejected(result, captured, "absolute, readable regular file")
    assert "do-not-leak-this-content" not in result["error"]["message"]
    assert "session-password" not in result["error"]["message"]
    assert pgpassfile not in result["error"]["message"]


def test_submit_assessment_rejects_missing_context_before_cli(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        return cli_success({"status": "unexpected"})

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    response = json.loads(
        handlers["jobquest_submit_assessment"]({
            "run_id": "test-run",
            "raw_listings": [],
            "submissions": [{}],
        })
    )

    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_ARGUMENT"
    assert "candidate" in response["error"]["message"]
    assert "preferences" in response["error"]["message"]
    assert "manifest" in response["error"]["message"]
    assert calls == []


def test_submit_continuation_assessment_delegates_to_cli(monkeypatch):
    calls = []
    payload = {
        "run_id": "continuation-plugin-test",
        "expected_scope_id": "scope-1",
        "expected_context_fingerprint": "fingerprint-1",
        "expected_raw_listing_ids": ["raw-1"],
        "expected_opportunity_ids": ["opp-1"],
        "expected_l1_ids": {"opp-1": 1},
        "candidate": {"schema_version": 1},
        "preferences": {},
        "manifest": "references/manifest.yaml",
        "submissions": [{"opportunity_id": "opp-1", "l2": {"outcome": "DEFER"}}],
    }

    def fake_run_cli(operation, payload_arg):
        calls.append((operation, payload_arg))
        return cli_success(
            {
                "ok": True,
                "status": "ReadyToFinalize",
                "counts": {"terminal_assessments": 1},
            }
        )

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    response = json.loads(
        handlers["jobquest_submit_continuation_assessment"](payload)
    )

    assert response["ok"] is True
    assert response["operation"] == "jobquest_submit_continuation_assessment"
    assert response["status"] == "ReadyToFinalize"
    assert response["counts"]["terminal_assessments"] == 1
    assert calls == [("assessment.submit_continuation", payload)]


def test_submit_continuation_assessment_requires_full_context_before_cli(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        return cli_success({})

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    handlers = tools.build_handlers(FakeState())
    response = json.loads(
        handlers["jobquest_submit_continuation_assessment"]({
            "run_id": "test-run",
            "expected_scope_id": "scope-1",
            "expected_context_fingerprint": "fingerprint-1",
            "expected_raw_listing_ids": ["raw-1"],
            "expected_opportunity_ids": ["opp-1"],
            "expected_l1_ids": {"opp-1": 1},
            "candidate": {"schema_version": 1},
            "preferences": {},
            "submissions": [{}],
        })
    )

    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_ARGUMENT"
    assert "manifest" in response["error"]["message"]
    assert calls == []


def test_resume_submit_adapter_forwards_exact_completion_and_manifest(tmp_path, monkeypatch) -> None:
    from scripts import resume_intelligence_workflow as workflow
    from tests.test_resume_intelligence_core_offline import (
        CANDIDATE,
        FOUR_JOBS,
        RESUME,
        _payload,
    )

    handlers = tools.build_handlers(FakeState())
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
        if operation == "resume.prepare":
            result = workflow.prepare_resume_intelligence(payload)
            return {"ok": result.get("ok"), "result": result}
        if operation == "resume.submit":
            result = workflow.submit_resume_intelligence(payload)
            return {"ok": result.get("ok"), "result": result}
        raise AssertionError(f"unexpected operation: {operation}")

    monkeypatch.setattr(tools, "_run_cli", fake_run_cli)
    run_id = "plugin-resume-boundary"
    args = {
        "run_id": run_id,
        "candidate": CANDIDATE,
        "preferences": {},
        "resume_text": RESUME,
        "opportunities": FOUR_JOBS,
        "level": 1,
        "data_dir": str(tmp_path),
    }
    prepared_text = handlers["jobquest_prepare_resume"](args)
    prepared = json.loads(prepared_text)
    assert prepared["ok"], prepared.get("error")
    request = prepared["request"]
    assert request["opportunity_ids"] == [job["opportunity_id"] for job in FOUR_JOBS]
    assert len(request["opportunities"]) == 4
    assert request["request_manifest_sha256"]
    assert all(
        entry["employer_intelligence"]["source_urls"]
        for entry in request["opportunities"]
    )
    assert all(entry["job_evidence_ids"] for entry in request["opportunities"])

    # This fake Hermes completion boundary captures the exact model prompt and
    # evidence returned by the plugin; it does not reconstruct either value.
    request_path = tmp_path / "resume_intelligence" / run_id / "request.json"
    persisted_request = json.loads(request_path.read_text(encoding="utf-8"))
    manifest_path = tmp_path / "resume_intelligence" / run_id / "request_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    workflow._validate_request_manifest(manifest, persisted_request)
    accepted_prompt = request["prompt"]
    assert accepted_prompt == persisted_request["prompt"]
    captured_model_requests = []

    def capture_hermes_model_request(prompt, evidence):
        captured_model_requests.append((prompt, evidence))
        return prompt

    captured_prompt = capture_hermes_model_request(
        accepted_prompt, request["evidence"]
    )
    assert len(captured_model_requests) == 1
    assert captured_prompt is accepted_prompt
    assert captured_model_requests[0][0] == persisted_request["prompt"]
    assert captured_model_requests[0][1] == persisted_request["evidence"]
    assert request["prompt_sha256"] == manifest["prompt_sha256"]
    model_context = manifest["model_context"]
    model_entries = model_context["opportunities"]
    assert [entry["opportunity_id"] for entry in model_entries] == request[
        "opportunity_ids"
    ]
    assert "Employer Intelligence is external employer research" in model_context[
        "notice"
    ]
    for opportunity, model_entry in zip(FOUR_JOBS, model_entries, strict=True):
        assert opportunity["opportunity_id"] == model_entry["opportunity_id"]
        assert model_entry["job_evidence_ids"]
        assert model_entry["job_context"]["job_title"] == opportunity["job_title"]
        assert model_entry["job_context"]["company"] == opportunity["company"]
        for link in opportunity["employer_intelligence"]["links"]:
            raw_evidence = link["employer_evidence"]
            for source_url in raw_evidence["source_urls"]:
                assert source_url in captured_prompt
            for provenance_value in (
                raw_evidence.get("attribution"),
                raw_evidence.get("uncertainty"),
                *(raw_evidence.get("limitations") or []),
            ):
                if provenance_value:
                    assert provenance_value in captured_prompt
    for record in request["evidence"]:
        for field in (
            "evidence_id",
            "classification",
            "experience_context",
            "source_reference",
            "source_location",
            "source_type",
        ):
            value = record.get(field)
            if value:
                assert str(value) in captured_prompt

    completion = {"content": json.dumps(_payload())}
    submit_args = {
        "run_id": run_id,
        "completion": completion,
        "data_dir": str(tmp_path),
    }
    submit_text = handlers["jobquest_submit_resume"](submit_args)
    submitted = json.loads(submit_text)
    assert submitted["ok"], submitted.get("error")
    submit_payload = calls[-1][1]
    assert submit_payload["completion"] == completion
    assert submit_payload["run_id"] == run_id
    assert submit_payload["data_dir"] == str(tmp_path)
    ledger = json.loads(
        (tmp_path / "resume_intelligence" / run_id / "ledger.json").read_text(
            encoding="utf-8"
        )
    )
    assert ledger["attempts"][0]["request_binding"][
        "request_manifest_sha256"
    ] == request["request_manifest_sha256"]
    persisted = json.loads(
        (tmp_path / "resume_intelligence" / run_id / "result.json").read_text(
            encoding="utf-8"
        )
    )
    assert persisted == submitted["result"]
