import copy
import json

from pathlib import Path

import pytest

from scripts.adaptive_search_planner import (
    _load_execution_state,
    build_expansion_plan,
    build_initial_plan,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config/examples/search-planner.json"


def load_config(*, enable_adzuna=False):
    payload = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )
    config = payload["config"]

    if enable_adzuna:
        for source in config["sources"]:
            if source["id"] == "adzuna":
                source["enabled"] = True
                break

    return config


def test_initial_plan_covers_all_enabled_sources_and_families():
    config = load_config()
    plan = build_initial_plan(config)

    assert plan["plan_type"] == "initial"
    assert plan["task_summary"]["total"] == 18
    assert plan["task_summary"]["planned"] == 18

    sources = {
        task["source_id"]
        for task in plan["tasks"]
    }

    families = {
        task["role_family_id"]
        for task in plan["tasks"]
    }

    assert sources == {
        "jooble",
        "naukri",
        "indeed",
    }

    assert families == {
        "business_development",
        "operations",
    }


def test_initial_plan_covers_every_primary_search_term():
    config = load_config(enable_adzuna=True)
    plan = build_initial_plan(config)

    for family in config["role_families"]:
        expected_terms = set(family["search_terms"])

        for source in config["sources"]:
            if not source["enabled"]:
                continue

            actual_terms = {
                term
                for task in plan["tasks"]
                if (
                    task["source_id"] == source["id"]
                    and task["role_family_id"] == family["id"]
                )
                for term in task["queries"]
            }

            assert actual_terms == expected_terms


def test_initial_plan_covers_every_configured_location():
    config = load_config(enable_adzuna=True)
    plan = build_initial_plan(config)

    for family in config["role_families"]:
        expected_locations = set(family["locations"])

        for source in config["sources"]:
            if not source["enabled"]:
                continue

            actual_locations = {
                location
                for task in plan["tasks"]
                if (
                    task["source_id"] == source["id"]
                    and task["role_family_id"] == family["id"]
                )
                for location in task["locations"]
            }

            assert actual_locations == expected_locations


def test_source_specific_batching_is_respected():
    config = load_config(enable_adzuna=True)
    plan = build_initial_plan(config)

    for task in plan["tasks"]:
        source_id = task["source_id"]

        if source_id in {"jooble", "adzuna"}:
            assert len(task["queries"]) == 1

        if source_id in {"jooble", "adzuna"}:
            assert len(task["locations"]) == 1

        if source_id == "naukri":
            assert len(task["queries"]) == 3
            assert len(task["locations"]) == 2

        if source_id == "indeed":
            assert len(task["queries"]) == 3
            assert len(task["locations"]) == 1


def test_disabled_source_is_not_planned():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["sources"][0]["enabled"] = False

    plan = build_initial_plan(config)

    assert "jooble" not in {
        task["source_id"]
        for task in plan["tasks"]
    }


def test_adzuna_is_disabled_by_default():
    config = load_config()

    adzuna = next(
        source
        for source in config["sources"]
        if source["id"] == "adzuna"
    )

    assert adzuna["enabled"] is False

    plan = build_initial_plan(config)

    assert "adzuna" not in {
        task["source_id"]
        for task in plan["tasks"]
    }


def test_disabled_role_family_is_not_planned():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["role_families"][0]["enabled"] = False

    plan = build_initial_plan(config)

    assert "business_development" not in {
        task["role_family_id"]
        for task in plan["tasks"]
    }


def test_task_ids_are_stable():
    config = load_config(enable_adzuna=True)

    first = build_initial_plan(config)
    second = build_initial_plan(config)

    first_ids = {
        task["task_id"]
        for task in first["tasks"]
    }

    second_ids = {
        task["task_id"]
        for task in second["tasks"]
    }

    assert first_ids == second_ids


def test_new_tasks_start_as_planned():
    config = load_config(enable_adzuna=True)
    plan = build_initial_plan(config)

    assert all(
        task["status"] == "planned"
        for task in plan["tasks"]
    )


