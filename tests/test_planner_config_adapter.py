from __future__ import annotations

import yaml
import pytest

from scripts import planner_config_adapter as adapter


def make_preferences(
    *,
    roles=None,
    locations=None,
    configured_search_enabled=True,
):
    """Build synthetic preferences without using private user config."""
    return {
        "schema_version": 1,
        "job_search": {
            "target_roles": (
                ["Role A", "Role B"] if roles is None else roles
            ),
            "locations": {
                "preferred": (
                    ["Location X", "Location Y"]
                    if locations is None
                    else locations
                ),
            },
        },
        "discovery": {
            "configured_search": {
                "enabled": configured_search_enabled,
            },
        },
    }


def test_builds_one_role_family_per_configured_role():
    preferences = make_preferences(
        roles=["Role A", "Role B"],
    )

    config = adapter.build_planner_config(preferences)

    families = config["role_families"]

    assert len(families) == 2
    assert [family["search_terms"] for family in families] == [
        ["Role A"],
        ["Role B"],
    ]


def test_preserves_configured_locations_for_each_role():
    preferences = make_preferences(
        roles=["Role A", "Role B"],
        locations=["Location X", "Location Y"],
    )

    config = adapter.build_planner_config(preferences)

    for family in config["role_families"]:
        assert family["locations"] == [
            "Location X",
            "Location Y",
        ]


def test_does_not_invent_alternative_terms():
    preferences = make_preferences(
        roles=["Role A"],
    )

    config = adapter.build_planner_config(preferences)

    assert config["role_families"][0]["alternative_terms"] == []


def test_does_not_inject_default_roles_or_locations():
    preferences = make_preferences(
        roles=["My Configured Role"],
        locations=["My Configured Location"],
    )

    config = adapter.build_planner_config(preferences)

    assert config["role_families"][0]["search_terms"] == [
        "My Configured Role"
    ]
    assert config["role_families"][0]["locations"] == [
        "My Configured Location"
    ]


def test_rejects_empty_target_roles():
    preferences = make_preferences(roles=[])

    with pytest.raises(
        ValueError,
        match="job_search.target_roles",
    ):
        adapter.build_planner_config(preferences)


def test_rejects_empty_preferred_locations():
    preferences = make_preferences(locations=[])

    with pytest.raises(
        ValueError,
        match="job_search.locations.preferred",
    ):
        adapter.build_planner_config(preferences)


def test_rejects_disabled_configured_search():
    preferences = make_preferences(
        configured_search_enabled=False,
    )

    with pytest.raises(
        ValueError,
        match="Configured search is disabled",
    ):
        adapter.build_planner_config(preferences)


def test_rejects_non_boolean_configured_search_flag():
    preferences = make_preferences()
    preferences["discovery"]["configured_search"]["enabled"] = "true"

    with pytest.raises(
        ValueError,
        match="must be a boolean",
    ):
        adapter.build_planner_config(preferences)


def test_rejects_unsupported_schema_version():
    preferences = make_preferences()
    preferences["schema_version"] = 2

    with pytest.raises(
        ValueError,
        match="schema_version",
    ):
        adapter.build_planner_config(preferences)


def test_rejects_non_mapping_preferences():
    with pytest.raises(
        ValueError,
        match="preferences",
    ):
        adapter.build_planner_config([])


def test_rejects_non_string_role_entries():
    preferences = make_preferences(
        roles=["Role A", 123],
    )

    with pytest.raises(
        ValueError,
        match="target_roles",
    ):
        adapter.build_planner_config(preferences)


def test_rejects_blank_location_entries():
    preferences = make_preferences(
        locations=["Location X", "   "],
    )

    with pytest.raises(
        ValueError,
        match="locations.preferred",
    ):
        adapter.build_planner_config(preferences)


def test_deduplicates_roles_and_locations_case_insensitively():
    preferences = make_preferences(
        roles=[
            "Role A",
            " role a ",
            "Role B",
        ],
        locations=[
            "Location X",
            " location x ",
            "Location Y",
        ],
    )

    config = adapter.build_planner_config(preferences)

    assert [
        family["search_terms"][0]
        for family in config["role_families"]
    ] == ["Role A", "Role B"]

    for family in config["role_families"]:
        assert family["locations"] == [
            "Location X",
            "Location Y",
        ]


