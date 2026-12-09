from __future__ import annotations

import json

import pytest

from scripts import indeed_adapter


UNSET = object()


def make_task(
    *,
    queries=UNSET,
    locations=UNSET,
    task_id="indeed-task-1",
):
    if queries is UNSET:
        queries = ["Business Development Manager"]

    if locations is UNSET:
        locations = ["Delhi NCR"]

    return {
        "task_id": task_id,
        "source_id": "indeed",
        "action": "search",
        "queries": queries,
        "locations": locations,
    }


def make_transport(*responses):
    """Create a fake transport returning queued HTTP responses."""
    calls = []
    queued_responses = list(responses)

    def transport(
        url,
        payload,
        timeout,
        *,
        method="GET",
        headers=None,
    ):
        calls.append({
            "url": url,
            "payload": payload,
            "timeout": timeout,
            "method": method,
            "headers": headers or {},
        })

        if not queued_responses:
            raise AssertionError("Unexpected HTTP request")

        status, body, response_headers = queued_responses.pop(0)

        return (
            status,
            response_headers or {},
            json.dumps(body).encode("utf-8"),
        )

    return transport, calls


def make_quota_path(tmp_path):
    return str(tmp_path / "apify-quota.json")


def actor_start_response(
    *,
    run_id="run123",
    dataset_id="dataset123",
    status="READY",
):
    return {
        "data": {
            "id": run_id,
            "defaultDatasetId": dataset_id,
            "status": status,
            "startedAt": "2026-12-09T07:00:00.000Z",
        }
    }


def actor_run_response(
    *,
    status="SUCCEEDED",
    dataset_id="dataset123",
):
    return {
        "data": {
            "id": "run123",
            "defaultDatasetId": dataset_id,
            "status": status,
        }
    }


def make_job_record(**overrides):
    record = {
        "site": "indeed",
        "id": "job-123",
        "title": "Business Development Manager",
        "company": "Example Technologies",
        "job_url": "https://in.indeed.com/viewjob?jk=123",
        "job_url_direct": "https://example.com/apply",
        "location": "Delhi NCR",
        "description": "Manage strategic business partnerships.",
        "date_posted": "2026-12-08",
        "job_type": ["Full-time"],
        "skills": ["Sales", "Partnerships"],
        "is_remote": False,
        "experience_range": "5-8 years",
    }

    record.update(overrides)
    return record


# ---------------------------------------------------------------------
# Capabilities
# ---------------------------------------------------------------------


def test_get_capabilities():
    capabilities = indeed_adapter.get_capabilities()

    assert capabilities["source_id"] == "indeed"
    assert capabilities["provider"] == "apify"
    assert capabilities["actor_id"] == "aptamind~jobs-scraper"

    assert capabilities["query_mode"] == "multiple"
    assert capabilities["location_mode"] == "single"
    assert capabilities["pagination"] is False

    assert capabilities["max_queries_per_request"] == 10
    assert capabilities["max_locations_per_request"] == 1

    assert capabilities["execution_mode"] == "asynchronous"
    assert capabilities["collection_required"] is True
    assert capabilities["automatic_polling"] is False
    assert capabilities["automatic_retries"] is False

    assert capabilities["supports_remote_filter"] is True
    assert capabilities["supports_work_mode_filter"] is False
    assert capabilities["supports_experience_filter"] is False


# ---------------------------------------------------------------------
# Task validation
# ---------------------------------------------------------------------


def test_validate_task_success():
    validated, error = indeed_adapter.validate_task(make_task())

    assert error is None
    assert validated == {
        "task_id": "indeed-task-1",
        "source_id": "indeed",
        "queries": ["Business Development Manager"],
        "locations": ["Delhi NCR"],
    }


def test_validate_task_strips_whitespace():
    task = make_task(
        task_id="  task-1  ",
        queries=["  Manager  "],
        locations=["  Delhi NCR  "],
    )

    validated, error = indeed_adapter.validate_task(task)

    assert error is None
    assert validated["task_id"] == "task-1"
    assert validated["queries"] == ["Manager"]
    assert validated["locations"] == ["Delhi NCR"]