def test_initial_plan_does_not_claim_discovery_coverage():
    config = load_config(enable_adzuna=True)
    plan = build_initial_plan(config)

    for item in plan["coverage"]:
        assert item["execution_status"] == "not_started"


def test_coverage_gap_proposes_alternative_terms():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    search_tasks = [
        task
        for task in plan["tasks"]
        if task["action"] == "search"
    ]

    proposed_terms = {
        term
        for task in search_tasks
        for term in task["queries"]
    }

    assert proposed_terms == {
        "Key Account Manager",
        "Enterprise Partnerships",
        "Commercial Manager",
    }


def test_low_yield_can_trigger_expansion_independently():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": False,
        "low_relevant_job_yield": True,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert any(
        task["action"] == "search"
        for task in plan["tasks"]
    )


def test_master_switch_disables_all_expansion():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"]["enabled"] = False

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": True,
        "next_page_token": "page-2",
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert plan["tasks"] == []
    assert plan["task_summary"]["total"] == 0


def test_coverage_expansion_can_be_disabled_independently():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"][
        "expand_on_coverage_gap"
    ] = False

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert not any(
        task["action"] == "search"
        for task in plan["tasks"]
    )


def test_low_yield_expansion_can_be_disabled_independently():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"][
        "expand_on_low_relevant_job_yield"
    ] = False

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": False,
        "low_relevant_job_yield": True,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert not any(
        task["action"] == "search"
        for task in plan["tasks"]
    )


def test_alternative_terms_can_be_disabled():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"][
        "use_alternative_terms"
    ] = False

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    terms = {
        term
        for task in plan["tasks"]
        if task["action"] == "search"
        for term in task["queries"]
    }

    assert "Key Account Manager" not in terms


def test_observation_suggested_terms_can_be_disabled():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"][
        "accept_observation_suggested_terms"
    ] = False

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [
            "Commercial Partnerships Lead",
        ],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    terms = {
        term
        for task in plan["tasks"]
        if task["action"] == "search"
        for term in task["queries"]
    }

    assert "Commercial Partnerships Lead" not in terms


def test_searched_terms_are_not_repeated():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
            "Key Account Manager",
            "Enterprise Partnerships",
            "Commercial Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert [
        task
        for task in plan["tasks"]
        if task["action"] == "search"
    ] == []


def test_suggested_terms_are_used_when_enabled():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": False,
        "low_relevant_job_yield": True,
        "suggested_terms": [
            "Commercial Partnerships Lead",
        ],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    terms = {
        term
        for task in plan["tasks"]
        if task["action"] == "search"
        for term in task["queries"]
    }

    assert "Commercial Partnerships Lead" in terms


def test_pagination_continues_when_supported():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": False,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": True,
        "next_page_token": "page-2",
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    continuation_tasks = [
        task
        for task in plan["tasks"]
        if task["action"] == "continue"
    ]

    assert len(continuation_tasks) == 1
    assert continuation_tasks[0]["page_token"] == "page-2"


def test_pagination_is_not_created_for_unsupported_source():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    jooble = next(
        source
        for source in config["sources"]
        if source["id"] == "jooble"
    )

    jooble["capabilities"]["pagination"] = False

    observation = {
        "source_id": "jooble",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": False,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": True,
        "next_page_token": "page-2",
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert not any(
        task["action"] == "continue"
        for task in plan["tasks"]
    )


def test_pagination_can_be_disabled_independently():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"][
        "continue_pagination_when_available"
    ] = False

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": False,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": True,
        "next_page_token": "page-2",
    }

    plan = build_expansion_plan(
        config,
        [observation],
    )

    assert not any(
        task["action"] == "continue"
        for task in plan["tasks"]
    )


def test_duplicate_expansion_proposals_are_removed():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "searched_terms": [
            "Business Development Manager",
        ],
        "searched_locations": ["Delhi NCR"],
        "coverage_gap": True,
        "low_relevant_job_yield": False,
        "suggested_terms": [],
        "has_more": False,
    }

    plan = build_expansion_plan(
        config,
        [observation, observation.copy()],
    )

    task_ids = [
        task["task_id"]
        for task in plan["tasks"]
    ]

    assert len(task_ids) == len(set(task_ids))


