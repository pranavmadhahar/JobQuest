"""Indeed job-search adapter backed by an Apify Actor.

The adapter starts an asynchronous Actor run and collects its dataset
separately. It does not poll automatically or retry requests.

The Actor has internal retry behavior documented by its publisher.
Residential fallback and query relaxation are explicitly disabled.

No live requests are made unless the caller explicitly invokes the
adapter with credentials and an HTTP transport.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.apify_client import (
    DEFAULT_TIMEOUT as APIFY_DEFAULT_TIMEOUT,
    get_actor_run,
    get_dataset_items,
    start_actor_run,
    validate_identifier,
)
from scripts.provider_http import get_secret
from scripts.provider_quota import DEFAULT_STATE_PATH


SOURCE_ID = "indeed"
ACTOR_ID = "aptamind~jobs-scraper"

DEFAULT_RESULTS_WANTED = 20
MAX_ALLOWED_RESULTS_WANTED = 50

MAX_SEARCH_TERMS = 10
MAX_ALLOWED_RECORDS = MAX_ALLOWED_RESULTS_WANTED * MAX_SEARCH_TERMS

DEFAULT_COUNTRY = "india"
DEFAULT_DAILY_RUN_LIMIT = 1
DEFAULT_TIMEOUT = APIFY_DEFAULT_TIMEOUT

ACTIVE_ACTOR_STATUSES = {
    "READY",
    "RUNNING",
    "TIMING-OUT",
    "ABORTING",
}

TERMINAL_FAILURE_STATUSES = {
    "FAILED",
    "ABORTED",
    "TIMED-OUT",
}

DEFAULT_TASK = object()


def utc_now() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def get_capabilities() -> dict[str, Any]:
    """Return the capabilities supported by this adapter."""
    return {
        "source_id": SOURCE_ID,
        "provider": "apify",
        "actor_id": ACTOR_ID,
        "query_mode": "multiple",
        "location_mode": "single",
        "pagination": False,
        "max_queries_per_request": MAX_SEARCH_TERMS,
        "max_locations_per_request": 1,
        "execution_mode": "asynchronous",
        "collection_required": True,
        "automatic_polling": False,
        "automatic_retries": False,
        "actor_internal_retries": True,
        "supported_actions": ["search"],
        "supports_full_details": True,
        "supports_remote_filter": True,
        "supports_work_mode_filter": False,
        "supports_experience_filter": False,
        "default_results_wanted": DEFAULT_RESULTS_WANTED,
        "max_results_wanted": MAX_ALLOWED_RESULTS_WANTED,
        "max_search_terms": MAX_SEARCH_TERMS,
    }


def validate_task(
    task: Any,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Validate the common JobQuest task envelope."""
    if not isinstance(task, dict):
        return None, {
            "category": "invalid_request",
            "message": "Task must be a dictionary",
            "retryable": False,
        }

    task_id = task.get("task_id")
    source_id = task.get("source_id")
    action = task.get("action")

    if not isinstance(task_id, str) or not task_id.strip():
        return None, {
            "category": "invalid_request",
            "message": "task_id must be a non-empty string",
            "retryable": False,
        }

    if source_id != SOURCE_ID:
        return None, {
            "category": "invalid_request",
            "message": f"source_id must be '{SOURCE_ID}'",
            "retryable": False,
        }

    if action != "search":
        return None, {
            "category": "unsupported_operation",
            "message": "Only the search action is supported",
            "retryable": False,
        }

    queries = task.get("queries")
    locations = task.get("locations")

    if (
        not isinstance(queries, list)
        or not queries
        or any(
            not isinstance(value, str) or not value.strip()
            for value in queries
        )
    ):
        return None, {
            "category": "invalid_request",
            "message": "queries must contain non-empty search queries",
            "retryable": False,
        }

    queries = list(dict.fromkeys(
        value.strip() for value in queries
    ))

    if len(queries) > MAX_SEARCH_TERMS:
        return None, {
            "category": "invalid_request",
            "message": (
                f"Indeed accepts at most {MAX_SEARCH_TERMS} "
                "search terms per Actor run"
            ),
            "retryable": False,
        }

    if (
        not isinstance(locations, list)
        or len(locations) != 1
        or not isinstance(locations[0], str)
        or not locations[0].strip()
    ):
        return None, {
            "category": "invalid_request",
            "message": "Indeed requires exactly one non-empty location",
            "retryable": False,
        }

    return {
        "task_id": task_id.strip(),
        "source_id": SOURCE_ID,
        "queries": queries,
        "locations": [locations[0].strip()],
    }, None


