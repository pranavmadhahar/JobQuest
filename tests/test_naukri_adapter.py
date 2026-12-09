import json

from tempfile import TemporaryDirectory

from scripts.naukri_adapter import (
    ACTOR_ID,
    DEFAULT_MAX_JOBS,
    build_actor_input,
    collect_run,
    execute_task,
    get_capabilities,
    normalise_job,
    resolve_location,
)


DEFAULT_TASK = object()


def make_task(
    *,
    task_id="task-1",
    source_id="naukri",
    action="search",
    queries=None,
    locations=None,
):
    return {
        "task_id": task_id,
        "source_id": source_id,
        "action": action,
        "queries": queries if queries is not None else ["Python Developer"],
        "locations": locations if locations is not None else ["Delhi"],
    }


def make_job(**overrides):
    record = {
        "jobId": "naukri-123",
        "title": "Python Developer",
        "companyName": "Example Technologies",
        "locations": ["Delhi NCR"],
        "experience": "2-5 years",
        "salary": "₹8-12 LPA",
        "salaryMin": 800000,
        "salaryMax": 1200000,
        "salaryCurrency": "INR",
        "tags": ["Python", "Django"],
        "snippet": "Build backend services",
        "postedLabel": "2 days ago",
        "createdDate": "2026-12-01",
        "companyRating": 4.2,
        "companyReviews": 120,
        "jobUrl": "https://www.naukri.com/job-listings-example",
        "applyUrl": "https://www.naukri.com/apply-example",
        "description": "Develop and maintain Python applications.",
        "keySkills": ["Python", "Django", "PostgreSQL"],
        "preferredSkills": ["AWS"],
        "role": "Software Development",
        "roleCategory": "Technology",
        "department": "Engineering",
        "industry": "IT Services",
        "employmentType": "Full Time",
        "workMode": "Hybrid",
        "educationUG": "B.Tech",
        "educationPG": "M.Tech",
        "educationDoctorate": None,
        "openings": 2,
        "applicants": 40,
        "views": 250,
        "minExperience": 2,
        "maxExperience": 5,
        "companyAbout": "A technology company.",
        "companyWebsite": "https://example.com",
        "companyAddress": "Delhi, India",
        "logo": "https://example.com/logo.png",
    }
    record.update(overrides)
    return record


def make_actor_run_response(
    *,
    run_id="run-123",
    dataset_id="dataset-123",
    status="READY",
):
    return {
        "ok": True,
        "status": 201,
        "data": {
            "id": run_id,
            "defaultDatasetId": dataset_id,
            "status": status,
            "startedAt": "2026-12-08T10:00:00.000Z",
        },
        "error": None,
    }


def make_transport(response):
    calls = []

    def transport(url, payload, timeout, *, method="GET", headers=None):
        calls.append(
            {
                "url": url,
                "payload": payload,
                "timeout": timeout,
                "method": method,
                "headers": headers,
            }
        )

        return to_http_response(response)

    return transport, calls


def make_sequence_transport(responses):
    calls = []
    remaining = list(responses)

    def transport(url, payload, timeout, *, method="GET", headers=None):
        calls.append(
            {
                "url": url,
                "payload": payload,
                "timeout": timeout,
                "method": method,
                "headers": headers,
            }
        )

        if not remaining:
            raise AssertionError("Unexpected additional HTTP request")

        response = remaining.pop(0)

        if isinstance(response, Exception):
            raise response

        return to_http_response(response)

    return transport, calls


def to_http_response(response):
    """Convert a normalized test fixture into a raw HTTP response."""

    if isinstance(response, Exception):
        raise response

    if not isinstance(response, dict):
        raise TypeError("Test response must be a dictionary")

    if not response.get("ok"):
        error = response.get("error") or {}

        if response.get("status") is None:
            category = error.get("category")

            if category == "timeout":
                raise TimeoutError

            raise ConnectionError

    status = response.get("status")

    if not isinstance(status, int):
        raise ValueError("Test response must contain an HTTP status")

    body = json.dumps(response.get("data")).encode("utf-8")

    return status, {}, body