def test_unknown_source_is_rejected():
    config = load_config()

    observation = {
        "source_id": "unknown_source",
        "role_family_id": "business_development",
    }

    with pytest.raises(ValueError):
        build_expansion_plan(config, [observation])


def test_unknown_role_family_is_rejected():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "unknown_family",
    }

    with pytest.raises(ValueError):
        build_expansion_plan(config, [observation])


def test_invalid_observation_flag_is_rejected():
    config = load_config(enable_adzuna=True)

    observation = {
        "source_id": "adzuna",
        "role_family_id": "business_development",
        "coverage_gap": "yes",
    }

    with pytest.raises(ValueError):
        build_expansion_plan(config, [observation])


def test_non_list_observations_are_rejected():
    config = load_config()

    with pytest.raises(ValueError):
        build_expansion_plan(config, {})


def test_completed_task_state_is_preserved():
    config = load_config()

    initial = build_initial_plan(config)
    completed_task = initial["tasks"][0]

    known_tasks = {
        completed_task["task_id"]: {
            **completed_task,
            "status": "completed",
        }
    }

    next_plan = build_initial_plan(
        config,
        known_tasks=known_tasks,
    )

    matching = next(
        task
        for task in next_plan["tasks"]
        if task["task_id"] == completed_task["task_id"]
    )

    assert matching["status"] == "completed"


def test_previous_tasks_remain_in_execution_state():
    config = load_config(enable_adzuna=True)

    initial = build_initial_plan(config)
    previous_task = initial["tasks"][0]

    known_tasks = {
        previous_task["task_id"]: {
            **previous_task,
            "status": "completed",
        }
    }

    expansion = build_expansion_plan(
        config,
        [],
        known_tasks=known_tasks,
    )

    assert previous_task["task_id"] in {
        task["task_id"]
        for task in expansion["execution_state"]["tasks"]
    }


def test_failed_and_blocked_states_are_preserved():
    config = load_config(enable_adzuna=True)

    initial = build_initial_plan(config)
    known_tasks = {}

    for task, status in zip(
        initial["tasks"][:2],
        ["failed", "blocked"],
    ):
        known_tasks[task["task_id"]] = {
            **task,
            "status": status,
        }

    plan = build_initial_plan(
        config,
        known_tasks=known_tasks,
    )

    statuses = {
        task["task_id"]: task["status"]
        for task in plan["tasks"]
    }

    for task_id, record in known_tasks.items():
        assert statuses[task_id] == record["status"]


def test_invalid_execution_state_status_is_rejected():
    with pytest.raises(ValueError):
        _load_execution_state({
            "execution_state": {
                "tasks": [
                    {
                        "task_id": "task-1",
                        "status": "unknown",
                    }
                ]
            }
        })


def test_duplicate_execution_state_ids_are_rejected():
    with pytest.raises(ValueError):
        _load_execution_state({
            "execution_state": {
                "tasks": [
                    {
                        "task_id": "task-1",
                        "status": "planned",
                    },
                    {
                        "task_id": "task-1",
                        "status": "completed",
                    },
                ]
            }
        })


def test_missing_discovery_policy_is_rejected():
    config = load_config()
    config = copy.deepcopy(config)

    del config["discovery_policy"]

    with pytest.raises(ValueError):
        build_initial_plan(config)


def test_missing_policy_setting_is_rejected():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    del config["discovery_policy"]["adaptive_expansion"]["enabled"]

    with pytest.raises(ValueError):
        build_initial_plan(config)


def test_unexpected_policy_setting_is_rejected():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"]["unexpected"] = True

    with pytest.raises(ValueError):
        build_initial_plan(config)


def test_non_boolean_policy_setting_is_rejected():
    config = load_config(enable_adzuna=True)
    config = copy.deepcopy(config)

    config["discovery_policy"]["adaptive_expansion"]["enabled"] = "true"

    with pytest.raises(ValueError):
        build_initial_plan(config)
