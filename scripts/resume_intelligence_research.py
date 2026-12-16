"""Validated focused market/employer research briefs for Resume Intelligence Level 2.

This module does not perform web search or fetch sources. It validates a research
brief produced by the existing Hermes research/verification workflow and converts
only verified, market-relevant findings into market-requirement evidence for the
isolated Resume Intelligence core. Model inferences and unanswered questions are
retained for transparent reporting but are never passed to the analysis core as
verified market requirements.

The brief is intentionally explicit about source attribution, publication/access
dates, limitations, uncertainty, and the difference between verified findings,
model inferences, and unanswered questions. A brief is not a substitute for the
actual resume or the structured candidate profile.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "1"
LEVEL = "Level 2"

STATUSES = {"verified", "model_inference", "unanswered"}
SOURCE_TYPES = {
    "official_employer",
    "government",
    "industry_report",
    "professional_body",
    "news",
    "job_board",
    "academic",
    "model_inference",
}
RELEVANCE = {
    "market",
    "role_expectations",
    "essential_preferred",
    "employer",
    "industry",
    "adjacent_roles",
    "transferable",
    "ats_terminology",
    "general",
}
MARKET_RELEVANCE = {
    "market",
    "role_expectations",
    "essential_preferred",
    "employer",
    "industry",
    "ats_terminology",
}
STATUS_LABELS = {
    "verified": "VERIFIED",
    "model_inference": "MODEL INFERENCE",
    "unanswered": "UNANSWERED",
}


class ResearchError(ValueError):
    """Malformed, incomplete or unusable focused research brief."""


@dataclass(frozen=True)
class ResearchSource:
    source_id: str
    title: str
    source_type: str
    reference: str
    publisher: str = ""
    published_at: str = ""
    accessed_at: str = ""
    limitations: str = ""
    attribution: str = ""


@dataclass(frozen=True)
class AdjacentRole:
    role: str
    domain: str


@dataclass(frozen=True)
class ResearchScope:
    career_direction: str
    target_domains: tuple[str, ...]
    target_roles: tuple[str, ...]
    adjacent_roles: tuple[AdjacentRole, ...] = ()
    research_questions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResearchFinding:
    finding_id: str
    claim: str
    status: str
    relevance: tuple[str, ...]
    source_ids: tuple[str, ...]
    source_attribution: str
    limitations: str
    uncertainty: str
    candidate_confirmation_required: bool
    candidate_confirmation_question: str = ""
    published_at: str = ""
    accessed_at: str = ""
    related_opportunity_ids: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class ResearchBrief:
    schema_version: str
    level: str
    prepared_at: str
    scope: ResearchScope
    methodology: str
    brief_limitations: str
    sources: tuple[ResearchSource, ...]
    findings: tuple[ResearchFinding, ...]


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ResearchError(f"{label} must be an object")
    return value


def _require_string(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ResearchError(f"{label} must be a string")
    cleaned = " ".join(value.split())
    if not cleaned and not allow_empty:
        raise ResearchError(f"{label} must not be empty")
    return cleaned


def _optional_string(value: Any, label: str, *, allow_empty: bool = True) -> str:
    if value is None:
        return ""
    return _require_string(value, label, allow_empty=allow_empty)


def _required_string(value: Any, label: str) -> str:
    if value is None:
        raise ResearchError(f"{label} must be a string, not null")
    return _require_string(value, label, allow_empty=False)


def _string_list(
    value: Any,
    label: str,
    *,
    allow_empty: bool = True,
) -> tuple[str, ...]:
    if value is None:
        if allow_empty:
            return ()
        raise ResearchError(f"{label} must be an array")
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise ResearchError(f"{label} must be an array")
    result: list[str] = []
    for index, item in enumerate(value):
        cleaned = _require_string(item, f"{label}[{index}]")
        if cleaned not in result:
            result.append(cleaned)
    if not result and not allow_empty:
        raise ResearchError(f"{label} must not be empty")
    return tuple(result)


def _optional_date(value: Any, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ResearchError(f"{label} must be a date or ISO timestamp string")
    cleaned = " ".join(value.split())
    if not cleaned:
        return ""
    # Accept date-only and full ISO timestamps without forcing a timezone.
    try:
        from datetime import date, datetime

        if len(cleaned) == 10:
            date.fromisoformat(cleaned)
        else:
            datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchError(f"{label} must be a valid ISO date or timestamp") from exc
    return cleaned


def _source_by_id(data: Mapping[str, Any]) -> dict[str, ResearchSource]:
    raw_sources = data.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ResearchError("research.sources must be a non-empty array")
    sources: list[ResearchSource] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_sources, 1):
        source = _require_mapping(raw, f"research.sources[{index - 1}]")
        source_id = _require_string(
            source.get("source_id"),
            f"research.sources[{index - 1}].source_id",
        )
        if source_id in seen:
            raise ResearchError(f"duplicate research source_id: {source_id!r}")
        seen.add(source_id)
        source_type = _require_string(
            source.get("source_type"),
            f"research.sources[{index - 1}].source_type",
        )
        if source_type not in SOURCE_TYPES:
            raise ResearchError(
                f"research.sources[{index - 1}].source_type is invalid: "
                f"{source_type!r}"
            )
        sources.append(
            ResearchSource(
                source_id=source_id,
                title=_require_string(
                    source.get("title"),
                    f"research.sources[{index - 1}].title",
                ),
                source_type=source_type,
                reference=_require_string(
                    source.get("reference"),
                    f"research.sources[{index - 1}].reference",
                ),
                publisher=_optional_string(
                    source.get("publisher"),
                    f"research.sources[{index - 1}].publisher",
                ),
                published_at=_optional_date(
                    source.get("published_at"),
                    f"research.sources[{index - 1}].published_at",
                ),
                accessed_at=_optional_date(
                    source.get("accessed_at"),
                    f"research.sources[{index - 1}].accessed_at",
                ),
                limitations=_optional_string(
                    source.get("limitations"),
                    f"research.sources[{index - 1}].limitations",
                ),
                attribution=_optional_string(
                    source.get("attribution"),
                    f"research.sources[{index - 1}].attribution",
                ),
            )
        )
    return {source.source_id: source for source in sources}


def _validated_finding(
    raw: Mapping[str, Any],
    index: int,
    sources: Mapping[str, ResearchSource],
) -> ResearchFinding:
    label = f"research.findings[{index - 1}]"
    finding_id = _require_string(raw.get("finding_id"), f"{label}.finding_id")
    claim = _require_string(raw.get("claim"), f"{label}.claim")
    status = _require_string(raw.get("status"), f"{label}.status")
    if status not in STATUSES:
        raise ResearchError(f"{label}.status is invalid: {status!r}")
    relevance = _string_list(raw.get("relevance"), f"{label}.relevance", allow_empty=False)
    invalid_relevance = sorted(set(relevance) - RELEVANCE)
    if invalid_relevance:
        raise ResearchError(
            f"{label}.relevance contains invalid value(s): "
            + ", ".join(invalid_relevance)
        )
    source_attribution = _require_string(
        raw.get("source_attribution"),
        f"{label}.source_attribution",
    )
    source_ids = _string_list(raw.get("source_ids"), f"{label}.source_ids")
    unknown_sources = [source_id for source_id in source_ids if source_id not in sources]
    if unknown_sources:
        raise ResearchError(
            f"{label}.source_ids contains unknown source_id(s): "
            + ", ".join(unknown_sources)
        )
    if status == "verified":
        if not source_ids:
            raise ResearchError(f"{label} is verified but has no source_ids")
        if any(sources[source_id].source_type == "model_inference" for source_id in source_ids):
            raise ResearchError(f"{label} is verified but cites a model inference source")
    elif status == "model_inference":
        if not source_ids or any(
            sources[source_id].source_type != "model_inference" for source_id in source_ids
        ):
            raise ResearchError(
                f"{label} is model_inference but does not cite only a model inference source"
            )
    else:  # unanswered
        if source_ids:
            raise ResearchError(f"{label} is unanswered but cites source_ids")
        if source_attribution.lower() != "no source located":
            raise ResearchError(
                f"{label} is unanswered but source_attribution is not 'No source located'"
            )
    limitations = _required_string(
        raw.get("limitations"),
        f"{label}.limitations",
    )
    uncertainty = _required_string(
        raw.get("uncertainty"),
        f"{label}.uncertainty",
    )
    confirmation_required = raw.get("candidate_confirmation_required")
    if not isinstance(confirmation_required, bool):
        raise ResearchError(
            f"{label}.candidate_confirmation_required must be a boolean"
        )
    confirmation_question = _optional_string(
        raw.get("candidate_confirmation_question"),
        f"{label}.candidate_confirmation_question",
    )
    if confirmation_required and not confirmation_question:
        raise ResearchError(
            f"{label}.candidate_confirmation_required is true but no "
            "candidate_confirmation_question was supplied"
        )
    related_opportunity_ids = _string_list(
        raw.get("related_opportunity_ids"),
        f"{label}.related_opportunity_ids",
    )
    return ResearchFinding(
        finding_id=finding_id,
        claim=claim,
        status=status,
        relevance=relevance,
        source_ids=source_ids,
        source_attribution=source_attribution,
        limitations=limitations,
        uncertainty=uncertainty,
        candidate_confirmation_required=confirmation_required,
        candidate_confirmation_question=confirmation_question,
        published_at=_optional_date(
            raw.get("published_at"),
            f"{label}.published_at",
        ),
        accessed_at=_optional_date(
            raw.get("accessed_at"),
            f"{label}.accessed_at",
        ),
        related_opportunity_ids=related_opportunity_ids,
        notes=_optional_string(raw.get("notes"), f"{label}.notes"),
    )


def _domain_key(value: str) -> str:
    return " ".join(
        value.lower().replace("_", " ").replace("-", " ").split()
    )


def _parse_adjacent_roles(
    raw: Any,
) -> tuple[AdjacentRole, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ResearchError("research.scope.adjacent_roles must be an array")
    result: list[AdjacentRole] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(raw):
        label = f"research.scope.adjacent_roles[{index}]"
        entry = _require_mapping(item, label)
        role = _require_string(entry.get("role"), f"{label}.role")
        domain = _require_string(entry.get("domain"), f"{label}.domain")
        key = (_domain_key(role), _domain_key(domain))
        if key in seen:
            raise ResearchError(
                f"duplicate adjacent role/domain pair: {role} @ {domain}"
            )
        seen.add(key)
        result.append(AdjacentRole(role=role, domain=domain))
    return tuple(result)


def _validate_scope_domains(
    target_domains: tuple[str, ...],
    adjacent_roles: tuple[AdjacentRole, ...],
    allowed_domains: Sequence[str] | None,
) -> None:
    if not target_domains:
        raise ResearchError("research.scope.target_domains must not be empty")
    target_keys = {_domain_key(domain) for domain in target_domains}
    if allowed_domains is None:
        # Without an external allow-list, adjacent roles must still be tied to a
        # declared target domain. This prevents generic historical expansion.
        for adjacent in adjacent_roles:
            if _domain_key(adjacent.domain) not in target_keys:
                raise ResearchError(
                    f"adjacent role {adjacent.role!r} has domain "
                    f"{adjacent.domain!r}, which is not one of "
                    "research.scope.target_domains"
                )
        return
    allowed_keys = {_domain_key(domain) for domain in allowed_domains}
    for domain in target_domains:
        if _domain_key(domain) not in allowed_keys:
            raise ResearchError(
                f"target domain {domain!r} is not in the explicitly selected "
                "candidate/preferences target domains"
            )
    for adjacent in adjacent_roles:
        if _domain_key(adjacent.domain) not in allowed_keys:
            raise ResearchError(
                f"adjacent role {adjacent.role!r} has domain "
                f"{adjacent.domain!r}, which is not in the explicitly selected "
                "candidate/preferences target domains"
            )


def enforce_research_brief_domains(
    brief: ResearchBrief,
    allowed_domains: Sequence[str] | None,
) -> ResearchBrief:
    """Re-check a loaded brief against an external domain allow-list.

    A brief loaded from disk is already structurally valid, but it still has to
    be constrained by the candidate/preferences domains when those are available.
    """
    if allowed_domains is not None:
        _validate_scope_domains(
            brief.scope.target_domains,
            brief.scope.adjacent_roles,
            allowed_domains,
        )
    return brief


def validate_research_brief(
    data: Any,
    *,
    allowed_domains: Sequence[str] | None = None,
) -> ResearchBrief:
    """Validate a focused research brief and return its typed representation."""
    root = _require_mapping(data, "research brief")
    if root.get("schema_version") != SCHEMA_VERSION:
        raise ResearchError(
            f"research.schema_version must be {SCHEMA_VERSION!r}"
        )
    if root.get("level") != LEVEL:
        raise ResearchError(f"research.level must be {LEVEL!r}")
    prepared_at = _optional_date(root.get("prepared_at"), "research.prepared_at")
    if not prepared_at:
        raise ResearchError("research.prepared_at must be an ISO date or timestamp")

    scope = _require_mapping(root.get("scope"), "research.scope")
    career_direction = _require_string(
        scope.get("career_direction"),
        "research.scope.career_direction",
    )
    target_roles = _string_list(
        scope.get("target_roles"),
        "research.scope.target_roles",
        allow_empty=False,
    )
    target_domains = _string_list(
        scope.get("target_domains"),
        "research.scope.target_domains",
        allow_empty=False,
    )
    adjacent_roles = _parse_adjacent_roles(scope.get("adjacent_roles"))
    _validate_scope_domains(target_domains, adjacent_roles, allowed_domains)
    research_questions = _string_list(
        scope.get("research_questions"),
        "research.scope.research_questions",
    )
    methodology = _require_string(
        root.get("methodology"),
        "research.methodology",
    )
    brief_limitations = _optional_string(
        root.get("brief_limitations"),
        "research.brief_limitations",
    )

    sources = _source_by_id(root)
    raw_findings = root.get("findings")
    if not isinstance(raw_findings, list) or not raw_findings:
        raise ResearchError("research.findings must be a non-empty array")
    findings: list[ResearchFinding] = []
    seen_findings: set[str] = set()
    for index, raw in enumerate(raw_findings, 1):
        finding = _require_mapping(raw, f"research.findings[{index - 1}]")
        finding_id = _require_string(
            finding.get("finding_id"),
            f"research.findings[{index - 1}].finding_id",
        )
        if finding_id in seen_findings:
            raise ResearchError(f"duplicate research finding_id: {finding_id!r}")
        seen_findings.add(finding_id)
        validated = _validated_finding(finding, index, sources)
        if validated.finding_id != finding_id:
            raise ResearchError(
                f"research.findings[{index - 1}].finding_id changed during validation"
            )
        findings.append(validated)

    return ResearchBrief(
        schema_version=SCHEMA_VERSION,
        level=LEVEL,
        prepared_at=prepared_at,
        scope=ResearchScope(
            career_direction=career_direction,
            target_domains=target_domains,
            target_roles=target_roles,
            adjacent_roles=adjacent_roles,
            research_questions=research_questions,
        ),
        methodology=methodology,
        brief_limitations=brief_limitations,
        sources=tuple(sources.values()),
        findings=tuple(findings),
    )


def load_research_brief(path: Path | str) -> ResearchBrief:
    """Load and validate a research brief JSON file."""
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResearchError(f"unable to read research brief {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ResearchError(f"invalid JSON in research brief {path}: {exc}") from exc
    return validate_research_brief(data)


def research_brief_to_dict(brief: ResearchBrief | Mapping[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe research brief mapping."""
    if isinstance(brief, ResearchBrief):
        return asdict(brief)
    return dict(brief)