def execute_with_transport(
    *,
    task=DEFAULT_TASK,
    response=None,
    transport=None,
    **kwargs,
):
    if transport is None:
        transport, calls = make_transport(
            response if response is not None else make_actor_run_response()
        )
    else:
        calls = None

    if task is DEFAULT_TASK:
        task = make_task()

    with TemporaryDirectory() as temp_dir:
        result = execute_task(
            task,
            api_token="test-token",
            transport=transport,
            environ={},
            state_path=f"{temp_dir}/quota.json",
            **kwargs,
        )

    return result, calls


def test_get_capabilities():
    capabilities = get_capabilities()

    assert capabilities["source_id"] == "naukri"
    assert capabilities["provider"] == "apify"
    assert capabilities["actor_id"] == ACTOR_ID
    assert capabilities["query_mode"] == "multiple"
    assert capabilities["location_mode"] == "multiple"
    assert capabilities["pagination"] is False
    assert capabilities["execution_mode"] == "asynchronous"
    assert capabilities["collection_required"] is True
    assert capabilities["automatic_polling"] is False
    assert capabilities["automatic_retries"] is False
    assert capabilities["supported_actions"] == ["search"]


def test_resolve_location_supported_city():
    result = resolve_location("Delhi NCR")

    assert result == {
        "cities": ["Delhi NCR"],
        "locations": [],
        "work_modes": [],
    }


def test_resolve_location_is_case_insensitive():
    result = resolve_location("dElHi")

    assert result["cities"] == ["Delhi NCR"]


def test_resolve_location_alias():
    result = resolve_location("Bengaluru")

    assert result["cities"] == ["Bangalore"]


def test_resolve_location_gurugram_alias():
    result = resolve_location("Gurugram")

    assert result["cities"] == ["Gurgaon"]


def test_resolve_location_custom_location():
    result = resolve_location("Greater Noida")

    assert result == {
        "cities": [],
        "locations": ["Greater Noida"],
        "work_modes": [],
    }


def test_resolve_location_all_india():
    result = resolve_location("All India")

    assert result == {
        "cities": [],
        "locations": [],
        "work_modes": [],
    }


def test_resolve_location_remote():
    result = resolve_location("Remote")

    assert result == {
        "cities": [],
        "locations": [],
        "work_modes": ["remote"],
    }


def test_resolve_location_rejects_empty_location():
    import pytest

    with pytest.raises(ValueError):
        resolve_location(" ")


def test_build_actor_input_defaults():
    task = {
        "queries": ["Python Developer"],
        "locations": [
            "Delhi",
            "Bangalore",
            "Pune",
            "Hyderabad",
        ],
    }

    result = build_actor_input(task)

    assert result["keywords"] == ["Python Developer"]
    assert result["cities"] == [
        "Delhi NCR",
        "Bangalore",
        "Pune",
        "Hyderabad",
    ]
    assert result["locations"] == []
    assert result["maxJobs"] == DEFAULT_MAX_JOBS
    assert result["maxPages"] == 5
    assert result["maxConcurrency"] == 3
    assert result["scrapeDetails"] is True
    assert result["onlyNewJobs"] is False
    assert result["proxyConfiguration"] == {
        "useApifyProxy": True,
    }

    assert "experienceYears" not in result


def test_build_actor_input_custom_limits():
    result = build_actor_input(
        {
            "queries": ["Backend Developer"],
            "locations": ["Mumbai"],
        },
        max_jobs=250,
        max_pages=10,
        max_concurrency=4,
        scrape_details=False,
        only_new_jobs=True,
    )

    assert result["keywords"] == ["Backend Developer"]
    assert result["cities"] == ["Mumbai"]
    assert result["locations"] == []

    assert result["maxJobs"] == 250
    assert result["maxPages"] == 10
    assert result["maxConcurrency"] == 4
    assert result["scrapeDetails"] is False
    assert result["onlyNewJobs"] is True


def test_build_actor_input_remote_location():
    result = build_actor_input(
        {
            "queries": ["Python Developer"],
            "locations": ["Remote"],
        }
    )

    assert result["keywords"] == ["Python Developer"]
    assert result["workModes"] == ["remote"]
    assert result["cities"] == []
    assert result["locations"] == []