def test_validate_task_deduplicates_queries():
    task = make_task(
        queries=[
            "Business Development Manager",
            "Operations Manager",
            "Business Development Manager",
        ]
    )

    validated, error = indeed_adapter.validate_task(task)

    assert error is None
    assert validated["queries"] == [
        "Business Development Manager",
        "Operations Manager",
    ]


@pytest.mark.parametrize(
    "task",
    [
        None,
        [],
        "invalid",
    ],
)
def test_validate_task_rejects_non_dictionary(task):
    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "invalid_request"


def test_validate_task_rejects_empty_task_id():
    task = make_task(task_id=" ")

    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "invalid_request"


def test_validate_task_rejects_wrong_source():
    task = make_task()
    task["source_id"] = "naukri"

    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "invalid_request"


def test_validate_task_rejects_unsupported_action():
    task = make_task()
    task["action"] = "details"

    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "unsupported_operation"


@pytest.mark.parametrize(
    "queries",
    [
        None,
        [],
        "Manager",
        [""],
        ["   "],
        [123],
    ],
)
def test_validate_task_rejects_invalid_queries(queries):
    task = make_task(queries=queries)

    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "invalid_request"


def test_validate_task_rejects_more_than_ten_queries():
    task = make_task(
        queries=[f"Job query {index}" for index in range(11)]
    )

    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "invalid_request"


@pytest.mark.parametrize(
    "locations",
    [
        None,
        [],
        ["Delhi NCR", "Mumbai"],
        [""],
        ["   "],
        [123],
        "Delhi NCR",
    ],
)
def test_validate_task_rejects_invalid_locations(locations):
    task = make_task(locations=locations)

    validated, error = indeed_adapter.validate_task(task)

    assert validated is None
    assert error["category"] == "invalid_request"


# ---------------------------------------------------------------------
# Location resolution
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        (
            "Delhi NCR",
            {
                "location": "Delhi NCR",
                "is_remote": False,
            },
        ),
        (
            "Remote India",
            {
                "location": "India",
                "is_remote": True,
            },
        ),
        (
            "Remote",
            {
                "location": "India",
                "is_remote": True,
            },
        ),
        (
            "India",
            {
                "location": "India",
                "is_remote": False,
            },
        ),
        (
            "All India",
            {
                "location": "India",
                "is_remote": False,
            },
        ),
    ],
)
def test_resolve_location(location, expected):
    assert indeed_adapter.resolve_location(location) == expected


@pytest.mark.parametrize(
    "location",
    [
        None,
        "",
        "   ",
        123,
    ],
)
def test_resolve_location_rejects_invalid_input(location):
    with pytest.raises(ValueError):
        indeed_adapter.resolve_location(location)


# ---------------------------------------------------------------------
# Actor input construction
# ---------------------------------------------------------------------


def test_build_actor_input():
    task = make_task(
        queries=[
            "Business Development Manager",
            "Strategic Partnerships Manager",
        ]
    )

    actor_input = indeed_adapter.build_actor_input(task)

    assert actor_input == {
        "search_terms": [
            "Business Development Manager",
            "Strategic Partnerships Manager",
        ],
        "location": "Delhi NCR",
        "sites": ["indeed"],
        "results_wanted": 20,
        "country": "india",
        "is_remote": False,
        "residential_fallback": False,
        "relax_query_on_zero": False,
        "proxyConfiguration": {
            "useApifyProxy": True,
        },
    }


def test_build_actor_input_remote_india():
    actor_input = indeed_adapter.build_actor_input(
        make_task(locations=["Remote India"])
    )

    assert actor_input["location"] == "India"
    assert actor_input["is_remote"] is True


def test_build_actor_input_uses_only_indeed():
    actor_input = indeed_adapter.build_actor_input(make_task())

    assert actor_input["sites"] == ["indeed"]


def test_build_actor_input_disables_residential_fallback():
    actor_input = indeed_adapter.build_actor_input(make_task())

    assert actor_input["residential_fallback"] is False
    assert actor_input["proxyConfiguration"] == {
        "useApifyProxy": True,
    }


def test_build_actor_input_disables_query_relaxation():
    actor_input = indeed_adapter.build_actor_input(make_task())

    assert actor_input["relax_query_on_zero"] is False


