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


def test_finalize_and_historical_protection_tools_are_cli_bridges(monkeypatch):
    calls = []

    def fake_run_cli(operation, payload):
        calls.append((operation, payload))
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
    assert calls == [
        ("assessment.protect", protected_payload),
        ("assessment.finalize", finalized_payload),
    ]
    assert schemas.JOBQUEST_PROTECT_HISTORICAL_ASSESSMENTS["parameters"]["required"] == [
        "run_id",
        "assessments",
    ]
    assert schemas.JOBQUEST_FINALIZE_ASSESSMENT["parameters"]["required"] == ["run_id"]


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
