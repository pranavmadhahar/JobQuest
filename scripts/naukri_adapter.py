"""Naukri job-search adapter backed by an Apify Actor.

The adapter starts an asynchronous Actor run and collects its dataset
separately. It does not poll automatically or retry requests.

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


SOURCE_ID = "naukri"
ACTOR_ID = "admm~naukri-jobs-scraper"

DEFAULT_MAX_JOBS = 100
MAX_ALLOWED_JOBS = 1000

DEFAULT_MAX_PAGES = 5
MAX_ALLOWED_PAGES = 50

DEFAULT_MAX_CONCURRENCY = 3
DEFAULT_DAILY_RUN_LIMIT = 1

DEFAULT_TIMEOUT = APIFY_DEFAULT_TIMEOUT

SUPPORTED_CITIES = (
    "Ahmedabad",
    "Bangalore",
    "Bhopal",
    "Bhubaneswar",
    "Chandigarh",
    "Chennai",
    "Coimbatore",
    "Delhi NCR",
    "Faridabad",
    "Ghaziabad",
    "Goa",
    "Gurgaon",
    "Guwahati",
    "Hyderabad",
    "Indore",
    "Jaipur",
    "Jalandhar",
    "Jamshedpur",
    "Kanpur",
    "Kochi",
    "Kolkata",
    "Kozhikode",
    "Lucknow",
    "Ludhiana",
    "Madurai",
    "Mangalore",
    "Mumbai",
    "Mysore",
    "Nagpur",
    "Nashik",
    "Noida",
    "Patna",
    "Pondicherry",
    "Pune",
    "Raipur",
    "Rajkot",
    "Ranchi",
    "Salem",
    "Shimla",
    "Surat",
    "Thane",
    "Thiruvananthapuram",
    "Tiruchirappalli",
    "Trichy",
    "Udaipur",
    "Vadodara",
    "Varanasi",
    "Vijayawada",
    "Visakhapatnam",
)

CITY_ALIASES = {
    "delhi": "Delhi NCR",
    "new delhi": "Delhi NCR",
    "gurugram": "Gurgaon",
    "bangalore": "Bangalore",
    "bengaluru": "Bangalore",
    "mysuru": "Mysore",
    "trivandrum": "Thiruvananthapuram",
    "pondicherry": "Pondicherry",
    "remote india": "Remote",
}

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
        "location_mode": "multiple",
        "pagination": False,
        "execution_mode": "asynchronous",
        "collection_required": True,
        "automatic_polling": False,
        "automatic_retries": False,
        "supported_actions": ["search"],
        "supports_full_details": True,
        "supports_remote_filter": True,
        "supports_work_mode_filter": True,
        "supports_experience_filter": True,
        "default_max_jobs": DEFAULT_MAX_JOBS,
        "max_allowed_jobs": MAX_ALLOWED_JOBS,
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

    if (
        not isinstance(locations, list)
        or not locations
        or any(
            not isinstance(value, str) or not value.strip()
            for value in locations
        )
    ):
        return None, {
            "category": "invalid_request",
            "message": "locations must contain non-empty locations",
            "retryable": False,
        }

    return {
        "task_id": task_id.strip(),
        "source_id": SOURCE_ID,
        "queries": list(dict.fromkeys(
            value.strip() for value in queries
        )),
        "locations": list(dict.fromkeys(
            value.strip() for value in locations
        )),
    }, None


def resolve_location(location: str) -> dict[str, Any]:
    """Resolve a user location to the Actor's supported input format."""
    if not isinstance(location, str) or not location.strip():
        raise ValueError("location must be a non-empty string")

    cleaned = location.strip()
    folded = cleaned.casefold()

    city_lookup = {
        city.casefold(): city
        for city in SUPPORTED_CITIES
    }

    canonical = CITY_ALIASES.get(
        folded,
        city_lookup.get(folded, cleaned),
    )

    if folded in {"india", "all india"}:
        return {
            "cities": [],
            "locations": [],
            "work_modes": [],
        }

    if canonical == "Remote":
        return {
            "cities": [],
            "locations": [],
            "work_modes": ["remote"],
        }

    if canonical in SUPPORTED_CITIES:
        return {
            "cities": [canonical],
            "locations": [],
            "work_modes": [],
        }

    return {
        "cities": [],
        "locations": [cleaned],
        "work_modes": [],
    }


