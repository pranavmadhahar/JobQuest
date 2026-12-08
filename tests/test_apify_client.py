import json

import pytest

from scripts.apify_client import (
    DEFAULT_BASE_URL,
    execute_api_request,
    get_actor_run,
    get_capabilities,
    get_dataset_items,
    start_actor_run,
    validate_identifier,
)


API_TOKEN = "test-apify-secret-token"
ACTOR_ID = "publisher~test-actor"
RUN_ID = "test-run-123"
DATASET_ID = "test-dataset-123"


def make_transport(response_data, status=200, headers=None):
    calls = []

    def transport(
        url,
        payload,
        timeout,
        **kwargs,
    ):
        calls.append({
            "url": url,
            "payload": payload,
            "timeout": timeout,
            **kwargs,
        })

        return (
            status,
            headers or {"Content-Type": "application/json"},
            json.dumps(response_data).encode("utf-8"),
        )

    return transport, calls


def make_quota_path(tmp_path):
    return tmp_path / "apify-quota.json"


def start_actor(
    transport,
    tmp_path,
    **overrides,
):
    arguments = {
        "actor_id": ACTOR_ID,
        "actor_input": {
            "search": "Python Developer",
            "location": "Delhi",
        },
        "token": API_TOKEN,
        "transport": transport,
        "quota_state_path": make_quota_path(tmp_path),
    }
    arguments.update(overrides)

    return start_actor_run(**arguments)


def test_get_capabilities():
    capabilities = get_capabilities()

    assert capabilities["operations"] == [
        "start_actor_run",
        "get_actor_run",
        "get_dataset_items",
    ]
    assert capabilities["transport_injection_required"] is True
    assert capabilities["automatic_retries"] is False
    assert capabilities["automatic_polling"] is False
    assert capabilities["quota_tracking"] is True


@pytest.mark.parametrize(
    "identifier",
    [
        "",
        " ",
        ".",
        "..",
        "/actor",
        "actor/run",
        "actor?token=secret",
        "actor#fragment",
        "actor\\run",
        " actor",
        "actor ",
        None,
        123,
        True,
    ],
)
def test_validate_identifier_rejects_invalid_values(identifier):
    with pytest.raises(ValueError):
        validate_identifier(identifier, "actor_id")


@pytest.mark.parametrize(
    "identifier",
    [
        "publisher~actor",
        "actor-123",
        "run_123",
        "dataset.123",
    ],
)
def test_validate_identifier_accepts_valid_values(identifier):
    assert validate_identifier(identifier, "actor_id") is None


def test_execute_api_request_uses_bearer_authentication():
    transport, calls = make_transport({
        "data": {"id": RUN_ID},
    })

    result = execute_api_request(
        url=f"{DEFAULT_BASE_URL}/actor-runs/{RUN_ID}",
        payload={},
        token=API_TOKEN,
        transport=transport,
    )

    assert result["ok"] is True
    assert len(calls) == 1
    assert calls[0]["headers"]["Authorization"] == (
        f"Bearer {API_TOKEN}"
    )


def test_execute_api_request_rejects_unsupported_method():
    transport, calls = make_transport({})

    with pytest.raises(ValueError):
        execute_api_request(
            url=f"{DEFAULT_BASE_URL}/test",
            payload={},
            token=API_TOKEN,
            transport=transport,
            method="DELETE",
        )

    assert calls == []


def test_execute_api_request_requires_object_payload():
    transport, calls = make_transport({})

    with pytest.raises(ValueError):
        execute_api_request(
            url=f"{DEFAULT_BASE_URL}/test",
            payload=None,
            token=API_TOKEN,
            transport=transport,
        )

    assert calls == []


@pytest.mark.parametrize(
    ("actor_id", "actor_input", "daily_run_limit"),
    [
        ("", {}, 1),
        ("actor/invalid", {}, 1),
        (" actor", {}, 1),
        (ACTOR_ID, None, 1),
        (ACTOR_ID, [], 1),
        (ACTOR_ID, {}, 0),
        (ACTOR_ID, {}, True),
    ],
)
def test_actor_execution_rejects_invalid_configuration(
    actor_id,
    actor_input,
    daily_run_limit,
    tmp_path,
):
    transport, calls = make_transport({})

    result = start_actor(
        transport,
        tmp_path,
        actor_id=actor_id,
        actor_input=actor_input,
        daily_run_limit=daily_run_limit,
    )

    assert result["ok"] is False
    assert calls == []


