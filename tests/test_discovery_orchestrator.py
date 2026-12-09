import pytest

from scripts import discovery_orchestrator as orchestrator


def make_task(
    task_id,
    source_id,
    *,
    status="planned",
    metadata=None,
    records=None,
):
    return {
        "task_id": task_id,
        "source_id": source_id,
        "status": status,
        "metadata": metadata or {},
        "records": records or [],
    }


def test_jooble_planned_task_is_executed(monkeypatch):
    task = make_task("jooble-1", "jooble")

    expected_records = [
        {
            "title": "Python Developer",
            "company": "Example Ltd",
            "original_url": "https://example.com/job/1",
        }
    ]

    def fake_execute_task(received_task, **kwargs):
        assert received_task["task_id"] == "jooble-1"
        return {
            "task_id": "jooble-1",
            "source_id": "jooble",
            "status": "completed",
            "records": expected_records,
            "metadata": {"pages_fetched": 1},
            "pagination": {
                "has_more": True,
                "next_page_token": "page-2",
            },
        }

    monkeypatch.setattr(
        orchestrator.jooble_adapter,
        "execute_task",
        fake_execute_task,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]}
    )

    assert result["job_count"] == 1
    assert result["jobs"] == expected_records

    saved_task = result["execution_state"]["tasks"][0]

    assert saved_task["status"] == "completed"
    assert saved_task["metadata"]["pages_fetched"] == 1
    assert saved_task["pagination"]["has_more"] is True
    assert saved_task["pagination"]["next_page_token"] == "page-2"


def test_apify_tasks_are_not_executed_by_default(monkeypatch):
    task = make_task("naukri-1", "naukri")

    def unexpected_call(*args, **kwargs):
        pytest.fail("Apify adapter should not be called")

    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "execute_task",
        unexpected_call,
    )
    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "collect_run",
        unexpected_call,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]}
    )

    saved_task = result["execution_state"]["tasks"][0]

    assert saved_task["status"] == "planned"
    assert result["task_results"] == []
    assert len(result["pending_tasks"]) == 1


def test_enabled_apify_task_starts_actor_run(monkeypatch, tmp_path):
    task = make_task("naukri-1", "naukri")

    def fake_execute_task(received_task, **kwargs):
        assert received_task["task_id"] == "naukri-1"
        assert kwargs["api_token"] == "test-token"
        assert kwargs["state_path"] == str(tmp_path / "usage.json")

        return {
            "task_id": "naukri-1",
            "source_id": "naukri",
            "status": "running",
            "records": [],
            "metadata": {
                "run_id": "run-123",
                "dataset_id": "dataset-123",
            },
        }

    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "execute_task",
        fake_execute_task,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]},
        allow_apify_execution=True,
        api_keys={"apify": "test-token"},
        apify_state_path=tmp_path / "usage.json",
    )

    saved_task = result["execution_state"]["tasks"][0]

    assert saved_task["status"] == "running"
    assert saved_task["metadata"]["run_id"] == "run-123"
    assert saved_task["metadata"]["dataset_id"] == "dataset-123"
    assert result["summary"]["running_tasks"] == 1


def test_running_naukri_task_collects_completed_actor_run(monkeypatch):
    records = [
        {
            "title": "Backend Developer",
            "company": "Example Ltd",
            "original_url": "https://example.com/job/2",
        }
    ]

    task = make_task(
        "naukri-1",
        "naukri",
        status="running",
        metadata={
            "run_id": "run-123",
            "dataset_id": "dataset-123",
        },
    )

    def fake_collect_run(run_id, **kwargs):
        assert run_id == "run-123"
        assert kwargs["dataset_id"] == "dataset-123"
        assert kwargs["task_id"] == "naukri-1"

        return {
            "task_id": "naukri-1",
            "source_id": "naukri",
            "status": "completed",
            "records": records,
            "metadata": {"actor_status": "SUCCEEDED"},
        }

    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "collect_run",
        fake_collect_run,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]},
        allow_apify_collection=True,
        api_keys={"apify": "test-token"},
    )

    saved_task = result["execution_state"]["tasks"][0]

    assert saved_task["status"] == "completed"
    assert saved_task["metadata"]["run_id"] == "run-123"
    assert saved_task["metadata"]["dataset_id"] == "dataset-123"
    assert saved_task["metadata"]["actor_status"] == "SUCCEEDED"
    assert result["jobs"] == records


def test_running_actor_remains_pending_when_still_running(monkeypatch):
    task = make_task(
        "indeed-1",
        "indeed",
        status="running",
        metadata={
            "run_id": "run-456",
            "dataset_id": "dataset-456",
        },
    )

    def fake_collect_run(run_id, **kwargs):
        assert run_id == "run-456"

        return {
            "task_id": "indeed-1",
            "source_id": "indeed",
            "status": "running",
            "records": [],
            "metadata": {
                "run_id": "run-456",
                "dataset_id": "dataset-456",
                "actor_status": "RUNNING",
            },
        }

    monkeypatch.setattr(
        orchestrator.indeed_adapter,
        "collect_run",
        fake_collect_run,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]},
        allow_apify_collection=True
    )

    saved_task = result["execution_state"]["tasks"][0]

    assert saved_task["status"] == "running"
    assert saved_task["metadata"]["run_id"] == "run-456"
    assert saved_task["metadata"]["dataset_id"] == "dataset-456"
    assert len(result["pending_tasks"]) == 1


