import json

import pytest

from scripts.adzuna_adapter import (
    DEFAULT_BASE_URL,
    DEFAULT_COUNTRY,
    execute_task,
    get_capabilities,
    normalise_job,
    parse_page_token,
)


APP_ID = "test-app-id"
APP_KEY = "test-app-key"

DEFAULT_TASK = object()


def make_task(**overrides):
    task = {
        "task_id": "adzuna-task-001",
        "source_id": "adzuna",
        "action": "search",
        "queries": ["Python Developer"],
        "locations": ["Delhi"],
    }
    task.update(overrides)
    return task


def make_transport(response_data, status=200, headers=None):
    calls = []

    def transport(url, payload, timeout):
        calls.append({
            "url": url,
            "payload": payload,
            "timeout": timeout,
        })

        return (
            status,
            headers or {"Content-Type": "application/json"},
            json.dumps(response_data).encode("utf-8"),
        )

    return transport, calls


def make_job(**overrides):
    job = {
        "id": "12345",
        "title": "Python Developer",
        "description": "Develop backend applications.",
        "redirect_url": "https://example.com/jobs/12345",
        "created": "2026-12-01T10:00:00Z",
        "location": {"display_name": "Delhi, India"},
        "company": {"display_name": "Example Technologies"},
        "category": {"label": "IT Jobs"},
        "contract_type": "permanent",
        "contract_time": "full_time",
        "salary_min": 500000,
        "salary_max": 900000,
        "salary_is_predicted": True,
    }
    job.update(overrides)
    return job


def execute_with_transport(
    task=DEFAULT_TASK,
    *,
    transport,
    tmp_path,
    **kwargs,
):
    if task is DEFAULT_TASK:
        task = make_task()

    return execute_task(
        task,
        app_id=APP_ID,
        app_key=APP_KEY,
        transport=transport,
        quota_state_path=tmp_path / "adzuna-quota.json",
        **kwargs,
    )


def test_get_capabilities():
    capabilities = get_capabilities()

    assert capabilities["query_mode"] == "single"
    assert capabilities["location_mode"] == "single"
    assert capabilities["pagination"] is True
    assert capabilities["continuation_mode"] == "page_token"
    assert capabilities["max_queries_per_request"] == 1
    assert capabilities["max_locations_per_request"] == 1
    assert capabilities["supported_actions"] == ["search", "continue"]


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("2", 2),
        ("3", 3),
        ("10", 10),
    ],
)
def test_parse_valid_page_tokens(token, expected):
    assert parse_page_token(token) == expected


@pytest.mark.parametrize(
    "token",
    [
        None,
        "",
        "1",
        "0",
        "-2",
        "2.5",
        "abc",
        2,
        True,
    ],
)
def test_parse_invalid_page_tokens(token):
    with pytest.raises(ValueError):
        parse_page_token(token)


def test_normalise_job():
    retrieved_at = "2026-12-08T10:00:00+00:00"

    result = normalise_job(
        make_job(),
        retrieved_at,
    )

    assert result["source_id"] == "adzuna"
    assert result["source_job_id"] == "12345"
    assert result["title"] == "Python Developer"
    assert result["company"] == "Example Technologies"
    assert result["description"] == "Develop backend applications."
    assert result["original_url"] == (
        "https://example.com/jobs/12345"
    )
    assert result["location"] == "Delhi, India"
    assert result["employment_type"] == "permanent"
    assert result["publication_date"] == "2026-12-01T10:00:00Z"
    assert result["retrieved_at"] == retrieved_at

    assert result["provider_metadata"] == {
        "category": "IT Jobs",
        "salary_min": 500000,
        "salary_max": 900000,
        "salary_is_predicted": True,
    }


def test_normalise_job_handles_missing_nested_fields():
    result = normalise_job(
        {
            "id": 123,
            "title": "Developer",
            "location": "Delhi",
            "company": None,
            "category": None,
        },
        "2026-12-08T10:00:00+00:00",
    )

    assert result["source_job_id"] == "123"
    assert result["location"] is None
    assert result["company"] is None
    assert result["provider_metadata"]["category"] is None