def test_build_actor_input_invalid_task():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(None)


def test_build_actor_input_invalid_max_jobs():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(
            {
                "queries": ["Python"],
                "locations": ["Delhi"]
            },
            max_jobs=0,
        )


def test_build_actor_input_max_jobs_exceeds_limit():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(
            {
                "queries": ["Python"],
                "locations": ["Delhi"]
            },
            max_jobs=1001,
        )


def test_build_actor_input_rejects_boolean_max_jobs():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(
            {
                "queries": ["Python"],
                "locations": ["Delhi"]
            },
            max_jobs=True,
        )


def test_build_actor_input_invalid_max_pages():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(
            {
                "queries": ["Python"],
                "locations": ["Delhi"]
            },
            max_pages=0,
        )


def test_build_actor_input_invalid_concurrency():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(
            {
                "queries": ["Python"],
                "locations": ["Delhi"],
            },
            max_concurrency=21,
        )


def test_build_actor_input_invalid_boolean_options():
    import pytest

    with pytest.raises(ValueError):
        build_actor_input(
            {
                "queries": ["Python"],
                "locations": ["Delhi"],
            },
            scrape_details="true",
        )


def test_normalise_job():
    result = normalise_job(make_job())

    assert result["source_id"] == "naukri"
    assert result["source_job_id"] == "naukri-123"
    assert result["title"] == "Python Developer"
    assert result["company"] == "Example Technologies"
    assert result["location"] == "Delhi NCR"
    assert result["work_arrangement"] == "Hybrid"
    assert result["employment_type"] == "Full Time"
    assert result["advertised_experience"] == "2-5 years"
    assert result["original_url"] == (
        "https://www.naukri.com/job-listings-example"
    )

    assert result["skills"] == [
        "Python",
        "Django",
        "PostgreSQL",
    ]

    metadata = result["provider_metadata"]

    assert metadata["salary_min"] == 800000
    assert metadata["salary_max"] == 1200000
    assert metadata["apply_url"] == (
        "https://www.naukri.com/apply-example"
    )
    assert metadata["company_rating"] == 4.2


def test_normalise_job_uses_experience_range_when_text_missing():
    result = normalise_job(
        make_job(
            experience=None,
            minExperience=3,
            maxExperience=6,
        )
    )

    assert result["advertised_experience"] == {
        "minimum": 3,
        "maximum": 6,
    }


def test_normalise_job_uses_snippet_when_description_missing():
    result = normalise_job(
        make_job(
            description=None,
            snippet="Short job summary",
        )
    )

    assert result["description"] == "Short job summary"


def test_normalise_job_handles_string_locations():
    result = normalise_job(
        make_job(locations="Delhi NCR")
    )

    assert result["location"] == "Delhi NCR"


def test_normalise_job_handles_missing_company():
    result = normalise_job(
        make_job(companyName=None)
    )

    assert result["company"] is None


def test_normalise_job_handles_missing_skills():
    result = normalise_job(
        make_job(
            keySkills=None,
            tags=None,
        )
    )

    assert result["skills"] == []


def test_normalise_job_rejects_invalid_record():
    import pytest

    with pytest.raises(ValueError):
        normalise_job(None)


def test_normalise_job_rejects_missing_title():
    import pytest

    with pytest.raises(ValueError):
        normalise_job(
            make_job(title=None)
        )


def test_execute_task_success():
    result, calls = execute_with_transport()

    assert result["status"] == "running"
    assert result["task_id"] == "task-1"
    assert result["source_id"] == "naukri"

    assert result["metadata"]["run_id"] == "run-123"
    assert result["metadata"]["dataset_id"] == "dataset-123"
    assert result["metadata"]["actor_status"] == "READY"

    assert result["usage"]["requests"] == 1
    assert len(calls) == 1


def test_execute_task_sends_actor_input():
    transport, calls = make_transport(
        make_actor_run_response()
    )

    execute_with_transport(
        transport=transport,
    )

    assert len(calls) == 1
    assert calls[0]["method"] == "POST"

    assert calls[0]["payload"]["keywords"] == [
        "Python Developer"
    ]