def test_successful_actor_execution(tmp_path):
    transport, calls = make_transport({
        "data": {
            "id": RUN_ID,
            "status": "READY",
            "defaultDatasetId": DATASET_ID,
        },
    })

    result = start_actor(
        transport,
        tmp_path,
    )

    assert result["ok"] is True
    assert result["status"] == 200
    assert result["data"]["data"]["id"] == RUN_ID
    assert result["quota_usage"] is not None

    assert len(calls) == 1

    request = calls[0]

    assert request["url"] == (
        f"{DEFAULT_BASE_URL}/acts/{ACTOR_ID}/runs"
    )
    assert request["method"] == "POST"
    assert request["payload"] == {
        "search": "Python Developer",
        "location": "Delhi",
    }
    assert request["headers"]["Authorization"] == (
        f"Bearer {API_TOKEN}"
    )


def test_actor_execution_quota_is_reserved_before_request(tmp_path):
    transport, calls = make_transport({
        "data": {
            "id": RUN_ID,
            "status": "READY",
        },
    })

    first_result = start_actor(
        transport,
        tmp_path,
        daily_run_limit=1,
    )

    second_result = start_actor(
        transport,
        tmp_path,
        daily_run_limit=1,
    )

    assert first_result["ok"] is True
    assert second_result["ok"] is False
    assert second_result["error"]["category"] == "resource_exhausted"

    assert len(calls) == 1


def test_actor_execution_does_not_expose_token(tmp_path):
    transport, _ = make_transport({
        "data": {
            "id": RUN_ID,
            "status": "READY",
        },
    })

    result = start_actor(
        transport,
        tmp_path,
    )

    assert API_TOKEN not in json.dumps(result)


def test_actor_run_http_error_is_returned(tmp_path):
    transport, calls = make_transport(
        {"error": "unauthorized"},
        status=401,
    )

    result = start_actor(
        transport,
        tmp_path,
    )

    assert result["ok"] is False
    assert result["status"] == 401
    assert result["error"]["category"] == "authentication_error"
    assert result["quota_usage"] is not None
    assert len(calls) == 1


def test_get_actor_run():
    transport, calls = make_transport({
        "data": {
            "id": RUN_ID,
            "status": "SUCCEEDED",
            "defaultDatasetId": DATASET_ID,
        },
    })

    result = get_actor_run(
        run_id=RUN_ID,
        token=API_TOKEN,
        transport=transport,
    )

    assert result["ok"] is True
    assert result["data"]["data"]["status"] == "SUCCEEDED"

    assert calls[0]["url"] == (
        f"{DEFAULT_BASE_URL}/actor-runs/{RUN_ID}"
    )
    assert calls[0]["method"] == "GET"


def test_get_actor_run_rejects_invalid_run_id():
    transport, calls = make_transport({})

    result = get_actor_run(
        run_id="../invalid",
        token=API_TOKEN,
        transport=transport,
    )

    assert result["ok"] is False
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_get_dataset_items():
    transport, calls = make_transport([
        {
            "title": "Python Developer",
            "company": "Example",
        },
    ])

    result = get_dataset_items(
        dataset_id=DATASET_ID,
        token=API_TOKEN,
        transport=transport,
        limit=50,
        offset=100,
    )

    assert result["ok"] is True
    assert result["data"][0]["title"] == "Python Developer"

    assert calls[0]["url"] == (
        f"{DEFAULT_BASE_URL}/datasets/{DATASET_ID}/items"
    )
    assert calls[0]["method"] == "GET"
    assert calls[0]["payload"] == {
        "format": "json",
        "clean": True,
        "limit": 50,
        "offset": 100,
    }


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": True}, "limit"),
        ({"offset": -1}, "offset"),
        ({"offset": True}, "offset"),
        ({"clean": "true"}, "clean"),
    ],
)
def test_get_dataset_items_rejects_invalid_parameters(
    kwargs,
    expected_message,
):
    transport, calls = make_transport([])

    arguments = {
        "dataset_id": DATASET_ID,
        "token": API_TOKEN,
        "transport": transport,
    }
    arguments.update(kwargs)

    result = get_dataset_items(**arguments)

    assert result["ok"] is False
    assert result["error"]["category"] == "invalid_request"
    assert expected_message in result["error"]["message"]
    assert calls == []


def test_get_dataset_items_rejects_invalid_dataset_id():
    transport, calls = make_transport([])

    result = get_dataset_items(
        dataset_id="dataset/invalid",
        token=API_TOKEN,
        transport=transport,
    )

    assert result["ok"] is False
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_dataset_transport_failure_is_returned():
    def transport(url, payload, timeout, **kwargs):
        raise TimeoutError("simulated timeout")

    result = get_dataset_items(
        dataset_id=DATASET_ID,
        token=API_TOKEN,
        transport=transport,
    )

    assert result["ok"] is False
    assert result["error"]["category"] == "timeout"