@pytest.mark.parametrize(
    "results_wanted",
    [
        0,
        -1,
        51,
        True,
        False,
        1.5,
        "20",
    ],
)
def test_build_actor_input_rejects_invalid_result_limits(
    results_wanted,
):
    with pytest.raises(ValueError):
        indeed_adapter.build_actor_input(
            make_task(),
            results_wanted=results_wanted,
        )


@pytest.mark.parametrize(
    "country",
    [
        "",
        "   ",
        "india123",
        "india@",
        "भारत",
        123,
    ],
)
def test_build_actor_input_rejects_invalid_country(country):
    with pytest.raises(ValueError):
        indeed_adapter.build_actor_input(
            make_task(),
            country=country,
        )


def test_build_actor_input_rejects_multiple_locations():
    task = make_task(
        locations=["Delhi NCR", "Mumbai"]
    )

    with pytest.raises(ValueError):
        indeed_adapter.build_actor_input(task)


def test_build_actor_input_rejects_too_many_queries():
    task = make_task(
        queries=[f"Query {index}" for index in range(11)]
    )

    with pytest.raises(ValueError):
        indeed_adapter.build_actor_input(task)


# ---------------------------------------------------------------------
# Request-attempt detection and normalization
# ---------------------------------------------------------------------


def test_request_was_attempted_with_http_status():
    assert indeed_adapter.request_was_attempted({
        "status": 201,
    }) is True


def test_request_was_attempted_with_network_error():
    assert indeed_adapter.request_was_attempted({
        "error": {
            "category": "network_error",
        },
    }) is True


def test_request_was_attempted_with_timeout():
    assert indeed_adapter.request_was_attempted({
        "error": {
            "category": "timeout",
        },
    }) is True


def test_request_was_not_attempted_without_status_or_network_error():
    assert indeed_adapter.request_was_attempted({
        "error": {
            "category": "configuration_error",
        },
    }) is False


def test_request_was_not_attempted_for_non_dictionary():
    assert indeed_adapter.request_was_attempted(None) is False


def test_normalise_job():
    normalized = indeed_adapter.normalise_job(
        make_job_record(),
        retrieved_at="2026-12-09T07:00:00+00:00",
    )

    assert normalized["source_id"] == "indeed"
    assert normalized["source_job_id"] == "job-123"
    assert normalized["title"] == "Business Development Manager"
    assert normalized["company"] == "Example Technologies"

    assert normalized["original_url"] == (
        "https://in.indeed.com/viewjob?jk=123"
    )

    assert normalized["location"] == "Delhi NCR"
    assert normalized["employment_type"] == "Full-time"
    assert normalized["advertised_experience"] == "5-8 years"

    assert normalized["skills"] == [
        "Sales",
        "Partnerships",
    ]

    assert normalized["retrieved_at"] == (
        "2026-12-09T07:00:00+00:00"
    )


def test_normalise_job_uses_direct_url_when_job_url_missing():
    record = make_job_record(job_url=None)

    normalized = indeed_adapter.normalise_job(record)

    assert normalized["original_url"] == (
        "https://example.com/apply"
    )


def test_normalise_job_handles_missing_optional_fields():
    normalized = indeed_adapter.normalise_job({
        "title": "Operations Manager",
    })

    assert normalized["title"] == "Operations Manager"
    assert normalized["company"] is None
    assert normalized["original_url"] is None
    assert normalized["description"] == ""
    assert normalized["skills"] == []


def test_normalise_job_converts_job_type_list():
    normalized = indeed_adapter.normalise_job(
        make_job_record(
            job_type=["Full-time", "Contract"]
        )
    )

    assert normalized["employment_type"] == (
        "Full-time, Contract"
    )


def test_normalise_job_handles_skills_string():
    normalized = indeed_adapter.normalise_job(
        make_job_record(skills="Python")
    )

    assert normalized["skills"] == ["Python"]


def test_normalise_job_rejects_other_job_boards():
    with pytest.raises(ValueError):
        indeed_adapter.normalise_job(
            make_job_record(site="linkedin")
        )