def test_execute_task_uses_bearer_auth():
    transport, calls = make_transport(
        make_actor_run_response()
    )

    execute_with_transport(
        transport=transport,
    )

    headers = calls[0]["headers"]

    assert headers["Authorization"] == "Bearer test-token"


def test_execute_task_does_not_expose_api_token():
    result, _ = execute_with_transport()

    assert "test-token" not in str(result)


def test_execute_task_invalid_task():
    result = execute_task(
        None,
        api_token="test-token",
        transport=lambda *args, **kwargs: None,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_request"



def test_execute_task_accepts_multiple_queries():
    task = make_task(queries=["Python", "Django"])

    result, calls = execute_with_transport(task=task)

    assert result["status"] == "running"
    assert result["metadata"]["run_id"] == "run-123"
    assert result["metadata"]["dataset_id"] == "dataset-123"

    assert calls[0]["payload"]["keywords"] == [
        "Python",
        "Django",
    ]


def test_execute_task_accepts_multiple_locations():
    task = make_task(locations=["Delhi", "Mumbai"])

    result, calls = execute_with_transport(task=task)

    assert result["status"] == "running"
    assert result["metadata"]["run_id"] == "run-123"
    assert result["metadata"]["dataset_id"] == "dataset-123"

    assert calls[0]["payload"]["cities"] == [
        "Delhi NCR",
        "Mumbai",
    ]



def test_execute_task_rejects_unsupported_action():
    result = execute_task(
        make_task(action="continue"),
        api_token="test-token",
        transport=lambda *args, **kwargs: None,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "unsupported_operation"


def test_execute_task_invalid_configuration():
    result, calls = execute_with_transport(
        max_jobs=0,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_execute_task_invalid_timeout():
    result, calls = execute_with_transport(
        timeout=0,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "configuration_error"
    assert calls == []


def test_execute_task_missing_credentials():
    result = execute_task(
        make_task(),
        environ={},
        transport=lambda *args, **kwargs: None,
        state_path=":memory:",
    )

    assert result["status"] == "failed"


def test_execute_task_missing_transport():
    result = execute_task(
        make_task(),
        api_token="test-token",
        transport=None,
        environ={},
        state_path=":memory:",
    )

    assert result["status"] == "failed"


def test_execute_task_quota_enforced(tmp_path):
    state_path = tmp_path / "quota.json"

    transport, calls = make_transport(
        make_actor_run_response()
    )

    first = execute_task(
        make_task(),
        api_token="test-token",
        transport=transport,
        environ={},
        state_path=str(state_path),
        daily_run_limit=1,
    )

    second = execute_task(
        make_task(task_id="task-2"),
        api_token="test-token",
        transport=transport,
        environ={},
        state_path=str(state_path),
        daily_run_limit=1,
    )

    assert first["status"] == "running"
    assert second["status"] == "failed"
    assert len(calls) == 1


def test_execute_task_http_error():
    response = {
        "ok": False,
        "status": 429,
        "data": None,
        "error": {
            "category": "rate_limited",
            "message": "Rate limited",
            "retryable": True,
            "provider_status": 429,
        },
    }

    result, calls = execute_with_transport(
        response=response,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "rate_limited"
    assert result["usage"]["requests"] == 1
    assert len(calls) == 1


def test_execute_task_counts_timeout_as_attempted_request():
    response = {
        "ok": False,
        "status": None,
        "data": None,
        "error": {
            "category": "timeout",
            "message": "Request timed out",
            "retryable": True,
        },
    }

    result, _ = execute_with_transport(
        response=response,
    )

    assert result["status"] == "failed"
    assert result["usage"]["requests"] == 1


def test_execute_task_rejects_missing_run_id():
    response = {
        "ok": True,
        "status": 201,
        "data": {
            "defaultDatasetId": "dataset-123",
            "status": "READY",
        },
        "error": None,
    }

    result, _ = execute_with_transport(
        response=response,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_provider_response"


def test_collect_run_success():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "defaultDatasetId": "dataset-123",
            "status": "SUCCEEDED",
        },
        "error": None,
    }

    dataset_response = {
        "ok": True,
        "status": 200,
        "data": [
            make_job(),
            make_job(
                jobId="naukri-456",
                title="Backend Engineer",
            ),
        ],
        "error": None,
    }

    transport, calls = make_sequence_transport(
        [
            run_response,
            dataset_response,
        ]
    )

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "completed"
    assert len(result["records"]) == 2
    assert result["records"][0]["title"] == "Python Developer"
    assert result["records"][1]["title"] == "Backend Engineer"

    assert result["usage"]["requests"] == 2
    assert len(calls) == 2


def test_collect_run_uses_explicit_dataset_id():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "status": "SUCCEEDED",
        },
        "error": None,
    }

    dataset_response = {
        "ok": True,
        "status": 200,
        "data": [make_job()],
        "error": None,
    }

    transport, calls = make_sequence_transport(
        [
            run_response,
            dataset_response,
        ]
    )

    result = collect_run(
        "run-123",
        dataset_id="dataset-explicit",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "completed"
    assert len(result["records"]) == 1

    assert "dataset-explicit" in calls[1]["url"]


def test_collect_run_active_does_not_poll():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "defaultDatasetId": "dataset-123",
            "status": "RUNNING",
        },
        "error": None,
    }

    transport, calls = make_transport(run_response)

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "running"
    assert result["metadata"]["actor_status"] == "RUNNING"
    assert result["usage"]["requests"] == 1
    assert len(calls) == 1


def test_collect_run_failed_actor():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "defaultDatasetId": "dataset-123",
            "status": "FAILED",
        },
        "error": None,
    }

    transport, calls = make_transport(run_response)

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "actor_run_failed"
    assert len(calls) == 1


