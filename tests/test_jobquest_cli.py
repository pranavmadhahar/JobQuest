import json

from pathlib import Path

from scripts.jobquest_cli import (
    EXIT_INVALID_REQUEST,
    EXIT_SUCCESS,
    EXIT_UNSUPPORTED_OPERATION,
    SUPPORTED_OPERATIONS,
    handle_request,
)


CONFIG_PATH = (
    Path(__file__).resolve().parents[1]
    / "config"
    / "examples"
    / "search-planner.json"
)


def load_config():
    example = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )
    return example["config"]


def make_request(operation, payload):
    return {
        "version": 1,
        "request_id": "test-run-001",
        "operation": operation,
        "payload": payload,
    }


def test_supported_operations_include_continuation():
    assert "assessment.submit_continuation" in SUPPORTED_OPERATIONS


def test_reporting_sync_cli_dispatches_to_finalized_reporting_backend(monkeypatch):
    from scripts import jobquest_cli

    calls = []
    expected = {"ok": True, "run_id": "sync-run", "status": "SYNCED"}
    monkeypatch.setattr(
        jobquest_cli.jobquest_reporting,
        "sync_finalized_assessment",
        lambda payload: calls.append(payload) or expected,
    )
    response, exit_code = handle_request(
        make_request("assessment.reporting_sync", {"run_id": "sync-run"})
    )

    assert "assessment.reporting_sync" in SUPPORTED_OPERATIONS
    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"] == expected
    assert calls == [{"run_id": "sync-run"}]


def test_reporting_sync_cli_rejects_non_object_payload_before_backend(monkeypatch):
    from scripts import jobquest_cli

    monkeypatch.setattr(
        jobquest_cli.jobquest_reporting,
        "sync_finalized_assessment",
        lambda payload: (_ for _ in ()).throw(
            AssertionError("backend must not be called for invalid payload")
        ),
    )
    response, exit_code = handle_request(
        make_request("assessment.reporting_sync", ["sync-run"])
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_database_health_cli_operation_dispatches_read_only_helper(monkeypatch):
    from scripts import jobquest_cli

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

    def fake_database_health():
        calls.append("health")
        return expected

    monkeypatch.setattr(jobquest_cli.jobquest_db, "database_health", fake_database_health)
    response, exit_code = handle_request(make_request("database.health", {}))

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"] == expected
    assert calls == ["health"]


def test_database_health_cli_rejects_payload_before_database_check(monkeypatch):
    from scripts import jobquest_cli

    def unexpected_database_check():
        raise AssertionError("payload must be rejected before database access")

    monkeypatch.setattr(
        jobquest_cli.jobquest_db,
        "database_health",
        unexpected_database_check,
    )
    response, exit_code = handle_request(
        make_request("database.health", {"JOBQUEST_DATABASE_URL": "redirect"})
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_assessment_status_cli_operation_is_read_only(monkeypatch):
    from scripts import jobquest_cli

    calls = []

    def fake_status(payload):
        calls.append(payload)
        return {
            "ok": True,
            "run_id": payload["run_id"],
            "status": "Partial",
            "counts": {"remaining_work_items": 3},
        }

    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "assessment_status",
        fake_status,
    )
    response, exit_code = handle_request(
        make_request("assessment.status", {"run_id": "status-run"})
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"]["status"] == "Partial"
    assert response["result"]["counts"]["remaining_work_items"] == 3
    assert calls == [{"run_id": "status-run"}]


def test_assessment_finalize_and_protect_cli_operations_dispatch(monkeypatch):
    from scripts import jobquest_cli

    calls = []

    def fake_finalize(payload):
        calls.append(("finalize", payload))
        return {"ok": True, "status": "Completed"}

    def fake_protect(payload):
        calls.append(("protect", payload))
        return {"ok": True, "protected_assessments": 1}

    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "finalize_assessment",
        fake_finalize,
    )
    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "protect_historical_assessments",
        fake_protect,
    )
    finalize_response, finalize_code = handle_request(
        make_request("assessment.finalize", {"run_id": "run-4"})
    )
    protect_payload = {
        "run_id": "run-4",
        "assessments": [{"opportunity_id": "opp-1", "assessment_id": 1, "reason": "legacy"}],
    }
    protect_response, protect_code = handle_request(
        make_request("assessment.protect", protect_payload)
    )

    assert finalize_code == EXIT_SUCCESS
    assert finalize_response["result"]["status"] == "Completed"
    assert protect_code == EXIT_SUCCESS
    assert protect_response["result"]["protected_assessments"] == 1
    assert calls == [
        ("finalize", {"run_id": "run-4"}),
        ("protect", protect_payload),
    ]