def test_normalise_job_rejects_missing_title():
    with pytest.raises(ValueError):
        indeed_adapter.normalise_job(
            make_job_record(title=" ")
        )


# ---------------------------------------------------------------------
# Actor execution
# ---------------------------------------------------------------------


def test_execute_task_starts_actor_run(tmp_path):
    transport, calls = make_transport(
        (201, actor_start_response(), {})
    )

    result = indeed_adapter.execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "running"
    assert result["task_id"] == "indeed-task-1"
    assert result["source_id"] == "indeed"

    assert result["metadata"]["run_id"] == "run123"
    assert result["metadata"]["dataset_id"] == "dataset123"
    assert result["metadata"]["actor_status"] == "READY"
    assert result["metadata"]["max_records"] == 20

    assert len(calls) == 1
    assert calls[0]["method"] == "POST"

    assert "/acts/aptamind~jobs-scraper/runs" in calls[0]["url"]

    assert calls[0]["headers"]["Authorization"] == (
        "Bearer test-token"
    )

    assert calls[0]["payload"]["sites"] == ["indeed"]
    assert calls[0]["payload"]["residential_fallback"] is False


def test_execute_task_passes_multiple_queries(tmp_path):
    transport, calls = make_transport(
        (201, actor_start_response(), {})
    )

    task = make_task(
        queries=[
            "Business Development Manager",
            "Strategic Partnerships Manager",
            "Corporate Sales Manager",
        ]
    )

    result = indeed_adapter.execute_task(
        task,
        api_token="test-token",
        transport=transport,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "running"

    assert calls[0]["payload"]["search_terms"] == [
        "Business Development Manager",
        "Strategic Partnerships Manager",
        "Corporate Sales Manager",
    ]

    assert result["metadata"]["max_records"] == 60


def test_execute_task_rejects_missing_task():
    result = indeed_adapter.execute_task()

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_request"


def test_execute_task_rejects_invalid_timeout(tmp_path):
    transport, calls = make_transport()

    result = indeed_adapter.execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        timeout=True,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_execute_task_rejects_invalid_daily_run_limit(tmp_path):
    transport, calls = make_transport()

    result = indeed_adapter.execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        daily_run_limit=0,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_execute_task_rejects_invalid_actor_response(tmp_path):
    transport, calls = make_transport(
        (201, {"data": {"status": "READY"}}, {})
    )

    result = indeed_adapter.execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )
    assert len(calls) == 1



def test_execute_task_rejects_invalid_outer_response_data(tmp_path):
    transport, calls = make_transport(
        (201, [], {})
    )

    result = indeed_adapter.execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )
    assert len(calls) == 1


def test_execute_task_rejects_invalid_nested_actor_data(tmp_path):
    transport, calls = make_transport(
        (201, {"data": []}, {})
    )

    result = indeed_adapter.execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        state_path=make_quota_path(tmp_path),
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )
    assert len(calls) == 1



def test_execute_task_respects_daily_run_quota(tmp_path):
    transport, calls = make_transport(
        (201, actor_start_response(), {})
    )

    state_path = make_quota_path(tmp_path)

    first_result = indeed_adapter.execute_task(
        make_task(task_id="task-1"),
        api_token="test-token",
        transport=transport,
        daily_run_limit=1,
        state_path=state_path,
    )

    second_result = indeed_adapter.execute_task(
        make_task(task_id="task-2"),
        api_token="test-token",
        transport=transport,
        daily_run_limit=1,
        state_path=state_path,
    )

    assert first_result["status"] == "running"
    assert second_result["status"] == "failed"

    assert len(calls) == 1


# ---------------------------------------------------------------------
# Run collection
# ---------------------------------------------------------------------