def test_failed_collection_preserves_actor_identifiers(monkeypatch):
    task = make_task(
        "naukri-1",
        "naukri",
        status="running",
        metadata={
            "run_id": "run-789",
            "dataset_id": "dataset-789",
        },
    )

    def fake_collect_run(run_id, **kwargs):
        return {
            "task_id": "naukri-1",
            "source_id": "naukri",
            "status": "failed",
            "records": [],
            "metadata": {},
            "error": {
                "category": "provider_error",
                "message": "Unable to retrieve Actor status",
                "retryable": True,
            },
        }

    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "collect_run",
        fake_collect_run,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]},
        allow_apify_collection=True
    )

    saved_task = result["execution_state"]["tasks"][0]

    assert saved_task["status"] == "failed"
    assert saved_task["metadata"]["run_id"] == "run-789"
    assert saved_task["metadata"]["dataset_id"] == "dataset-789"
    assert saved_task["error"]["retryable"] is True


def test_terminal_tasks_are_not_executed(monkeypatch):
    tasks = [
        make_task("jooble-1", "jooble", status="completed"),
        make_task("naukri-1", "naukri", status="failed"),
        make_task("indeed-1", "indeed", status="blocked"),
    ]

    def unexpected_call(*args, **kwargs):
        pytest.fail("Terminal tasks should not be executed")

    monkeypatch.setattr(
        orchestrator.jooble_adapter,
        "execute_task",
        unexpected_call,
    )
    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "execute_task",
        unexpected_call,
    )
    monkeypatch.setattr(
        orchestrator.indeed_adapter,
        "execute_task",
        unexpected_call,
    )

    result = orchestrator.execute_discovery(
        {"tasks": tasks},
    )

    assert result["task_results"] == []
    assert result["summary"]["total_tasks"] == 3
    assert result["summary"]["completed_tasks"] == 1
    assert result["summary"]["failed_tasks"] == 2


def test_job_collection_deduplicates_without_losing_unidentified_jobs():
    tasks = [
        make_task(
            "task-1",
            "jooble",
            status="completed",
            records=[
                {
                    "title": "Python Developer",
                    "company": "Example Ltd",
                    "original_url": "https://example.com/job/1",
                },
                {
                    "title": "Python Developer",
                    "company": "Example Ltd",
                    "original_url": "https://example.com/job/1",
                },
                {
                    "title": "Data Engineer",
                    "company": "Another Ltd",
                    "location": "Delhi",
                },
                {
                    "title": "Data Engineer",
                    "company": "Another Ltd",
                    "location": "Delhi",
                },
                {},
                {},
            ],
        )
    ]

    jobs = orchestrator._collect_jobs(tasks)

    assert len(jobs) == 4
    assert sum(
        job.get("title") == "Python Developer"
        for job in jobs
    ) == 1
    assert sum(
        job.get("title") == "Data Engineer"
        for job in jobs
    ) == 1
    assert sum(not job for job in jobs) == 2


def test_job_collection_deduplicates_by_source_job_id():
    tasks = [
        make_task(
            "task-1",
            "naukri",
            status="completed",
            records=[
                {
                    "source_id": "naukri",
                    "source_job_id": "123",
                    "title": "Developer",
                },
                {
                    "source_id": "naukri",
                    "source_job_id": "123",
                    "title": "Developer - Updated",
                },
            ],
        )
    ]

    jobs = orchestrator._collect_jobs(tasks)

    assert len(jobs) == 1



def test_running_actor_is_collected_by_default(monkeypatch):
    task = make_task(
        "naukri-1",
        "naukri",
        status="running",
        metadata={
            "run_id": "run-123",
            "dataset_id": "dataset-123",
        },
    )

    calls = []

    def fake_collect_run(run_id, **kwargs):
        calls.append(run_id)

        return {
            "task_id": "naukri-1",
            "source_id": "naukri",
            "status": "completed",
            "records": [],
            "metadata": {},
        }

    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "collect_run",
        fake_collect_run,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]}
    )

    assert calls == ["run-123"]
    assert result["execution_state"]["tasks"][0]["status"] == "completed"


def test_running_actor_collection_can_be_disabled(monkeypatch):
    task = make_task(
        "naukri-1",
        "naukri",
        status="running",
        metadata={
            "run_id": "run-123",
            "dataset_id": "dataset-123",
        },
    )

    def unexpected_call(*args, **kwargs):
        pytest.fail("Actor collection should not be called")

    monkeypatch.setattr(
        orchestrator.naukri_adapter,
        "collect_run",
        unexpected_call,
    )

    result = orchestrator.execute_discovery(
        {"tasks": [task]},
        allow_apify_collection=False,
    )

    assert result["execution_state"]["tasks"][0]["status"] == "running"
    assert len(result["pending_tasks"]) == 1
