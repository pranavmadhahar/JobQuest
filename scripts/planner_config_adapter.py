"""Translate JobQuest YAML preferences into adaptive planner configuration.

This module handles configuration translation only. It does not plan
searches, execute providers, evaluate candidates, or manage run state.
"""

from __future__ import annotations

import hashlib
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

try:
    from . import indeed_adapter, jooble_adapter, naukri_adapter
except ImportError:
    from scripts import indeed_adapter, jooble_adapter, naukri_adapter


PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_PREFERENCES_PATH = (
    PROJECT_ROOT / "config" / "local" / "preferences.yaml"
)


# These are planner operating policy defaults, not candidate preferences.
# Keep them aligned with the reference policy schema. Sources are built
# separately from the wired adapters, not from config/examples/search-planner.json.
DEFAULT_DISCOVERY_POLICY = {
    "initial_coverage": {
        "search_all_enabled_role_families": True,
        "search_all_primary_terms": True,
        "search_all_configured_locations": True,
        "search_all_enabled_sources": True,
    },
    "adaptive_expansion": {
        "enabled": True,
        "expand_on_coverage_gap": True,
        "expand_on_low_relevant_job_yield": True,
        "use_alternative_terms": True,
        "accept_observation_suggested_terms": True,
        "continue_pagination_when_available": True,
    },
    "stopping_conditions": {
        "stop_when_coverage_is_adequate": True,
        "consider_marginal_yield": True,
        "stop_when_source_is_exhausted": True,
        "stop_when_resource_limit_is_reached": True,
    },
    "resource_policy": {
        "allow_unapproved_paid_usage": False,
        "respect_provider_quotas": True,
        "preserve_pending_tasks": True,
        "report_incomplete_coverage": True,
    },
}


def _require_mapping(value: Any, field: str) -> dict:
    """Validate that a configuration section is a mapping."""
    if not isinstance(value, dict):
        raise ValueError(f"'{field}' must be a YAML mapping")

    return value


def _normalise_string_list(value: Any, field: str) -> list[str]:
    """Validate, trim and deduplicate a list of strings."""
    if not isinstance(value, list):
        raise ValueError(f"'{field}' must be a list")

    result = []
    seen = set()

    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                f"Every entry in '{field}' must be a non-empty string"
            )

        normalised = item.strip()
        key = normalised.casefold()

        if key not in seen:
            seen.add(key)
            result.append(normalised)

    return result


def _role_family_id(role: str) -> str:
    """Generate a deterministic ID from a configured role title."""
    slug = re.sub(
        r"[^a-z0-9]+",
        "_",
        role.casefold(),
    ).strip("_")

    slug = (slug or "role")[:40]

    digest = hashlib.sha256(
        role.casefold().encode("utf-8")
    ).hexdigest()[:8]

    return f"{slug}_{digest}"


def _build_sources() -> list[dict]:
    """Build planner sources from the currently wired provider adapters."""
    adapters = (
        ("jooble", jooble_adapter),
        ("naukri", naukri_adapter),
        ("indeed", indeed_adapter),
    )

    sources = []

    for source_id, adapter in adapters:
        reported = adapter.get_capabilities()

        query_mode = reported.get("query_mode")
        location_mode = reported.get("location_mode")
        pagination = reported.get("pagination")

        if query_mode not in {"single", "multiple"}:
            raise ValueError(
                f"Invalid query_mode reported by '{source_id}'"
            )

        if location_mode not in {"single", "multiple"}:
            raise ValueError(
                f"Invalid location_mode reported by '{source_id}'"
            )

        if not isinstance(pagination, bool):
            raise ValueError(
                f"Invalid pagination capability reported by '{source_id}'"
            )

        capabilities = {
            "query_mode": query_mode,
            "location_mode": location_mode,
            "pagination": pagination,
        }

        limits = {}

        for key in (
            "max_queries_per_request",
            "max_locations_per_request",
        ):
            value = reported.get(key)

            if value is not None:
                if (
                    not isinstance(value, int)
                    or isinstance(value, bool)
                    or value < 1
                ):
                    raise ValueError(
                        f"Invalid {key} reported by '{source_id}'"
                    )

                limits[key] = value

        sources.append({
            "id": source_id,
            "enabled": True,
            "capabilities": capabilities,
            "limits": limits,
        })

    return sources


def build_planner_config(preferences: dict) -> dict:
    """Translate parsed YAML preferences into planner configuration."""
    preferences = _require_mapping(
        preferences,
        "preferences",
    )

    schema_version = preferences.get("schema_version", 1)

    if type(schema_version) is not int or schema_version != 1:
        raise ValueError(
            "Unsupported preferences schema_version; expected 1"
        )

    job_search = _require_mapping(
        preferences.get("job_search"),
        "job_search",
    )

    discovery = _require_mapping(
        preferences.get("discovery"),
        "discovery",
    )

    configured_search = _require_mapping(
        discovery.get("configured_search"),
        "discovery.configured_search",
    )

    enabled = configured_search.get("enabled")

    if not isinstance(enabled, bool):
        raise ValueError(
            "'discovery.configured_search.enabled' must be a boolean"
        )

    if not enabled:
        raise ValueError(
            "Configured search is disabled in preferences.yaml"
        )

    roles = _normalise_string_list(
        job_search.get("target_roles"),
        "job_search.target_roles",
    )

    if not roles:
        raise ValueError(
            "Configure at least one role in "
            "'job_search.target_roles'"
        )

    locations_config = _require_mapping(
        job_search.get("locations"),
        "job_search.locations",
    )

    locations = _normalise_string_list(
        locations_config.get("preferred"),
        "job_search.locations.preferred",
    )

    if not locations:
        raise ValueError(
            "Configure at least one location in "
            "'job_search.locations.preferred'"
        )

    # Each configured role becomes its own role family.
    # No additional titles or alternative terms are inferred.
    role_families = [
        {
            "id": _role_family_id(role),
            "enabled": True,
            "search_terms": [role],
            "alternative_terms": [],
            "locations": locations.copy(),
        }
        for role in roles
    ]

    return {
        "role_families": role_families,
        "sources": _build_sources(),
        "discovery_policy": deepcopy(DEFAULT_DISCOVERY_POLICY),
    }


def load_planner_config(
    preferences_path: str | Path = DEFAULT_PREFERENCES_PATH,
) -> dict:
    """Load local YAML preferences and return planner-compatible config."""
    path = Path(preferences_path)

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(
            f"Unable to read JobQuest preferences file: {path}"
        ) from exc

    try:
        preferences = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ValueError(
            f"JobQuest preferences file contains invalid YAML: {path}"
        ) from exc

    return build_planner_config(preferences)