def build_actor_input(
    task: dict[str, Any],
    *,
    max_jobs: int = DEFAULT_MAX_JOBS,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    scrape_details: bool = True,
    only_new_jobs: bool = False,
) -> dict[str, Any]:
    """Build and validate the Naukri Actor input."""
    if not isinstance(task, dict):
        raise ValueError("task must be a dictionary")

    # Validate numeric configuration.
    if (
        isinstance(max_jobs, bool)
        or not isinstance(max_jobs, int)
        or max_jobs <= 0
        or max_jobs > MAX_ALLOWED_JOBS
    ):
        raise ValueError(
            f"max_jobs must be an integer between 1 and {MAX_ALLOWED_JOBS}"
        )

    if (
        isinstance(max_pages, bool)
        or not isinstance(max_pages, int)
        or not 1 <= max_pages <= MAX_ALLOWED_PAGES
    ):
        raise ValueError(
            f"max_pages must be an integer between 1 and {MAX_ALLOWED_PAGES}"
        )

    if (
        isinstance(max_concurrency, bool)
        or not isinstance(max_concurrency, int)
        or not 1 <= max_concurrency <= 20
    ):
        raise ValueError(
            "max_concurrency must be an integer between 1 and 20"
        )

    # Validate Boolean configuration.
    if not isinstance(scrape_details, bool):
        raise ValueError("scrape_details must be a Boolean")

    if not isinstance(only_new_jobs, bool):
        raise ValueError("only_new_jobs must be a Boolean")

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

    if (
        not isinstance(locations, list)
        or not locations
        or any(
            not isinstance(value, str) or not value.strip()
            for value in locations
        )
    ):
        raise ValueError("locations must contain non-empty locations")

    queries = list(dict.fromkeys(
        value.strip() for value in queries
    ))

    locations = list(dict.fromkeys(
        value.strip() for value in locations
    ))

    nationwide = any(
        value.casefold() in {"india", "all india"}
        for value in locations
    )

    if nationwide and len(locations) > 1:
        raise ValueError(
            "All India cannot be combined with specific locations"
        )

    resolved_locations = [
        resolve_location(location)
        for location in locations
    ]

    cities = list(dict.fromkeys(
        city
        for resolved in resolved_locations
        for city in resolved["cities"]
    ))

    actor_locations = list(dict.fromkeys(
        location
        for resolved in resolved_locations
        for location in resolved["locations"]
    ))

    work_modes = list(dict.fromkeys(
        mode
        for resolved in resolved_locations
        for mode in resolved["work_modes"]
    ))

    return {
        "keywords": queries,
        "cities": cities,
        "locations": actor_locations,
        "freshnessDays": "30",
        "workModes": work_modes,
        "scrapeDetails": scrape_details,
        "onlyNewJobs": only_new_jobs,
        "maxJobs": max_jobs,
        "maxPages": max_pages,
        "maxConcurrency": max_concurrency,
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
    """Normalize a Naukri Actor dataset record."""
    if not isinstance(record, dict):
        raise ValueError("Job record must be a dictionary")

    title = record.get("title")
    company = record.get("companyName")
    job_url = record.get("jobUrl")

    if not isinstance(title, str) or not title.strip():
        raise ValueError("Job record is missing a valid title")

    if not isinstance(company, str) or not company.strip():
        company = None

    if not isinstance(job_url, str) or not job_url.strip():
        job_url = None

    locations = record.get("locations")

    if isinstance(locations, list):
        location = ", ".join(
            value.strip()
            for value in locations
            if isinstance(value, str) and value.strip()
        )
    elif isinstance(locations, str):
        location = locations.strip() or None
    else:
        location = None

    description = (
        record.get("description")
        or record.get("snippet")
        or ""
    )

    if not isinstance(description, str):
        description = str(description)

    skills = record.get("keySkills") or record.get("tags") or []

    if isinstance(skills, str):
        skills = [skills]

    if not isinstance(skills, list):
        skills = []

    skills = [
        value.strip()
        for value in skills
        if isinstance(value, str) and value.strip()
    ]

    experience = record.get("experience")
    min_experience = record.get("minExperience")
    max_experience = record.get("maxExperience")

    advertised_experience = experience

    if advertised_experience is None and (
        min_experience is not None or max_experience is not None
    ):
        advertised_experience = {
            "minimum": min_experience,
            "maximum": max_experience,
        }

    work_arrangement = record.get("workMode")

    if not work_arrangement:
        work_arrangement = None

    employment_type = record.get("employmentType")

    if not isinstance(employment_type, str):
        employment_type = None

    publication_date = (
        record.get("createdDate")
        or record.get("postedLabel")
    )

    source_job_id = record.get("jobId")

    provider_metadata = {
        "salary": record.get("salary"),
        "salary_min": record.get("salaryMin"),
        "salary_max": record.get("salaryMax"),
        "salary_currency": record.get("salaryCurrency"),
        "apply_url": record.get("applyUrl"),
        "company_rating": record.get("companyRating"),
        "company_reviews": record.get("companyReviews"),
        "company_about": record.get("companyAbout"),
        "company_website": record.get("companyWebsite"),
        "company_address": record.get("companyAddress"),
        "role": record.get("role"),
        "role_category": record.get("roleCategory"),
        "department": record.get("department"),
        "industry": record.get("industry"),
        "education_ug": record.get("educationUG"),
        "education_pg": record.get("educationPG"),
        "education_doctorate": record.get("educationDoctorate"),
        "openings": record.get("openings"),
        "applicants": record.get("applicants"),
        "views": record.get("views"),
        "logo": record.get("logo"),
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
        "employment_type": employment_type,
        "advertised_experience": advertised_experience,
        "publication_date": publication_date,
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
    max_jobs: int = DEFAULT_MAX_JOBS,
    max_pages: int = DEFAULT_MAX_PAGES,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    scrape_details: bool = True,
    only_new_jobs: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    daily_run_limit: int = DEFAULT_DAILY_RUN_LIMIT,
    state_path: str | Path = DEFAULT_STATE_PATH,
) -> dict[str, Any]:
    """Start one Naukri Actor run.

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
            max_jobs=max_jobs,
            max_pages=max_pages,
            max_concurrency=max_concurrency,
            scrape_details=scrape_details,
            only_new_jobs=only_new_jobs,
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
                "max_jobs": max_jobs,
                "max_pages": max_pages,
            },
            request_count=request_count,
            error=build_error(response),
        )

    data = response.get("data") or {}

    run_id = data.get("id")
    dataset_id = data.get("defaultDatasetId")
    actor_status = data.get("status")

    if not isinstance(run_id, str) or not run_id.strip():
        return build_result(
            task_id=validated_task["task_id"],
            status="failed",
            metadata={},
            request_count=request_count,
            error={
                "category": "invalid_provider_response",
                "message": "Apify response did not contain a valid run ID",
                "retryable": False,
            },
        )

    return build_result(
        task_id=validated_task["task_id"],
        status="running",
        metadata={
            "run_id": run_id,
            "dataset_id": dataset_id,
            "actor_status": actor_status,
            "max_jobs": max_jobs,
            "max_pages": max_pages,
            "quota_usage": response.get("quota_usage"),
            "started_at": data.get("startedAt"),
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
    max_jobs: int = DEFAULT_MAX_JOBS,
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
            isinstance(max_jobs, bool)
            or not isinstance(max_jobs, int)
            or not 1 <= max_jobs <= MAX_ALLOWED_JOBS
        ):
            raise ValueError(
                f"max_jobs must be between 1 and {MAX_ALLOWED_JOBS}"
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

    resolved_token = resolve_api_token(
        api_token,
        environ=environ,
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

    run_data = run_response.get("data") or {}
    actor_status = run_data.get("status")

    if actor_status in ACTIVE_ACTOR_STATUSES:
        return build_result(
            task_id=task_id,
            status="running",
            metadata={
                "run_id": run_id,
                "dataset_id": (
                    dataset_id or run_data.get("defaultDatasetId")
                ),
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
                "dataset_id": (
                    dataset_id or run_data.get("defaultDatasetId")
                ),
                "actor_status": actor_status,
            },
            request_count=request_count,
            error={
                "category": "actor_run_failed",
                "message": (
                    f"Naukri Actor run ended with status {actor_status}"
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

    resolved_dataset_id = (
        dataset_id or run_data.get("defaultDatasetId")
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
        limit=max_jobs,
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

    for raw_record in raw_records[:max_jobs]:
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