def test_successful_search_returns_normalised_jobs(tmp_path):
    transport, calls = make_transport({
        "count": 1,
        "results": [make_job()],
    })

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
    )

    assert result["status"] == "completed"
    assert result["task_id"] == "adzuna-task-001"
    assert result["source_id"] == "adzuna"
    assert len(result["records"]) == 1

    assert result["records"][0]["title"] == "Python Developer"
    assert result["pagination"]["has_more"] is False
    assert result["pagination"]["next_page_token"] is None

    assert result["usage"]["requests"] == 1
    assert result["metadata"]["completed_requests"] == 1
    assert result["metadata"]["retrieved_at"] is not None
    assert result["metadata"]["quota_usage"] is not None

    assert len(calls) == 1


def test_search_builds_expected_request(tmp_path):
    transport, calls = make_transport({
        "count": 0,
        "results": [],
    })

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
        page_size=15,
        timeout=10,
        country="IN",
    )

    assert result["status"] == "completed"
    assert len(calls) == 1

    request = calls[0]

    assert request["url"] == (
        f"{DEFAULT_BASE_URL}/jobs/{DEFAULT_COUNTRY}/search/1"
    )
    assert request["payload"] == {
        "app_id": APP_ID,
        "app_key": APP_KEY,
        "what": "Python Developer",
        "where": "Delhi",
        "results_per_page": 15,
    }
    assert request["timeout"] == 10


def test_search_trims_query_and_location(tmp_path):
    task = make_task(
        queries=["  Python Developer  "],
        locations=["  Delhi  "],
    )

    transport, calls = make_transport({
        "count": 0,
        "results": [],
    })

    result = execute_with_transport(
        task,
        transport=transport,
        tmp_path=tmp_path,
    )

    assert result["status"] == "completed"
    assert calls[0]["payload"]["what"] == "Python Developer"
    assert calls[0]["payload"]["where"] == "Delhi"


def test_search_returns_next_page_token(tmp_path):
    transport, calls = make_transport({
        "count": 45,
        "results": [make_job()],
    })

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
        page_size=20,
    )

    assert result["status"] == "completed"
    assert result["pagination"]["has_more"] is True
    assert result["pagination"]["next_page_token"] == "2"
    assert len(calls) == 1


def test_continue_uses_requested_page(tmp_path):
    task = make_task(
        action="continue",
        page_token="3",
    )

    transport, calls = make_transport({
        "count": 100,
        "results": [make_job()],
    })

    result = execute_with_transport(
        task,
        transport=transport,
        tmp_path=tmp_path,
        page_size=20,
    )

    assert result["status"] == "completed"
    assert calls[0]["url"].endswith("/jobs/in/search/3")
    assert result["pagination"]["next_page_token"] == "4"


@pytest.mark.parametrize(
    ("task", "expected_category"),
    [
        (None, "invalid_request"),
        ({}, "invalid_request"),
        (make_task(source_id="indeed"), "invalid_request"),
        (make_task(task_id=""), "invalid_request"),
        (make_task(action="delete"), "unsupported_operation"),
        (make_task(queries=[]), "invalid_request"),
        (
            make_task(queries=["Python", "Java"]),
            "invalid_request",
        ),
        (make_task(locations=[]), "invalid_request"),
        (
            make_task(locations=["Delhi", "Mumbai"]),
            "invalid_request",
        ),
        (
            make_task(action="continue"),
            "invalid_request",
        ),
    ],
)
def test_invalid_tasks_are_rejected(
    task,
    expected_category,
    tmp_path,
):
    transport, calls = make_transport({
        "count": 0,
        "results": [],
    })

    result = execute_with_transport(
        task,
        transport=transport,
        tmp_path=tmp_path,
    )

    assert result["status"] == "blocked"
    assert result["error"]["category"] == expected_category
    assert result["usage"]["requests"] == 0
    assert calls == []