def resolve_location(location: str) -> dict[str, Any]:
    """Resolve a JobQuest location to Indeed Actor input."""
    if not isinstance(location, str) or not location.strip():
        raise ValueError("location must be a non-empty string")

    cleaned = location.strip()
    folded = cleaned.casefold()

    if folded in {"remote", "remote india"}:
        return {
            "location": "India",
            "is_remote": True,
        }

    if folded in {"india", "all india"}:
        return {
            "location": "India",
            "is_remote": False,
        }

    return {
        "location": cleaned,
        "is_remote": False,
    }


def build_actor_input(
    task: dict[str, Any],
    *,
    results_wanted: int = DEFAULT_RESULTS_WANTED,
    country: str = DEFAULT_COUNTRY,
) -> dict[str, Any]:
    """Build and validate the Indeed Actor input."""
    if not isinstance(task, dict):
        raise ValueError("task must be a dictionary")

    if (
        isinstance(results_wanted, bool)
        or not isinstance(results_wanted, int)
        or not 1 <= results_wanted <= MAX_ALLOWED_RESULTS_WANTED
    ):
        raise ValueError(
            "results_wanted must be an integer between "
            f"1 and {MAX_ALLOWED_RESULTS_WANTED}"
        )

    if not isinstance(country, str) or not country.strip():
        raise ValueError("country must be a non-empty string")

    country = country.strip().casefold()

    if (
        not country.isascii()
        or not country.replace("-", "").isalpha()
    ):
        raise ValueError("country must contain only letters and hyphens")

    queries = task.get("queries")
    locations = task.get("locations")

    if (
        not isinstance(queries, list)
        or not queries
        or any(
            not isinstance(value, str) or not value.strip()
            for value in queries
        )
    ):
        raise ValueError("queries must contain non-empty search queries")

    queries = list(dict.fromkeys(
        value.strip() for value in queries
    ))

    if len(queries) > MAX_SEARCH_TERMS:
        raise ValueError(
            f"At most {MAX_SEARCH_TERMS} search terms are supported"
        )

    if (
        not isinstance(locations, list)
        or len(locations) != 1
        or not isinstance(locations[0], str)
        or not locations[0].strip()
    ):
        raise ValueError("Exactly one non-empty location is required")

    resolved = resolve_location(locations[0])

    return {
        "search_terms": queries,
        "location": resolved["location"],
        "sites": ["indeed"],
        "results_wanted": results_wanted,
        "country": country,
        "is_remote": resolved["is_remote"],
        "residential_fallback": False,
        "relax_query_on_zero": False,
        "proxyConfiguration": {
            "useApifyProxy": True,
        },
    }


def request_was_attempted(response: dict[str, Any]) -> bool:
    """Determine whether an HTTP request was actually attempted."""
    if not isinstance(response, dict):
        return False

    error = response.get("error") or {}

    return (
        response.get("status") is not None
        or error.get("category") in {"timeout", "network_error"}
    )