def test_continuation_cli_operation_dispatches_to_backend(monkeypatch):
    from scripts import jobquest_cli

    calls = []

    def fake_continuation(payload):
        calls.append(payload)
        return {
            "ok": True,
            "status": "ReadyToFinalize",
            "counts": {"terminal_assessments": 1},
        }

    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "submit_continuation_assessment",
        fake_continuation,
    )
    payload = {"run_id": "continuation-cli-test", "submissions": []}
    response, exit_code = handle_request(
        make_request("assessment.submit_continuation", payload)
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"]["status"] == "ReadyToFinalize"
    assert response["result"]["counts"]["terminal_assessments"] == 1
    assert calls == [payload]


def test_initial_planning_request():
    response, exit_code = handle_request(
        make_request(
            "planner.initial",
            {"config": load_config()},
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["request_id"] == "test-run-001"
    assert response["result"]["plan_type"] == "initial"
    assert response["result"]["tasks"]


def test_expansion_planning_request():
    response, exit_code = handle_request(
        make_request(
            "planner.expand",
            {
                "config": load_config(),
                "observations": [],
            },
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"]["plan_type"] == "expansion"


def test_invalid_contract_version():
    request = make_request(
        "planner.initial",
        {"config": load_config()},
    )
    request["version"] = 2

    response, exit_code = handle_request(request)

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_invalid_payload():
    response, exit_code = handle_request(
        make_request(
            "planner.initial",
            {"config": []},
        )
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_unsupported_operation():
    response, exit_code = handle_request(
        make_request(
            "source.execute",
            {},
        )
    )

    assert exit_code == EXIT_UNSUPPORTED_OPERATION
    assert response["error"]["code"] == "UNSUPPORTED_OPERATION"


def test_continuation_cli_rejects_non_object_payload_before_backend(monkeypatch):
    from scripts import jobquest_cli

    def unexpected_backend(payload):
        raise AssertionError("backend must not be called for non-object payload")

    monkeypatch.setattr(
        jobquest_cli.assessment_workflow,
        "submit_continuation_assessment",
        unexpected_backend,
    )
    response, exit_code = handle_request(
        make_request("assessment.submit_continuation", [])
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"
    assert "payload must be a JSON object" in response["error"]["message"]


def test_invalid_json_request_type():
    response, exit_code = handle_request([])  # type: ignore[arg-type]

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_discovery_execution_request(monkeypatch):
    from scripts import jobquest_cli

    captured = {}

    def fake_execute_discovery(plan, **kwargs):
        captured["plan"] = plan
        captured["kwargs"] = kwargs

        return {
            "jobs": [{"title": "Python Developer"}],
            "job_count": 1,
            "execution_state": {"tasks": []},
        }

    monkeypatch.setattr(
        jobquest_cli.discovery,
        "execute_discovery",
        fake_execute_discovery,
    )

    monkeypatch.setenv("JOOBLE_API_KEY", "jooble-test-key")
    monkeypatch.setenv("APIFY_API_TOKEN", "apify-test-token")

    plan = {
        "tasks": [
            {
                "task_id": "jooble-1",
                "source_id": "jooble",
                "status": "planned",
            }
        ]
    }

    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {"plan": plan},
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"]["job_count"] == 1

    assert captured["plan"] == plan

    # Verify safe defaults.
    assert captured["kwargs"]["allow_apify_execution"] is False
    assert captured["kwargs"]["allow_apify_collection"] is True

    assert captured["kwargs"]["api_keys"] == {
        "jooble": "jooble-test-key",
        "apify": "apify-test-token",
    }


def test_discovery_execution_can_enable_apify(monkeypatch):
    from scripts import jobquest_cli

    captured = {}

    def fake_execute_discovery(plan, **kwargs):
        captured["kwargs"] = kwargs
        return {"jobs": [], "job_count": 0}

    monkeypatch.setattr(
        jobquest_cli.discovery,
        "execute_discovery",
        fake_execute_discovery,
    )

    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {
                "plan": {"tasks": []},
                "allow_apify_execution": True,
            },
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True

    assert captured["kwargs"]["allow_apify_execution"] is True
    assert captured["kwargs"]["allow_apify_collection"] is True


def test_discovery_execution_can_disable_apify_collection(monkeypatch):
    from scripts import jobquest_cli

    captured = {}

    def fake_execute_discovery(plan, **kwargs):
        captured["kwargs"] = kwargs
        return {"jobs": [], "job_count": 0}

    monkeypatch.setattr(
        jobquest_cli.discovery,
        "execute_discovery",
        fake_execute_discovery,
    )

    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {
                "plan": {"tasks": []},
                "allow_apify_collection": False,
            },
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True

    assert captured["kwargs"]["allow_apify_execution"] is False
    assert captured["kwargs"]["allow_apify_collection"] is False


def test_discovery_execution_accepts_saved_execution_state(monkeypatch):
    from scripts import jobquest_cli

    captured = {}

    def fake_execute_discovery(plan, **kwargs):
        captured["plan"] = plan
        captured["kwargs"] = kwargs
        return {"jobs": [], "job_count": 0}

    monkeypatch.setattr(
        jobquest_cli.discovery,
        "execute_discovery",
        fake_execute_discovery,
    )

    execution_state = {
        "tasks": [
            {
                "task_id": "naukri-1",
                "source_id": "naukri",
                "status": "running",
                "metadata": {
                    "run_id": "run-123",
                    "dataset_id": "dataset-123",
                },
            }
        ]
    }

    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {"execution_state": execution_state},
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True

    assert captured["plan"] == {
        "tasks": execution_state["tasks"]
    }

    assert captured["kwargs"]["allow_apify_execution"] is False
    assert captured["kwargs"]["allow_apify_collection"] is True


def test_discovery_execution_rejects_invalid_execution_flag():
    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {
                "plan": {"tasks": []},
                "allow_apify_execution": "true",
            },
        )
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_discovery_execution_rejects_invalid_collection_flag():
    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {
                "plan": {"tasks": []},
                "allow_apify_collection": "false",
            },
        )
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"


def test_discovery_execution_requires_plan_or_execution_state():
    response, exit_code = handle_request(
        make_request(
            "discovery.execute",
            {},
        )
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"



def test_initial_planning_loads_local_preferences_when_config_missing(
    monkeypatch,
):
    from scripts import jobquest_cli

    expected_config = load_config()
    captured = {}

    def fake_load_planner_config():
        return expected_config

    def fake_build_initial_plan(config, *, known_tasks=None):
        captured["config"] = config
        captured["known_tasks"] = known_tasks

        return {
            "plan_type": "initial",
            "tasks": [],
        }

    monkeypatch.setattr(
        jobquest_cli.planner_config_adapter,
        "load_planner_config",
        fake_load_planner_config,
    )

    monkeypatch.setattr(
        jobquest_cli.planner,
        "build_initial_plan",
        fake_build_initial_plan,
    )

    response, exit_code = handle_request(
        make_request("planner.initial", {})
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert response["result"]["plan_type"] == "initial"

    assert captured["config"] == expected_config
    assert captured["known_tasks"] == {}


def test_initial_planning_loads_local_preferences_when_config_is_null(
    monkeypatch,
):
    from scripts import jobquest_cli

    expected_config = load_config()
    captured = {}

    monkeypatch.setattr(
        jobquest_cli.planner_config_adapter,
        "load_planner_config",
        lambda: expected_config,
    )

    def fake_build_initial_plan(config, *, known_tasks=None):
        captured["config"] = config

        return {
            "plan_type": "initial",
            "tasks": [],
        }

    monkeypatch.setattr(
        jobquest_cli.planner,
        "build_initial_plan",
        fake_build_initial_plan,
    )

    response, exit_code = handle_request(
        make_request(
            "planner.initial",
            {"config": None},
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert captured["config"] == expected_config


def test_expansion_planning_loads_local_preferences_when_config_missing(
    monkeypatch,
):
    from scripts import jobquest_cli

    expected_config = load_config()
    captured = {}

    monkeypatch.setattr(
        jobquest_cli.planner_config_adapter,
        "load_planner_config",
        lambda: expected_config,
    )

    def fake_build_expansion_plan(
        config,
        observations,
        *,
        known_tasks=None,
    ):
        captured["config"] = config
        captured["observations"] = observations

        return {
            "plan_type": "expansion",
            "tasks": [],
        }

    monkeypatch.setattr(
        jobquest_cli.planner,
        "build_expansion_plan",
        fake_build_expansion_plan,
    )

    response, exit_code = handle_request(
        make_request(
            "planner.expand",
            {"observations": []},
        )
    )

    assert exit_code == EXIT_SUCCESS
    assert response["ok"] is True
    assert captured["config"] == expected_config
    assert captured["observations"] == []


def test_planner_config_loading_errors_are_returned_cleanly(
    monkeypatch,
):
    from scripts import jobquest_cli

    def fail_loading():
        raise ValueError(
            "Configure at least one role in "
            "'job_search.target_roles'"
        )

    monkeypatch.setattr(
        jobquest_cli.planner_config_adapter,
        "load_planner_config",
        fail_loading,
    )

    response, exit_code = handle_request(
        make_request("planner.initial", {})
    )

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_REQUEST"
    assert "target_roles" in response["error"]["message"]
