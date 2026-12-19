"""Coordinate JobQuest provider execution and result collection."""

from __future__ import annotations

from scripts import indeed_adapter, jooble_adapter, naukri_adapter
from scripts.provider_http import urllib_transport
from scripts.provider_quota import DEFAULT_STATE_PATH


APIFY_SOURCES = {"naukri", "indeed"}


def _job_key(job: dict) -> tuple:
    """Build a practical deduplication key for a normalized job."""

    url = job.get("original_url")

    if isinstance(url, str) and url.strip():
        return ("url", url.strip())

    source_id = job.get("source_id")
    source_job_id = job.get("source_job_id")

    if source_id and source_job_id:
        return ("source_id", source_id, str(source_job_id))

    title = str(job.get("title") or "").strip().casefold()
    company = str(job.get("company") or "").strip().casefold()
    location = str(job.get("location") or "").strip().casefold()

    if not any((title, company, location)):
        return ("unidentified", id(job))

    return ("details", title, company, location)


def _collect_actor(
    source_id: str,
    task: dict,
    *,
    api_token: str | None,
    transport,
) -> dict:
    """Collect a previously started Naukri or Indeed Actor run."""

    metadata = task.get("metadata") or {}
    run_id = metadata.get("run_id")
    dataset_id = metadata.get("dataset_id")

    if not isinstance(run_id, str) or not run_id.strip():
        return {
            "task_id": task.get("task_id"),
            "source_id": source_id,
            "status": "blocked",
            "records": [],
            "metadata": {},
            "error": {
                "category": "invalid_task_state",
                "message": "Apify task metadata is missing a valid run_id",
                "retryable": False,
            },
        }

    if source_id == "naukri":
        return naukri_adapter.collect_run(
            run_id,
            dataset_id=dataset_id,
            task_id=task["task_id"],
            api_token=api_token,
            transport=transport,
        )

    return indeed_adapter.collect_run(
        run_id,
        dataset_id=dataset_id,
        task_id=task["task_id"],
        api_token=api_token,
        transport=transport,
    )


def _execute_task(
    task: dict,
    *,
    api_keys: dict,
    transports: dict,
    apify_state_path,
) -> dict:
    """Dispatch one planned task to its existing provider adapter."""

    source_id = task.get("source_id")

    if source_id == "jooble":
        return jooble_adapter.execute_task(
            task,
            api_key=api_keys.get("jooble"),
            transport=transports.get(
                "jooble",
                jooble_adapter.urllib_transport,
            ),
        )

    if source_id == "naukri":
        return naukri_adapter.execute_task(
            task,
            api_token=api_keys.get("apify"),
            transport=transports.get("apify", urllib_transport),
            state_path=str(apify_state_path),
        )

    if source_id == "indeed":
        return indeed_adapter.execute_task(
            task,
            api_token=api_keys.get("apify"),
            transport=transports.get("apify", urllib_transport),
            state_path=str(apify_state_path),
        )

    return {
        "task_id": task.get("task_id"),
        "source_id": source_id,
        "status": "blocked",
        "records": [],
        "metadata": {},
        "error": {
            "category": "unsupported_source",
            "message": f"No adapter configured for source: {source_id}",
            "retryable": False,
        },
    }


def _build_observations(tasks: list[dict]) -> list[dict]:
    """Create planner observations from completed Jooble searches."""

    observations = []

    for task in tasks:
        if (
            task.get("source_id") != "jooble"
            or task.get("status") != "completed"
        ):
            continue

        pagination = task.get("pagination") or {}

        observations.append({
            "source_id": "jooble",
            "role_family_id": task.get("role_family_id"),
            "searched_terms": task.get("queries", []),
            "searched_locations": task.get("locations", []),
            "coverage_gap": False,
            "low_relevant_job_yield": False,
            "has_more": pagination.get("has_more", False),
            "next_page_token": pagination.get("next_page_token"),
            "metrics": {
                "records": len(task.get("records", [])),
            },
        })

    return observations