def build_result(
    *,
    task_id: str | None,
    status: str,
    records: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    request_count: int = 0,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the common adapter result envelope."""
    result = {
        "task_id": task_id,
        "source_id": SOURCE_ID,
        "status": status,
        "records": records or [],
        "metadata": metadata or {},
        "usage": {
            "requests": request_count,
        },
    }

    if error is not None:
        result["error"] = error

    return result


def normalise_job(
    record: dict[str, Any],
    *,
    retrieved_at: str | None = None,
) -> dict[str, Any]:
    """Normalize an Indeed Actor dataset record."""
    if not isinstance(record, dict):
        raise ValueError("Job record must be a dictionary")

    site = record.get("site")

    if isinstance(site, str) and site.casefold() != "indeed":
        raise ValueError("Actor returned a record from another job board")

    title = record.get("title")
    company = record.get("company")
    job_url = record.get("job_url")

    if not isinstance(title, str) or not title.strip():
        raise ValueError("Job record is missing a valid title")

    if not isinstance(company, str) or not company.strip():
        company = None

    if not isinstance(job_url, str) or not job_url.strip():
        job_url = record.get("job_url_direct")

    if not isinstance(job_url, str) or not job_url.strip():
        job_url = None

    location = record.get("location")

    if not isinstance(location, str):
        location = None
    else:
        location = location.strip() or None

    description = record.get("description")

    if not isinstance(description, str):
        description = ""

    job_type = record.get("job_type")

    if isinstance(job_type, list):
        job_type = ", ".join(
            value.strip()
            for value in job_type
            if isinstance(value, str) and value.strip()
        )

    if not isinstance(job_type, str):
        job_type = None

    skills = record.get("skills") or []

    if isinstance(skills, str):
        skills = [skills]

    if not isinstance(skills, list):
        skills = []

    skills = [
        value.strip()
        for value in skills
        if isinstance(value, str) and value.strip()
    ]

    work_arrangement = record.get("work_arrangement")

    if not isinstance(work_arrangement, str):
        work_arrangement = (
            "remote" if record.get("is_remote") is True else None
        )

    source_job_id = record.get("id")

    provider_metadata = {
        "site": site,
        "employer": record.get("employer"),
        "posted_by_agency": record.get("posted_by_agency"),
        "apply_url": record.get("job_url_direct"),
        "apply_url_source": record.get("job_url_direct_source"),
        "salary_source": record.get("salary_source"),
        "salary_interval": record.get("interval"),
        "salary_min": record.get("min_amount"),
        "salary_max": record.get("max_amount"),
        "salary_currency": record.get("currency"),
        "is_remote": record.get("is_remote"),
        "job_level": record.get("job_level"),
        "job_function": record.get("job_function"),
        "listing_type": record.get("listing_type"),
        "other_locations": record.get("other_locations"),
        "other_titles": record.get("other_titles"),
        "other_job_urls": record.get("other_job_urls"),
        "other_sites": record.get("other_sites"),
        "company_industry": record.get("company_industry"),
        "company_url": record.get("company_url"),
        "company_website": record.get("company_url_direct"),
        "company_logo": record.get("company_logo"),
        "company_addresses": record.get("company_addresses"),
        "company_num_employees": record.get("company_num_employees"),
        "company_revenue": record.get("company_revenue"),
        "company_description": record.get("company_description"),
        "company_rating": record.get("company_rating"),
        "company_reviews_count": record.get("company_reviews_count"),
        "experience_range": record.get("experience_range"),
        "vacancy_count": record.get("vacancy_count"),
        "work_from_home_type": record.get("work_from_home_type"),
        "query_used": record.get("query_used"),
        "query_relaxed": record.get("query_relaxed"),
        "matched_terms": record.get("matched_terms"),
        "description_language": record.get("description_language"),
    }

    return {
        "source_id": SOURCE_ID,
        "source_job_id": (
            str(source_job_id)
            if source_job_id is not None
            else None
        ),
        "title": title.strip(),
        "company": company,
        "description": description.strip(),
        "original_url": job_url,
        "location": location,
        "work_arrangement": work_arrangement,
        "employment_type": job_type,
        "advertised_experience": record.get("experience_range"),
        "publication_date": record.get("date_posted"),
        "retrieved_at": retrieved_at or utc_now(),
        "skills": skills,
        "provider_metadata": provider_metadata,
    }


def build_error(
    response: dict[str, Any],
    *,
    fallback_category: str = "provider_error",
) -> dict[str, Any]:
    """Convert a shared Apify client error into the adapter error shape."""
    error = response.get("error") or {}

    return {
        "category": error.get("category") or fallback_category,
        "message": error.get("message") or "Apify request failed",
        "retryable": bool(error.get("retryable", False)),
        "provider_status": error.get("provider_status"),
    }


def resolve_api_token(
    api_token: str | None,
    environ: dict[str, str] | None = None,
) -> str | None:
    """Resolve the Apify token from an explicit value or environment."""
    if isinstance(api_token, str) and api_token.strip():
        return api_token

    return get_secret("APIFY_API_TOKEN", environ=environ)



def execute_task(
    task: Any = DEFAULT_TASK,
    *,
    api_token: str | None = None,
    transport: Any = None,
    environ: dict[str, str] | None = None,
    results_wanted: int = DEFAULT_RESULTS_WANTED,
    country: str = DEFAULT_COUNTRY,
    timeout: int = DEFAULT_TIMEOUT,
    daily_run_limit: int = DEFAULT_DAILY_RUN_LIMIT,
    state_path: str | Path = DEFAULT_STATE_PATH,
) -> dict[str, Any]:
    """Start one Indeed Actor run.

    The Actor run is asynchronous. This function does not wait for
    completion or retrieve dataset items.
    """
    if task is DEFAULT_TASK:
        task = None

    validated_task, task_error = validate_task(task)

    if validated_task is None or task_error is not None:
        return build_result(
            task_id=task.get("task_id") if isinstance(task, dict) else None,
            status="failed",
            error=task_error,
        )

    try:
        actor_input = build_actor_input(
            validated_task,
            results_wanted=results_wanted,
            country=country,
        )

        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int)
            or timeout <= 0
        ):
            raise ValueError("timeout must be a positive integer")

        if (
            isinstance(daily_run_limit, bool)
            or not isinstance(daily_run_limit, int)
            or daily_run_limit < 1
        ):
            raise ValueError("daily_run_limit must be a positive integer")

    except (TypeError, ValueError) as exc:
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            error={
                "category": "configuration_error",
                "message": str(exc),
                "retryable": False,
            },
        )

    try:
        resolved_token = resolve_api_token(
            api_token,
            environ=environ,
        )
    except ValueError as exc:
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            error={
                "category": "configuration_error",
                "message": str(exc),
                "retryable": False,
            },
        )

    if not isinstance(resolved_token, str) or not resolved_token.strip():
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            error={
                "category": "configuration_error",
                "message": "Apify API token is not configured",
                "retryable": False,
            },
        )

    response = start_actor_run(
        actor_id=ACTOR_ID,
        actor_input=actor_input,
        token=resolved_token,
        transport=transport,
        timeout=timeout,
        daily_run_limit=daily_run_limit,
        quota_state_path=state_path,
    )

    request_count = int(
        response.get("quota_usage") is not None
        or request_was_attempted(response)
    )

    if not response.get("ok"):
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            metadata={
                "results_wanted": results_wanted,
            },
            request_count=request_count,
            error=build_error(response),
        )

    response_data = response.get("data")

    if (
        not isinstance(response_data, dict)
        or not isinstance(response_data.get("data"), dict)
    ):
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": "Apify response contained an invalid data structure",
                "retryable": False,
            },
        )

    actor_data = response_data["data"]

    run_id = actor_data.get("id")
    dataset_id = actor_data.get("defaultDatasetId")
    status = actor_data.get("status")

    if not isinstance(run_id, str) or not run_id.strip():
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": "Apify response did not contain a valid run ID",
                "retryable": False,
            },
        )

    max_records = results_wanted * len(validated_task["queries"])

    return build_result(
        task_id=validated_task["task_id"],
        status="running",
        metadata={
            "run_id": run_id,
            "dataset_id": dataset_id,
            "actor_status": status,
            "search_terms": validated_task["queries"],
            "location": validated_task["locations"][0],
            "results_wanted": results_wanted,
            "max_records": max_records,
            "quota_usage": response.get("quota_usage"),
            "started_at": actor_data.get("startedAt"),
        },
        request_count=request_count,
    )




def collect_run(
    run_id: str,
    *,
    dataset_id: str | None = None,
    task_id: str | None = None,
    api_token: str | None = None,
    transport: Any = None,
    environ: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    max_records: int = MAX_ALLOWED_RECORDS,
) -> dict[str, Any]:
    """Check one Actor run and collect its dataset if it has succeeded.

    This function performs at most:
    - One Actor run status request.
    - One dataset items request, if the Actor succeeded.

    It does not poll or retry.
    """
    if not isinstance(run_id, str) or not run_id.strip():
        return build_result(
            task_id=task_id,
            status="failed",
            error={
                "category": "invalid_request",
                "message": "run_id must be a non-empty string",
                "retryable": False,
            },
        )

    try:
        validate_identifier(run_id, "run_id")

        if dataset_id is not None:
            validate_identifier(dataset_id, "dataset_id")

        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int)
            or timeout <= 0
        ):
            raise ValueError("timeout must be a positive integer")

        if (
            isinstance(max_records, bool)
            or not isinstance(max_records, int)
            or not 1 <= max_records <= MAX_ALLOWED_RECORDS
        ):
            raise ValueError(
                f"max_records must be between 1 and {MAX_ALLOWED_RECORDS}"
            )

    except (TypeError, ValueError) as exc:
        return build_result(
            task_id=task_id,
            status="failed",
            error={
                "category": "invalid_request",
                "message": str(exc),
                "retryable": False,
            },
        )

    try:
        resolved_token = resolve_api_token(
            api_token,
            environ=environ,
        )
    except ValueError as exc:
        return build_result(
            task_id=task_id,
            status="failed",
            error={
                "category": "configuration_error",
                "message": str(exc),
                "retryable": False,
            },
        )

    run_response = get_actor_run(
        run_id=run_id,
        token=resolved_token,
        transport=transport,
        timeout=timeout,
    )

    request_count = int(request_was_attempted(run_response))

    if not run_response.get("ok"):
        return build_result(
            task_id=task_id,
            status="failed",
            request_count=request_count,
            error=build_error(run_response),
        )

    response_data = run_response.get("data")

    if (
        not isinstance(response_data, dict)
        or not isinstance(response_data.get("data"), dict)
    ):
        return build_result(
            task_id=task_id,
            status="failed",
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": "Apify run response contained an invalid data structure",
                "retryable": False,
            },
        )

    actor_data = response_data["data"]

    actor_status = actor_data.get("status")
    actor_dataset_id = actor_data.get("defaultDatasetId")

    resolved_dataset_id = (
        dataset_id
        if dataset_id is not None
        else actor_dataset_id
    )

    if actor_status in ACTIVE_ACTOR_STATUSES:
        return build_result(
            task_id=task_id,
            status="running",
            metadata={
                "run_id": run_id,
                "dataset_id": resolved_dataset_id,
                "actor_status": actor_status,
            },
            request_count=request_count,
        )

    if actor_status in TERMINAL_FAILURE_STATUSES:
        return build_result(
            task_id=task_id,
            status="failed",
            metadata={
                "run_id": run_id,
                "dataset_id": resolved_dataset_id,
                "actor_status": actor_status,
            },
            request_count=request_count,
            error={
                "category": "actor_run_failed",
                "message": (
                    f"Indeed Actor run ended with status {actor_status}"
                ),
                "retryable": False,
            },
        )

    if actor_status != "SUCCEEDED":
        return build_result(
            task_id=task_id,
            status="failed",
            metadata={
                "run_id": run_id,
                "actor_status": actor_status,
            },
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": f"Unexpected Actor run status: {actor_status}",
                "retryable": False,
            },
        )

    if (
        not isinstance(resolved_dataset_id, str)
        or not resolved_dataset_id.strip()
    ):
        return build_result(
            task_id=task_id,
            status="failed",
            metadata={
                "run_id": run_id,
                "actor_status": actor_status,
            },
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": "Actor run did not provide a dataset ID",
                "retryable": False,
            },
        )

    dataset_response = get_dataset_items(
        dataset_id=resolved_dataset_id,
        token=resolved_token,
        transport=transport,
        timeout=timeout,
        limit=max_records,
    )

    request_count += int(request_was_attempted(dataset_response))

    if not dataset_response.get("ok"):
        return build_result(
            task_id=task_id,
            status="failed",
            metadata={
                "run_id": run_id,
                "dataset_id": resolved_dataset_id,
                "actor_status": actor_status,
            },
            request_count=request_count,
            error=build_error(dataset_response),
        )

    raw_records = dataset_response.get("data")

    if not isinstance(raw_records, list):
        return build_result(
            task_id=task_id,
            status="failed",
            metadata={
                "run_id": run_id,
                "dataset_id": resolved_dataset_id,
                "actor_status": actor_status,
            },
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": "Apify dataset response must be a list",
                "retryable": False,
            },
        )

    retrieved_at = utc_now()
    records = []

    for raw_record in raw_records[:max_records]:
        try:
            records.append(
                normalise_job(
                    raw_record,
                    retrieved_at=retrieved_at,
                )
            )
        except (TypeError, ValueError):
            # Ignore malformed individual records without failing
            # the entire collection.
            continue

    return build_result(
        task_id=task_id,
        status="completed",
        records=records,
        metadata={
            "run_id": run_id,
            "dataset_id": resolved_dataset_id,
            "actor_status": actor_status,
            "retrieved_at": retrieved_at,
            "raw_record_count": len(raw_records),
            "normalised_record_count": len(records),
            "completed_requests": request_count,
        },
        request_count=request_count,
    )