def test_collect_run_missing_dataset_id():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "status": "SUCCEEDED",
        },
        "error": None,
    }

    transport, calls = make_transport(run_response)

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_provider_response"
    assert len(calls) == 1


def test_collect_run_dataset_http_error():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "defaultDatasetId": "dataset-123",
            "status": "SUCCEEDED",
        },
        "error": None,
    }

    dataset_response = {
        "ok": False,
        "status": 500,
        "data": None,
        "error": {
            "category": "provider_error",
            "message": "Dataset unavailable",
            "retryable": True,
            "provider_status": 500,
        },
    }

    transport, calls = make_sequence_transport(
        [
            run_response,
            dataset_response,
        ]
    )

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "failed"
    assert result["usage"]["requests"] == 2
    assert len(calls) == 2


def test_collect_run_invalid_dataset_payload():
    run_response = {
        "ok": True,
        "status": 200,
        "data": {
            "id": "run-123",
            "defaultDatasetId": "dataset-123",
            "status": "SUCCEEDED",
        },
        "error": None,
    }

    dataset_response = {
        "ok": True,
        "status": 200,
        "data": {
            "items": [],
        },
        "error": None,
    }

    transport, _ = make_sequence_transport(
        [
            run_response,
            dataset_response,
        ]
    )

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_provider_response"


def test_collect_run_counts_timeout():
    run_response = {
        "ok": False,
        "status": None,
        "data": None,
        "error": {
            "category": "timeout",
            "message": "Request timed out",
            "retryable": True,
        },
    }

    transport, _ = make_transport(run_response)

    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=transport,
        environ={},
    )

    assert result["status"] == "failed"
    assert result["usage"]["requests"] == 1


def test_collect_run_rejects_invalid_run_id():
    result = collect_run(
        "",
        api_token="test-token",
        transport=lambda *args, **kwargs: None,
    )

    assert result["status"] == "failed"
    assert result["error"]["category"] == "invalid_request"


def test_collect_run_missing_transport():
    result = collect_run(
        "run-123",
        api_token="test-token",
        transport=None,
        environ={},
    )

    assert result["status"] == "failed"


def test_build_actor_input_remote_india_location():
    result = build_actor_input(
        {
            "queries": ["Python Developer"],
            "locations": ["Remote India"],
        }
    )

    assert result["workModes"] == ["remote"]
    assert result["cities"] == []
    assert result["locations"] == []
