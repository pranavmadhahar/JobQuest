
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config/examples/search-planner.json"


def load_search_planner_config() -> tuple[dict, dict]:
    payload = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )

    assert isinstance(payload, dict), (
        "Search planner JSON must contain a top-level object"
    )

    config = payload.get("config")

    assert isinstance(config, dict), (
        "Search planner config must be a dictionary"
    )

    return payload, config


def test_top_level_config_exists():
    _, config = load_search_planner_config()

    assert isinstance(config, dict)


def test_role_families_are_configured():
    _, config = load_search_planner_config()

    families = config["role_families"]

    assert families

    for family in families:
        assert family["id"]
        assert isinstance(family["search_terms"], list)
        assert family["search_terms"]
        assert isinstance(family["locations"], list)


def test_role_family_ids_are_unique():
    _, config = load_search_planner_config()

    ids = [
        family["id"]
        for family in config["role_families"]
    ]

    assert len(ids) == len(set(ids))


def test_enabled_sources_are_configured():
    _, config = load_search_planner_config()

    sources = [
        source
        for source in config["sources"]
        if source.get("enabled", True)
    ]

    assert sources

    for source in sources:
        assert source["id"]

        assert source["capabilities"]["query_mode"] in {
            "single",
            "multiple",
        }

        assert source["capabilities"]["location_mode"] in {
            "single",
            "multiple",
        }


def test_source_ids_are_unique():
    _, config = load_search_planner_config()

    ids = [
        source["id"]
        for source in config["sources"]
    ]

    assert len(ids) == len(set(ids))


def test_discovery_policy_has_all_sections():
    _, config = load_search_planner_config()

    policy = config["discovery_policy"]

    assert set(policy) == {
        "initial_coverage",
        "adaptive_expansion",
        "stopping_conditions",
        "resource_policy",
    }


def test_policy_settings_are_boolean():
    _, config = load_search_planner_config()

    for section in config["discovery_policy"].values():
        for value in section.values():
            assert isinstance(value, bool)


def test_unapproved_paid_usage_is_disabled():
    _, config = load_search_planner_config()

    policy = config["discovery_policy"]["resource_policy"]

    assert policy["allow_unapproved_paid_usage"] is False


def test_provider_quotas_are_respected():
    _, config = load_search_planner_config()

    policy = config["discovery_policy"]["resource_policy"]

    assert policy["respect_provider_quotas"] is True


def test_pending_tasks_are_preserved():
    _, config = load_search_planner_config()

    policy = config["discovery_policy"]["resource_policy"]

    assert policy["preserve_pending_tasks"] is True


def test_incomplete_coverage_is_reported():
    _, config = load_search_planner_config()

    policy = config["discovery_policy"]["resource_policy"]

    assert policy["report_incomplete_coverage"] is True