def research_status_summary(brief: ResearchBrief | Mapping[str, Any]) -> dict[str, int]:
    """Count finding statuses and verified market requirements used by the core."""
    data = research_brief_to_dict(brief)
    raw_findings = data.get("findings") or []
    findings = tuple(
        _require_mapping(item, f"research.findings[{index - 1}]")
        for index, item in enumerate(raw_findings, 1)
    )
    counts = {status: 0 for status in STATUSES}
    for finding in findings:
        status = str(finding.get("status") or "")
        if status not in counts:
            raise ResearchError(f"unknown research finding status: {status!r}")
        counts[status] += 1
    counts["verified_market_requirements_used"] = len(
        research_to_market_requirements(brief)
    )
    return counts


def research_to_market_requirements(
    brief: ResearchBrief | Mapping[str, Any],
) -> tuple[dict[str, Any], ...]:
    """Convert verified, market-relevant findings into core market evidence.

    Only status ``verified`` and relevance in ``MARKET_RELEVANCE`` are converted.
    Model inferences and unanswered questions are deliberately excluded.
    """
    data = research_brief_to_dict(brief)
    raw_sources = data.get("sources") or []
    sources = {
        str(source.get("source_id")): source
        for source in raw_sources
        if isinstance(source, Mapping) and source.get("source_id")
    }
    raw_findings = data.get("findings") or []
    findings = tuple(
        _require_mapping(item, f"research.findings[{index - 1}]")
        for index, item in enumerate(raw_findings, 1)
    )

    requirements: list[dict[str, Any]] = []
    for finding in findings:
        if str(finding.get("status")) != "verified":
            continue
        relevance = {
            str(item).strip().lower()
            for item in (finding.get("relevance") or ())
            if str(item).strip()
        }
        if not relevance.intersection(MARKET_RELEVANCE):
            continue
        finding_id = str(finding.get("finding_id") or "").strip()
        claim = str(finding.get("claim") or "").strip()
        if not finding_id or not claim:
            raise ResearchError("research findings require non-empty IDs and claims")
        source_ids = [
            str(item)
            for item in (finding.get("source_ids") or ())
            if str(item).strip()
        ]
        source_parts: list[str] = []
        for source_id in source_ids:
            source = sources.get(source_id)
            if not isinstance(source, Mapping):
                raise ResearchError(f"unknown research source_id: {source_id!r}")
            title = str(source.get("title") or source_id)
            reference = str(source.get("reference") or "")
            accessed = str(source.get("accessed_at") or "")
            suffix = f" (accessed {accessed})" if accessed else ""
            source_parts.append(f"{source_id}: {title} — {reference}{suffix}")
        if not source_parts:
            raise ResearchError(
                f"verified research finding {finding_id!r} has no resolvable source"
            )
        source_reference = f"Market research {finding_id}: " + " | ".join(source_parts)
        limitations = str(finding.get("limitations") or "").strip()
        uncertainty = str(finding.get("uncertainty") or "").strip()
        research_metadata = {
            "finding_id": finding_id,
            "source_ids": source_ids,
            "source_reference": source_reference,
            "classification": "EXTERNALLY_VERIFIED",
            "uncertainty": (
                "Verified market research. "
                f"Limitations: {limitations} "
                f"Uncertainty: {uncertainty}"
            ),
        }
        requirements.append(
            {
                "opportunity_id": f"market-research-{finding_id}",
                "job_title": f"Market research: {finding_id}",
                "company": "Market research",
                "source_type": "market_requirement",
                "description": claim,
                "requirements": [claim],
                "market_relevance": ", ".join(sorted(relevance)),
                "source_attribution": str(finding.get("source_attribution") or ""),
                "research": research_metadata,
            }
        )
    return tuple(requirements)