def test_role_family_ids_are_deterministic():
    preferences = make_preferences(
        roles=["Role A", "Role B"],
    )

    first = adapter.build_planner_config(preferences)
    second = adapter.build_planner_config(preferences)

    first_ids = [
        family["id"]
        for family in first["role_families"]
    ]
    second_ids = [
        family["id"]
        for family in second["role_families"]
    ]

    assert first_ids == second_ids


def test_role_family_ids_are_unique_for_distinct_titles():
    preferences = make_preferences(
        roles=["Role-A", "Role A"],
    )

    config = adapter.build_planner_config(preferences)

    ids = [
        family["id"]
        for family in config["role_families"]
    ]

    assert len(ids) == len(set(ids))


def test_sources_are_derived_from_wired_adapter_capabilities():
    config = adapter.build_planner_config(make_preferences())

    expected_adapters = {
        "jooble": adapter.jooble_adapter,
        "naukri": adapter.naukri_adapter,
        "indeed": adapter.indeed_adapter,
    }

    sources = {
        source["id"]: source
        for source in config["sources"]
    }

    assert set(sources) == set(expected_adapters)

    for source_id, provider_adapter in expected_adapters.items():
        reported = provider_adapter.get_capabilities()
        source = sources[source_id]

        assert source["enabled"] is True

        assert source["capabilities"] == {
            "query_mode": reported["query_mode"],
            "location_mode": reported["location_mode"],
            "pagination": reported["pagination"],
        }

        expected_limits = {
            key: reported[key]
            for key in (
                "max_queries_per_request",
                "max_locations_per_request",
            )
            if reported.get(key) is not None
        }

        assert source["limits"] == expected_limits


def test_discovery_policy_is_independent_of_preferences():
    preferences = make_preferences()

    first = adapter.build_planner_config(preferences)
    second = adapter.build_planner_config(preferences)

    assert first["discovery_policy"] == (
        adapter.DEFAULT_DISCOVERY_POLICY
    )

    assert second["discovery_policy"] == (
        adapter.DEFAULT_DISCOVERY_POLICY
    )

    # Returned configuration must not expose mutable shared defaults.
    first["discovery_policy"]["resource_policy"][
        "allow_unapproved_paid_usage"
    ] = True

    assert (
        adapter.DEFAULT_DISCOVERY_POLICY["resource_policy"][
            "allow_unapproved_paid_usage"
        ]
        is False
    )


def test_does_not_mutate_input_preferences():
    preferences = make_preferences()
    original = {
        "schema_version": preferences["schema_version"],
        "job_search": {
            "target_roles": preferences["job_search"]["target_roles"][:],
            "locations": {
                "preferred": preferences["job_search"]["locations"][
                    "preferred"
                ][:]
            },
        },
        "discovery": {
            "configured_search": {
                "enabled": preferences["discovery"][
                    "configured_search"
                ]["enabled"],
            },
        },
    }

    adapter.build_planner_config(preferences)

    assert preferences == original


def test_loads_preferences_from_yaml_file(tmp_path):
    preferences = make_preferences(
        roles=["Role A"],
        locations=["Location X"],
    )

    path = tmp_path / "preferences.yaml"
    path.write_text(
        yaml.safe_dump(preferences),
        encoding="utf-8",
    )

    config = adapter.load_planner_config(path)

    assert config["role_families"][0]["search_terms"] == [
        "Role A"
    ]


def test_rejects_missing_yaml_file(tmp_path):
    path = tmp_path / "missing.yaml"

    with pytest.raises(
        ValueError,
        match="Unable to read JobQuest preferences file",
    ):
        adapter.load_planner_config(path)


def test_rejects_malformed_yaml_file(tmp_path):
    path = tmp_path / "preferences.yaml"
    path.write_text(
        "job_search:\n  target_roles: [Role A\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="invalid YAML",
    ):
        adapter.load_planner_config(path)


def test_rejects_empty_yaml_file(tmp_path):
    path = tmp_path / "preferences.yaml"
    path.write_text("", encoding="utf-8")

    with pytest.raises(
        ValueError,
        match="preferences",
    ):
        adapter.load_planner_config(path)