def test_collect_run_returns_running_for_active_actor(tmp_path):
    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="RUNNING"),
            {},
        )
    )

    result = indeed_adapter.collect_run(
        "run123",
        task_id="indeed-task-1",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "running"
    assert result["metadata"]["actor_status"] == "RUNNING"
    assert len(calls) == 1



def test_collect_run_rejects_invalid_nested_actor_data():
    transport, calls = make_transport(
        (
            200,
            {"data": []},
            {},
        )
    )

    result = indeed_adapter.collect_run(
        "run123",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )
    assert len(calls) == 1


def test_collect_run_rejects_missing_api_token():
    transport, calls = make_transport()

    result = indeed_adapter.collect_run(
        "run123",
        environ={},
        transport=transport,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "configuration_error"
    )
    assert calls == []



def test_collect_run_returns_failed_for_failed_actor(tmp_path):
    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="FAILED"),
            {},
        )
    )

    result = indeed_adapter.collect_run(
        "run123",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "actor_run_failed"
    assert len(calls) == 1


def test_collect_run_retrieves_dataset_after_success():
    records = [
        make_job_record(),
        make_job_record(
            id="job-456",
            title="Strategic Partnerships Manager",
        ),
    ]

    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="SUCCEEDED"),
            {},
        ),
        (
            200,
            records,
            {},
        ),
    )

    result = indeed_adapter.collect_run(
        "run123",
        task_id="indeed-task-1",
        api_token="test-token",
        transport=transport,
        max_records=50,
    )

    assert result["status"] == "completed"
    assert len(result["records"]) == 2

    assert result["metadata"]["raw_record_count"] == 2
    assert result["metadata"]["normalised_record_count"] == 2

    assert len(calls) == 2
    assert calls[0]["method"] == "GET"
    assert calls[1]["method"] == "GET"

    assert "/actor-runs/run123" in calls[0]["url"]
    assert "/datasets/dataset123/items" in calls[1]["url"]


def test_collect_run_uses_explicit_dataset_id():
    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="SUCCEEDED"),
            {},
        ),
        (
            200,
            [make_job_record()],
            {},
        ),
    )

    result = indeed_adapter.collect_run(
        "run123",
        dataset_id="explicitdataset",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "completed"
    assert "/datasets/explicitdataset/items" in calls[1]["url"]


def test_collect_run_rejects_missing_run_id():
    result = indeed_adapter.collect_run(" ")

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_request"


@pytest.mark.parametrize(
    "max_records",
    [
        0,
        -1,
        501,
        True,
        1.5,
        "20",
    ],
)
def test_collect_run_rejects_invalid_max_records(max_records):
    result = indeed_adapter.collect_run(
        "run123",
        max_records=max_records,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_request"


def test_collect_run_rejects_unexpected_actor_status():
    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="UNKNOWN"),
            {},
        )
    )

    result = indeed_adapter.collect_run(
        "run123",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )
    assert len(calls) == 1


def test_collect_run_rejects_missing_dataset_id():
    transport, calls = make_transport(
        (
            200,
            actor_run_response(
                status="SUCCEEDED",
                dataset_id=None,
            ),
            {},
        )
    )

    result = indeed_adapter.collect_run(
        "run123",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )
    assert len(calls) == 1


def test_collect_run_ignores_malformed_individual_records():
    records = [
        make_job_record(),
        {"title": ""},
        make_job_record(
            id="job-456",
            title="Operations Manager",
        ),
    ]

    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="SUCCEEDED"),
            {},
        ),
        (
            200,
            records,
            {},
        ),
    )

    result = indeed_adapter.collect_run(
        "run123",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "completed"
    assert len(result["records"]) == 2

    assert result["metadata"]["raw_record_count"] == 3
    assert result["metadata"]["normalised_record_count"] == 2


def test_collect_run_rejects_non_list_dataset_response():
    transport, calls = make_transport(
        (
            200,
            actor_run_response(status="SUCCEEDED"),
            {},
        ),
        (
            200,
            {"items": []},
            {},
        ),
    )

    result = indeed_adapter.collect_run(
        "run123",
        api_token="test-token",
        transport=transport,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == (
        "invalid_provider_response"
    )


# ---------------------------------------------------------------------
# Result envelope
# ---------------------------------------------------------------------


def test_build_result_omits_error_when_not_provided():
    result = indeed_adapter.build_result(
        task_id="task-1",
        status="completed",
    )

    assert result["task_id"] == "task-1"
    assert result["source_id"] == "indeed"
    assert result["status"] == "completed"
    assert result["records"] == []
    assert result["metadata"] == {}
    assert result["usage"]["requests"] == 0
    assert "error" not in result