@pytest.mark.parametrize(
    ("kwargs", "expected_message"),
    [
        ({"page_size": 0}, "page_size"),
        ({"page_size": True}, "page_size"),
        ({"timeout": 0}, "timeout"),
        ({"timeout": False}, "timeout"),
        ({"daily_limit": 0}, "daily_limit"),
        ({"daily_limit": True}, "daily_limit"),
        ({"base_url": ""}, "base_url"),
        ({"country": "india"}, "country"),
        ({"country": "1"}, "country"),
    ],
)
def test_invalid_configuration_is_rejected(
    kwargs,
    expected_message,
    tmp_path,
):
    transport, calls = make_transport({
        "count": 0,
        "results": [],
    })

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
        **kwargs,
    )

    assert result["status"] == "blocked"
    assert result["error"]["category"] == "configuration_error"
    assert expected_message in result["error"]["message"]
    assert calls == []


def test_missing_credentials_block_request(tmp_path):
    transport, calls = make_transport({
        "count": 0,
        "results": [],
    })

    result = execute_task(
        make_task(),
        app_id=None,
        app_key=None,
        transport=transport,
        quota_state_path=tmp_path / "quota.json",
    )

    assert result["status"] == "blocked"
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_missing_transport_blocks_request(tmp_path):
    result = execute_task(
        make_task(),
        app_id=APP_ID,
        app_key=APP_KEY,
        transport=None,
        quota_state_path=tmp_path / "quota.json",
    )

    assert result["status"] == "blocked"
    assert result["error"]["category"] == "configuration_error"
    assert result["usage"]["requests"] == 0


def test_quota_is_reserved_before_request(tmp_path):
    transport, calls = make_transport({
        "count": 0,
        "results": [],
    })

    state_path = tmp_path / "quota.json"

    first_result = execute_task(
        make_task(),
        app_id=APP_ID,
        app_key=APP_KEY,
        transport=transport,
        daily_limit=1,
        quota_state_path=state_path,
    )

    second_result = execute_task(
        make_task(task_id="adzuna-task-002"),
        app_id=APP_ID,
        app_key=APP_KEY,
        transport=transport,
        daily_limit=1,
        quota_state_path=state_path,
    )

    assert first_result["status"] == "completed"
    assert second_result["status"] == "blocked"
    assert second_result["error"]["category"] == "resource_exhausted"

    # The second request must be stopped before transport execution.
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("status", "expected_category"),
    [
        (400, "invalid_request"),
        (401, "authentication_error"),
        (403, "access_denied"),
        (429, "rate_limited"),
        (500, "provider_error"),
    ],
)
def test_provider_http_errors_are_mapped(
    status,
    expected_category,
    tmp_path,
):
    transport, calls = make_transport(
        {"error": "provider error"},
        status=status,
    )

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
    )

    assert result["status"] in {"failed", "blocked"}
    assert result["error"]["category"] == expected_category
    assert result["error"]["provider_status"] == status
    assert result["usage"]["requests"] == 1
    assert len(calls) == 1


def test_invalid_json_response_is_rejected(tmp_path):
    def transport(url, payload, timeout):
        return (
            200,
            {"Content-Type": "application/json"},
            b"not valid json",
        )

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "response_error"
    assert result["usage"]["requests"] == 1


@pytest.mark.parametrize(
    "response_data",
    [
        [],
        {},
        {"count": "10", "results": []},
        {"count": -1, "results": []},
        {"count": True, "results": []},
        {"count": 1, "results": "invalid"},
        {"count": 1, "results": [None]},
    ],
)
def test_invalid_provider_payload_is_rejected(
    response_data,
    tmp_path,
):
    transport, _ = make_transport(response_data)

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "response_error"


def test_credentials_are_not_exposed_in_result(tmp_path):
    transport, _ = make_transport({
        "count": 0,
        "results": [],
    })

    result = execute_with_transport(
        transport=transport,
        tmp_path=tmp_path,
    )

    serialized_result = json.dumps(result)

    assert APP_ID not in serialized_result
    assert APP_KEY not in serialized_result