def _collect_jobs(tasks: list[dict]) -> list[dict]:
    """Combine completed task records and remove duplicate jobs."""

    jobs = []
    seen = set()

    for task in tasks:
        if task.get("status") != "completed":
            continue

        for job in task.get("records", []):
            if not isinstance(job, dict):
                continue

            key = _job_key(job)

            if key in seen:
                continue

            seen.add(key)
            jobs.append(job)

    return jobs



def execute_discovery(
    plan: dict,
    *,
    allow_apify_execution: bool = False,
    allow_apify_collection: bool = True,
    api_keys: dict | None = None,
    transports: dict | None = None,
    apify_state_path=DEFAULT_STATE_PATH,
) -> dict:
    """Execute planned searches and resume previously running Actor runs.

    Starting new Apify Actor runs is disabled unless explicitly enabled.
    Collection of existing Apify runs is enabled by default.
    The shared daily Apify execution quota remains in force.

    Note: the daily quota does not enforce the monthly $5 compute allowance.
    """

    if not isinstance(plan, dict):
        raise ValueError("plan must be an object")

    planned_tasks = plan.get("tasks")

    if not isinstance(planned_tasks, list):
        raise ValueError("plan.tasks must be a list")

    if not isinstance(allow_apify_execution, bool):
        raise ValueError(
            "allow_apify_execution must be a boolean"
        )

    if not isinstance(allow_apify_collection, bool):
        raise ValueError(
            "allow_apify_collection must be a boolean"
        )

    api_keys = api_keys or {}
    transports = transports or {}

    tasks = []
    task_results = []

    for original_task in planned_tasks:
        if not isinstance(original_task, dict):
            raise ValueError("Every planned task must be an object")

        task = dict(original_task)
        status = task.get("status", "planned")
        source_id = task.get("source_id")

        if status in {"completed", "failed", "blocked"}:
            tasks.append(task)
            continue

        if status not in {"planned", "running"}:
            raise ValueError(
                f"Unsupported task status: {status}"
            )

        # Apify execution and collection have separate permissions.
        if source_id in APIFY_SOURCES:
            if status == "planned" and not allow_apify_execution:
                tasks.append(task)
                continue

            if status == "running" and not allow_apify_collection:
                tasks.append(task)
                continue

        if status == "running":
            if source_id not in APIFY_SOURCES:
                tasks.append(task)
                continue

            result = _collect_actor(
                source_id,
                task,
                api_token=api_keys.get("apify"),
                transport=transports.get("apify", urllib_transport),
            )

        else:
            result = _execute_task(
                task,
                api_keys=api_keys,
                transports=transports,
                apify_state_path=apify_state_path,
            )

        task["status"] = result.get("status", "failed")
        task["metadata"] = {
            **(task.get("metadata") or {}),
            **(result.get("metadata") or {}),
        }
        task["records"] = result.get("records") or []

        if "pagination" in result:
            task["pagination"] = result["pagination"]

        if result.get("error") is not None:
            task["error"] = result["error"]
        else:
            task.pop("error", None)

        task_results.append(result)
        tasks.append(task)

    pending_tasks = [
        task for task in tasks
        if task.get("status") in {"planned", "running"}
    ]

    failed_tasks = [
        task for task in tasks
        if task.get("status") in {"failed", "blocked"}
    ]

    jobs = _collect_jobs(tasks)

    return {
        "jobs": jobs,
        "job_count": len(jobs),
        "task_results": task_results,
        "execution_state": {
            "tasks": tasks,
        },
        "observations": _build_observations(tasks),
        "pending_tasks": pending_tasks,
        "failed_tasks": failed_tasks,
        "summary": {
            "total_tasks": len(tasks),
            "completed_tasks": sum(
                task.get("status") == "completed"
                for task in tasks
            ),
            "running_tasks": sum(
                task.get("status") == "running"
                for task in tasks
            ),
            "planned_tasks": sum(
                task.get("status") == "planned"
                for task in tasks
            ),
            "failed_tasks": len(failed_tasks),
            "job_count": len(jobs),
        },
    }
