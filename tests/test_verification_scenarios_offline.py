"""Offline scenario tests for URL verification, research triggers, and references."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.reference_pack import build_reference_pack
from scripts.verification import (
    URLAttempt,
    build_url_verification,
    research_triggers,
)


def _opportunity(**overrides: object) -> dict[str, object]:
    opportunity: dict[str, object] = {
        "opportunity_id": "opp_1",
        "canonical_url": "https://example.com/jobs/1",
        "job_title": "Engineer",
        "company": "Acme",
        "work_mode": "Remote",
        "description": "Python role",
    }
    opportunity.update(overrides)
    return opportunity


def _attempts(
    *,
    accessibility: URLAttempt | None = None,
    activity: URLAttempt | None = None,
    destination: URLAttempt | None = None,
) -> list[URLAttempt]:
    attempts: list[URLAttempt] = []
    if accessibility is not None:
        attempts.append(accessibility)
    if activity is not None:
        attempts.append(activity)
    if destination is not None:
        attempts.append(destination)
    return attempts


def test_url_reachable_active_verified() -> None:
    verification = build_url_verification(
        _opportunity(),
        _attempts(
            accessibility=URLAttempt("accessibility", True, "reachable", http_status=200),
            activity=URLAttempt("listing_activity", True, "active"),
            destination=URLAttempt(
                "application_destination", True, "verified_accepting"
            ),
        ),
    )
    assert verification.accessibility == "reachable"
    assert verification.listing_activity == "active"
    assert verification.application_destination == "verified_accepting"


def test_url_404_listing_specific_is_not_inactive_without_context() -> None:
    verification = build_url_verification(
        _opportunity(),
        _attempts(
            accessibility=URLAttempt(
                "accessibility", True, "not_found", http_status=404
            ),
            destination=URLAttempt(
                "application_destination", True, "not_found", http_status=404
            ),
        ),
    )
    assert verification.accessibility == "reachable"
    assert verification.listing_activity == "unknown"
    assert verification.application_destination == "not_accepting_or_closed"


def test_url_404_listing_specific_inactive_with_context() -> None:
    verification = build_url_verification(
        _opportunity(listing_specific_404=True),
        _attempts(
            accessibility=URLAttempt(
                "accessibility", True, "not_found", http_status=404
            ),
            destination=URLAttempt(
                "application_destination", True, "not_found", http_status=404
            ),
        ),
    )
    assert verification.accessibility == "reachable"
    assert verification.listing_activity == "inactive"
    assert verification.application_destination == "not_accepting_or_closed"


def test_url_blocked_is_inconclusive_not_invalid() -> None:
    verification = build_url_verification(
        _opportunity(),
        _attempts(
            accessibility=URLAttempt(
                "accessibility",
                True,
                "blocked",
                blocked_reason="captcha",
            ),
            activity=URLAttempt(
                "listing_activity", True, "blocked", blocked_reason="captcha"
            ),
            destination=URLAttempt(
                "application_destination",
                True,
                "blocked",
                blocked_reason="captcha",
            ),
        ),
    )
    assert verification.accessibility == "blocked_or_challenged"
    assert verification.listing_activity == "unknown"
    assert verification.application_destination == "unreachable_or_blocked"


def test_url_network_error_is_inaccessible_not_inactive() -> None:
    verification = build_url_verification(
        _opportunity(),
        _attempts(
            accessibility=URLAttempt(
                "accessibility",
                True,
                "error",
                error_category="network_error",
            ),
            destination=URLAttempt(
                "application_destination",
                True,
                "error",
                error_category="network_error",
            ),
        ),
    )
    assert verification.accessibility == "inaccessible"
    assert verification.listing_activity == "unknown"
    assert verification.application_destination == "unreachable_or_blocked"


def test_url_missing_url_is_terminal_not_provided() -> None:
    verification = build_url_verification(
        _opportunity(canonical_url="", job_url=""),
        [],
        omission_recorded=True,
    )
    assert verification.accessibility == "not_provided"
    assert verification.listing_activity == "unknown"
    assert verification.application_destination == "not_provided"
    assert verification.omission_recorded is True


def test_url_optional_omission_is_recorded() -> None:
    verification = build_url_verification(
        _opportunity(),
        [],
        omission_recorded=True,
    )
    assert verification.accessibility == "not_checked"
    assert verification.listing_activity == "unknown"
    assert verification.application_destination == "not_checked"
    assert verification.omission_recorded is True


def test_research_triggers_are_specific() -> None:
    weak = research_triggers(
        _opportunity(),
        {
            "overall_suitability": "Weak Match",
            "technical_alignment": "Weak",
            "experience_eligibility": "Weak",
            "experience_flexibility": "Not Established",
            "employer_attribution": "Unknown",
            "mandatory_barrier": True,
        },
    )
    assert "weak_or_insufficient_assessment" in weak
    assert "experience_or_technical_gap" in weak
    assert "unclear_flexibility" in weak
    assert "unclear_employer_attribution" in weak
    assert "ambiguous_or_mandatory_requirement" in weak

    none = research_triggers(
        _opportunity(),
        {
            "overall_suitability": "Strong Match",
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "experience_flexibility": "Explicit",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
        },
    )
    assert none == []


def test_reference_missing_fails_closed(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "schema_version: 1\n"
        "references:\n"
        "- id: missing\n"
        "  path: missing.md\n"
        "  hash: 0000000000000000000000000000000000000000000000000000000000000000\n"
        "  stages: [l1]\n"
        "  mandatory: true\n",
        encoding="utf-8",
    )
    pack = build_reference_pack(manifest, "l1")
    assert pack.errors
    assert any("missing" in error.lower() for error in pack.errors)


def test_reference_changed_hash_fails_closed(tmp_path: Path) -> None:
    source = tmp_path / "source.md"
    source.write_text("original\n", encoding="utf-8")
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "schema_version: 1\n"
        "references:\n"
        "- id: changed\n"
        f"  path: {source}\n"
        "  hash: '0000000000000000000000000000000000000000000000000000000000000000'\n"
        "  stages: [l1]\n"
        "  mandatory: true\n",
        encoding="utf-8",
    )
    pack = build_reference_pack(manifest, "l1")
    assert pack.errors
    assert any("hash" in error.lower() for error in pack.errors)


def test_reference_mandatory_without_hash_fails_closed(tmp_path: Path) -> None:
    source = tmp_path / "source.md"
    source.write_text("# L1\nContent\n", encoding="utf-8")
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "schema_version: 1\n"
        "references:\n"
        "- id: mandatory-no-hash\n"
        f"  path: {source}\n"
        "  stages: [l1]\n"
        "  mandatory: true\n",
        encoding="utf-8",
    )
    pack = build_reference_pack(manifest, "l1")
    assert pack.errors
    assert any("no hash" in error.lower() for error in pack.errors)
    assert not pack.validated()
