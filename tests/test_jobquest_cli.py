import json

from pathlib import Path

from scripts.jobquest_cli import (
    EXIT_INVALID_REQUEST,
    EXIT_SUCCESS,
    EXIT_UNSUPPORTED_OPERATION,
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


def test_invalid_json_request_type():
    response, exit_code = handle_request([])

    assert exit_code == EXIT_INVALID_REQUEST
    assert response["error"]["code"] == "INVALID_REQUEST"
