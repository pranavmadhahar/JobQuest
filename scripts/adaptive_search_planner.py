#!/usr/bin/env python3
"""Build adaptive JobQuest search plans.

This module plans searches only. It does not call job sources, evaluate jobs,
or decide whether a job is suitable for a candidate.

Input: JSON from a file or stdin
Output: JSON search plan on stdout
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys

from itertools import product
from pathlib import Path
from typing import Any


TASK_STATUSES = {
    "planned",
    "running",
    "completed",
    "failed",
    "blocked",
}


def _require_list(value: Any, field: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"'{field}' must be a list")
    return value


def _require_dict(value: Any, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"'{field}' must be an object")
    return value


def _chunks(items: list, size: int | None) -> list[list]:
    """Split items only when a source-specific batch limit is configured."""

    if not items:
        return [[]]

    if size is None:
        return [items]

    if (
        not isinstance(size, int)
        or isinstance(size, bool)
        or size < 1
    ):
        raise ValueError("Batch limits must be positive integers")

    return [
        items[i:i + size]
        for i in range(0, len(items), size)
    ]


def _stable_id(data: dict) -> str:
    """Create a deterministic ID for an otherwise identical search task."""

    encoded = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    return hashlib.sha256(encoded).hexdigest()[:16]


def _load_execution_state(payload: dict) -> dict[str, dict]:
    """Load previously recorded tasks, indexed by their stable IDs."""

    state = _require_dict(
        payload.get("execution_state", {}),
        "execution_state",
    )

    records = _require_list(
        state.get("tasks", []),
        "execution_state.tasks",
    )

    known = {}

    for record in records:
        record = _require_dict(record, "execution_state task")

        task_id = record.get("task_id")
        status = record.get("status")

        if not isinstance(task_id, str) or not task_id:
            raise ValueError(
                "Execution-state task needs a task_id"
            )

        if (
            not isinstance(status, str)
            or status not in TASK_STATUSES
        ):
            raise ValueError(
                f"Invalid status '{status}' for task '{task_id}'"
            )

        if task_id in known:
            raise ValueError(
                f"Duplicate task ID in execution state: {task_id}"
            )

        known[task_id] = record

    return known


def _merge_execution_state(
    proposed_tasks: list[dict],
    known_tasks: dict[str, dict],
) -> list[dict]:
    """Merge proposed work with previous execution records.

    Existing status always wins. New tasks start as planned.
    Previous tasks remain in the returned state even if they are not
    proposed again in this planning cycle.
    """

    merged = dict(known_tasks)

    for proposed in proposed_tasks:
        task_id = proposed["task_id"]

        if task_id not in merged:
            merged[task_id] = {
                **proposed,
                "status": "planned",
            }

    return list(merged.values())


def _build_task_summary(tasks: list[dict]) -> dict:
    """Summarize actual execution state, not just planned work."""

    counts = {
        "planned": 0,
        "running": 0,
        "completed": 0,
        "failed": 0,
        "blocked": 0,
    }

    for task in tasks:
        status = task["status"]
        counts[status] += 1

    counts["total"] = len(tasks)
    counts["dispatchable"] = counts["planned"]
    counts["needs_retry_review"] = counts["failed"]
    counts["requires_intervention"] = counts["blocked"]

    return counts


def _build_coverage(
    tasks: list[dict],
    families: list[dict],
) -> list[dict]:
    """Report task execution state separately for each role family."""

    coverage = []

    for family in families:
        family_tasks = [
            task
            for task in tasks
            if task.get("role_family_id") == family["id"]
        ]

        counts = _build_task_summary(family_tasks)
        total = counts["total"]

        if total == 0:
            execution_status = "not_planned"
        elif counts["completed"] == total:
            execution_status = "all_completed"
        elif counts["blocked"] == total:
            execution_status = "all_blocked"
        elif counts["running"] > 0 or counts["completed"] > 0:
            execution_status = "in_progress"
        elif counts["failed"] > 0 or counts["blocked"] > 0:
            execution_status = "needs_attention"
        else:
            execution_status = "not_started"

        coverage.append({
            "role_family_id": family["id"],
            "execution_status": execution_status,
            "planned_task_count": counts["planned"],
            "running_task_count": counts["running"],
            "completed_task_count": counts["completed"],
            "failed_task_count": counts["failed"],
            "blocked_task_count": counts["blocked"],
            "total_task_count": total,
        })

    return coverage


def _enabled_sources(config: dict) -> list[dict]:
    sources = _require_list(config.get("sources"), "sources")

    enabled = []
    seen_ids = set()

    for source in sources:
        source = _require_dict(source, "source")

        if not source.get("enabled", True):
            continue

        source_id = source.get("id")

        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError(
                "Every enabled source needs a non-empty string 'id'"
            )

        source_id = source_id.strip()

        if source_id in seen_ids:
            raise ValueError(f"Duplicate source id: {source_id}")

        seen_ids.add(source_id)

        enabled.append({
            **source,
            "id": source_id,
        })

    return enabled


def _role_families(config: dict) -> list[dict]:
    families = _require_list(
        config.get("role_families"),
        "role_families",
    )

    enabled = []
    seen_ids = set()

    for family in families:
        family = _require_dict(family, "role_family")

        if family.get("enabled", True) is False:
            continue

        family_id = family.get("id")

        if not isinstance(family_id, str) or not family_id.strip():
            raise ValueError(
                "Every role family needs a non-empty 'id'"
            )

        if family_id in seen_ids:
            raise ValueError(
                f"Duplicate role family id: {family_id}"
            )

        seen_ids.add(family_id)

        terms = _require_list(
            family.get("search_terms", []),
            f"role_families.{family_id}.search_terms",
        )

        locations = _require_list(
            family.get("locations", []),
            f"role_families.{family_id}.locations",
        )

        terms = list(dict.fromkeys(
            term.strip()
            for term in terms
            if isinstance(term, str) and term.strip()
        ))

        locations = list(dict.fromkeys(
            location.strip()
            for location in locations
            if isinstance(location, str) and location.strip()
        ))

        if not terms:
            raise ValueError(
                f"Role family '{family_id}' has no usable search terms"
            )

        enabled.append({
            **family,
            "id": family_id,
            "search_terms": terms,
            "locations": locations,
        })

    return enabled


def _discovery_policy(config: dict) -> dict:
    """Validate and return the discovery policy configuration."""

    policy = _require_dict(
        config.get("discovery_policy"),
        "discovery_policy",
    )

    required_sections = {
        "initial_coverage": {
            "search_all_enabled_role_families",
            "search_all_primary_terms",
            "search_all_configured_locations",
            "search_all_enabled_sources",
        },
        "adaptive_expansion": {
            "enabled",
            "expand_on_coverage_gap",
            "expand_on_low_relevant_job_yield",
            "use_alternative_terms",
            "accept_observation_suggested_terms",
            "continue_pagination_when_available",
        },
        "stopping_conditions": {
            "stop_when_coverage_is_adequate",
            "consider_marginal_yield",
            "stop_when_source_is_exhausted",
            "stop_when_resource_limit_is_reached",
        },
        "resource_policy": {
            "allow_unapproved_paid_usage",
            "respect_provider_quotas",
            "preserve_pending_tasks",
            "report_incomplete_coverage",
        },
    }

    validated = {}

    for section_name, expected_keys in required_sections.items():
        section = _require_dict(
            policy.get(section_name),
            f"discovery_policy.{section_name}",
        )

        missing = expected_keys - section.keys()
        unexpected = section.keys() - expected_keys

        if missing:
            raise ValueError(
                f"Missing settings in discovery_policy."
                f"{section_name}: {sorted(missing)}"
            )

        if unexpected:
            raise ValueError(
                f"Unexpected settings in discovery_policy."
                f"{section_name}: {sorted(unexpected)}"
            )

        for key, value in section.items():
            if not isinstance(value, bool):
                raise ValueError(
                    f"discovery_policy.{section_name}.{key} "
                    "must be a boolean"
                )

        validated[section_name] = section

    return validated


def _make_tasks(
    source: dict,
    family: dict,
    queries: list[str],
    locations: list[str],
    *,
    action: str = "search",
    page_token: Any = None,
) -> list[dict]:
    """Build source-compatible tasks using declared batching capabilities."""

    capabilities = _require_dict(
        source.get("capabilities", {}),
        f"sources.{source['id']}.capabilities",
    )

    limits = _require_dict(
        source.get("limits", {}),
        f"sources.{source['id']}.limits",
    )

    query_mode = capabilities.get("query_mode", "multiple")
    location_mode = capabilities.get("location_mode", "multiple")

    if query_mode not in {"single", "multiple"}:
        raise ValueError(
            f"Invalid query_mode for source '{source['id']}'"
        )

    if location_mode not in {"single", "multiple"}:
        raise ValueError(
            f"Invalid location_mode for source '{source['id']}'"
        )

    query_limit = limits.get("max_queries_per_request")
    location_limit = limits.get("max_locations_per_request")

    if query_mode == "single":
        query_limit = 1

    if location_mode == "single":
        location_limit = 1

    query_batches = _chunks(queries, query_limit)
    location_batches = _chunks(locations, location_limit)

    tasks = []

    for query_batch, location_batch in product(
        query_batches,
        location_batches,
    ):
        task = {
            "source_id": source["id"],
            "role_family_id": family["id"],
            "action": action,
            "queries": query_batch,
            "locations": location_batch,
        }

        if page_token is not None:
            task["page_token"] = page_token

        task["task_id"] = _stable_id(task)
        tasks.append(task)

    return tasks


def build_initial_plan(
    config: dict,
    known_tasks: dict | None = None,
) -> dict:
    """Plan initial searches and preserve previous execution state."""

    _discovery_policy(config)

    sources = _enabled_sources(config)
    families = _role_families(config)
    known_tasks = known_tasks or {}

    proposed_tasks = []

    for family in families:
        for source in sources:
            proposed_tasks.extend(
                _make_tasks(
                    source,
                    family,
                    family["search_terms"],
                    family["locations"],
                )
            )

    tasks = _merge_execution_state(
        proposed_tasks,
        known_tasks,
    )

    return {
        "plan_type": "initial",
        "tasks": tasks,
        "task_summary": _build_task_summary(tasks),
        "coverage": _build_coverage(tasks, families),
        "execution_state": {
            "tasks": tasks,
        },
    }


def build_expansion_plan(
    config: dict,
    observations: list,
    known_tasks: dict | None = None,
) -> dict:
    """Plan policy-driven follow-up searches while preserving task states."""

    policy = _discovery_policy(config)
    expansion_policy = policy["adaptive_expansion"]

    sources = {
        source["id"]: source
        for source in _enabled_sources(config)
    }

    families = {
        family["id"]: family
        for family in _role_families(config)
    }

    known_tasks = known_tasks or {}

    observations = _require_list(
        observations,
        "observations",
    )

    proposed_tasks = []
    observation_summary = []

    def observation_flag(observation, name):
        value = observation.get(name, False)

        if not isinstance(value, bool):
            raise ValueError(
                f"observation.{name} must be a boolean"
            )

        return value

    for observation in observations:
        observation = _require_dict(
            observation,
            "observation",
        )

        source_id = observation.get("source_id")
        family_id = observation.get("role_family_id")

        if source_id not in sources:
            raise ValueError(
                f"Observation refers to unknown or disabled source: "
                f"{source_id}"
            )

        if family_id not in families:
            raise ValueError(
                f"Observation refers to unknown or disabled role family: "
                f"{family_id}"
            )

        source = sources[source_id]
        family = families[family_id]
        proposed = []

        capabilities = _require_dict(
            source.get("capabilities", {}),
            f"sources.{source_id}.capabilities",
        )

        coverage_gap = observation_flag(
            observation,
            "coverage_gap",
        )

        low_yield = observation_flag(
            observation,
            "low_relevant_job_yield",
        )

        has_more = observation_flag(
            observation,
            "has_more",
        )

        searched_terms = _require_list(
            observation.get(
                "searched_terms",
                family["search_terms"],
            ),
            "observation.searched_terms",
        )

        searched_locations = _require_list(
            observation.get(
                "searched_locations",
                family["locations"],
            ),
            "observation.searched_locations",
        )

        if (
            expansion_policy["enabled"]
            and expansion_policy["continue_pagination_when_available"]
            and capabilities.get("pagination", False)
            and has_more
            and observation.get("next_page_token") is not None
        ):
            proposed.extend(
                _make_tasks(
                    source,
                    family,
                    searched_terms,
                    searched_locations,
                    action="continue",
                    page_token=observation["next_page_token"],
                )
            )

        expand_for_coverage = (
            expansion_policy["enabled"]
            and expansion_policy["expand_on_coverage_gap"]
            and coverage_gap
        )

        expand_for_yield = (
            expansion_policy["enabled"]
            and expansion_policy["expand_on_low_relevant_job_yield"]
            and low_yield
        )

        if expand_for_coverage or expand_for_yield:
            alternatives = []

            if expansion_policy["use_alternative_terms"]:
                alternatives.extend(
                    _require_list(
                        family.get("alternative_terms", []),
                        f"{family_id}.alternative_terms",
                    )
                )

            if expansion_policy["accept_observation_suggested_terms"]:
                alternatives.extend(
                    _require_list(
                        observation.get("suggested_terms", []),
                        "observation.suggested_terms",
                    )
                )

            searched = {
                term.strip()
                for term in searched_terms
                if isinstance(term, str) and term.strip()
            }

            alternatives = list(dict.fromkeys(
                term.strip()
                for term in alternatives
                if (
                    isinstance(term, str)
                    and term.strip()
                    and term.strip() not in searched
                )
            ))

            if alternatives:
                proposed.extend(
                    _make_tasks(
                        source,
                        family,
                        alternatives,
                        searched_locations,
                    )
                )

        proposed_tasks.extend(proposed)

        observation_summary.append({
            "source_id": source_id,
            "role_family_id": family_id,
            "coverage_gap": coverage_gap,
            "low_relevant_job_yield": low_yield,
            "has_more": has_more,
            "metrics": observation.get("metrics", {}),
            "proposed_task_count": len(proposed),
        })

    unique_proposals = {
        task["task_id"]: task
        for task in proposed_tasks
    }

    tasks = _merge_execution_state(
        list(unique_proposals.values()),
        known_tasks,
    )

    return {
        "plan_type": "expansion",
        "tasks": tasks,
        "task_summary": _build_task_summary(tasks),
        "coverage": _build_coverage(
            tasks,
            list(families.values()),
        ),
        "observations": observation_summary,
        "execution_state": {
            "tasks": tasks,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a JobQuest adaptive search plan"
    )

    parser.add_argument(
        "operation",
        choices=("initial", "expand"),
        help="Create an initial plan or an expansion plan",
    )

    parser.add_argument(
        "--input",
        type=Path,
        help="JSON input file; reads stdin when omitted",
    )

    args = parser.parse_args()

    try:
        raw = (
            args.input.read_text(encoding="utf-8")
            if args.input
            else sys.stdin.read()
        )

        payload = json.loads(raw)
        payload = _require_dict(payload, "input")

        config = _require_dict(
            payload.get("config"),
            "config",
        )

        known_tasks = _load_execution_state(payload)

        if args.operation == "initial":
            result = build_initial_plan(
                config,
                known_tasks=known_tasks,
            )

        else:
            observations = _require_list(
                payload.get("observations", []),
                "observations",
            )

            result = build_expansion_plan(
                config,
                observations,
                known_tasks=known_tasks,
            )

        print(json.dumps(result, indent=2))
        return 0

    except (ValueError, OSError) as exc:
        print(
            json.dumps({"error": str(exc)}, indent=2),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
