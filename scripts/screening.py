"""Deterministic L1 screening and validated L2/final decision derivation.

L1 is Python-only and applies only explicitly configured hard-exclusion rules.
L2 is contextual and may exclude only under the approved configured-rule /
conclusive-evidence model. All persistence remains repository-driven; this
module contains no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence


L1_RESULTS = {"PASSED", "HARD_EXCLUDED", "NOT_EVALUATED"}
L2_OUTCOMES = {"RETAIN", "EXCLUDE", "DEFER", "NOT_EVALUATED"}
FINAL_OUTCOMES = {"RETAIN", "EXCLUDE", "DEFER", "NOT_EVALUATED"}

CONFIDENCE_VALUES = {"High", "Medium", "Low"}

# These are discovery/attention signals, not automatic hard exclusions.
PROHIBITED_REASON_CODES = {
    "experience_mismatch",
    "senior_title",
    "lead_title",
    "architect_title",
    "missing_technology",
    "missing_skill",
    "missing_salary",
    "incomplete_description",
    "ambiguous_description",
    "title_keyword_match",
    "preferred_requirement",
    "ambiguous_requirement",
    "numerical_years_mismatch",
}

RULE_OPERATORS = {
    "equals",
    "not_equals",
    "in",
    "not_in",
    "contains",
    "not_contains",
    "numeric_gte",
    "numeric_lte",
    "numeric_gt",
    "numeric_lt",
}


class ScreeningError(ValueError):
    """Raised when a screening rule or L2 output violates the design."""


@dataclass(frozen=True)
class L1Rule:
    rule_id: str
    field: str
    operator: str
    value: Any
    reason_code: str
    reason_summary: str

    def validate(self) -> None:
        if not self.rule_id.strip():
            raise ScreeningError("L1 rule_id is required")
        if self.operator not in RULE_OPERATORS:
            raise ScreeningError(f"unsupported L1 operator: {self.operator}")
        if self.reason_code in PROHIBITED_REASON_CODES:
            raise ScreeningError(
                f"prohibited automatic L1 reason: {self.reason_code}"
            )
        if not self.reason_summary.strip():
            raise ScreeningError(f"L1 rule {self.rule_id} needs a reason summary")


def load_l1_rules(config: Mapping[str, Any] | None) -> list[L1Rule]:
    """Load and validate configured hard-exclusion rules."""

    config = config or {}
    raw_rules = (
        config.get("l1_rules")
        or config.get("screening", {}).get("l1_rules")
        if isinstance(config.get("screening"), Mapping)
        else config.get("l1_rules")
    )

    if raw_rules is None:
        return []

    if not isinstance(raw_rules, list):
        raise ScreeningError("l1_rules must be a list")

    rules: list[L1Rule] = []
    for index, raw in enumerate(raw_rules):
        if not isinstance(raw, Mapping):
            raise ScreeningError(f"L1 rule {index} must be an object")
        try:
            rule = L1Rule(
                rule_id=str(raw["rule_id"]),
                field=str(raw["field"]),
                operator=str(raw["operator"]),
                value=raw.get("value"),
                reason_code=str(raw["reason_code"]),
                reason_summary=str(raw["reason_summary"]),
            )
        except KeyError as exc:
            raise ScreeningError(f"L1 rule {index} missing {exc.args[0]}") from exc
        rule.validate()
        rules.append(rule)
    return rules


def _value_for(opportunity: Mapping[str, Any], field_name: str) -> Any:
    if field_name in opportunity:
        return opportunity[field_name]
    aliases = {
        "title": "job_title",
        "company": "company",
        "url": "canonical_url",
        "skills": "key_skills",
        "experience": "experience_required",
    }
    return opportunity.get(aliases.get(field_name, field_name))


def _matches(actual: Any, operator: str, expected: Any) -> bool:
    if operator == "equals":
        return normalize_compare(actual) == normalize_compare(expected)
    if operator == "not_equals":
        return normalize_compare(actual) != normalize_compare(expected)
    if operator == "in":
        return normalize_compare(actual) in {
            normalize_compare(item) for item in _as_list(expected)
        }
    if operator == "not_in":
        return normalize_compare(actual) not in {
            normalize_compare(item) for item in _as_list(expected)
        }
    if operator == "contains":
        return normalize_compare(expected) in normalize_compare(actual)
    if operator == "not_contains":
        return normalize_compare(expected) not in normalize_compare(actual)
    if operator in {"numeric_gte", "numeric_lte", "numeric_gt", "numeric_lt"}:
        actual_number = _to_number(actual)
        expected_number = _to_number(expected)
        if actual_number is None or expected_number is None:
            return False
        if operator == "numeric_gte":
            return actual_number >= expected_number
        if operator == "numeric_lte":
            return actual_number <= expected_number
        if operator == "numeric_gt":
            return actual_number > expected_number
        return actual_number < expected_number
    raise ScreeningError(f"unsupported L1 operator: {operator}")


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_compare(value: Any) -> str:
    if isinstance(value, (list, tuple, set)):
        return ",".join(
            sorted(normalize_compare(item) for item in value)
        )
    if value is None:
        return ""
    return " ".join(str(value).casefold().split())


@dataclass
class L1Result:
    opportunity_id: str
    candidate_id: str
    policy_id: str
    result: str
    rule_code: str = ""
    rule_version: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    confidence: str = "High"
    processing_reason: str = ""
    review_required: bool = False
    is_current: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        if self.result not in L1_RESULTS:
            raise ScreeningError(f"invalid L1 result: {self.result}")
        if self.result == "NOT_EVALUATED" and not self.processing_reason:
            raise ScreeningError(
                "L1 NOT_EVALUATED requires a processing_reason"
            )
        if self.result != "NOT_EVALUATED" and self.processing_reason:
            # A reason may be retained for audit, but it must not imply a
            # processing failure for a completed result.
            self.processing_reason = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "opportunity_id": self.opportunity_id,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "result": self.result,
            "rule_code": self.rule_code,
            "rule_version": self.rule_version,
            "evidence": dict(self.evidence),
            "confidence": self.confidence,
            "processing_reason": self.processing_reason,
            "review_required": self.review_required,
            "is_current": self.is_current,
        }


def evaluate_l1(
    opportunity: Mapping[str, Any],
    rules: Sequence[L1Rule] | None,
    *,
    candidate_id: str,
    policy_id: str,
    rule_version: str = "1",
) -> L1Result:
    """Evaluate one opportunity against configured hard rules only."""

    if not isinstance(opportunity, Mapping):
        raise ScreeningError("opportunity must be an object")

    rules = list(rules or [])
    for rule in rules:
        rule.validate()

    if not rules:
        return L1Result(
            opportunity_id=str(opportunity.get("opportunity_id", "")),
            candidate_id=candidate_id,
            policy_id=policy_id,
            result="PASSED",
            rule_version=rule_version,
            evidence={"basis": "no_configured_hard_rules"},
        )

    missing: list[str] = []
    excluded: list[L1Rule] = []

    for rule in rules:
        actual = _value_for(opportunity, rule.field)
        if actual is None or (
            isinstance(actual, str) and not actual.strip()
        ):
            missing.append(rule.rule_id)
            continue
        try:
            matched = _matches(actual, rule.operator, rule.value)
        except ScreeningError:
            missing.append(rule.rule_id)
            continue
        if matched:
            excluded.append(rule)

    if missing:
        # L1 is validation-only. Missing inputs never produce a hard exclusion;
        # they make the opportunity not evaluated and pending L2/review.
        return L1Result(
            opportunity_id=str(opportunity.get("opportunity_id", "")),
            candidate_id=candidate_id,
            policy_id=policy_id,
            result="NOT_EVALUATED",
            processing_reason="missing_rule_input:" + ",".join(sorted(set(missing))),
            evidence={
                "missing_rule_ids": sorted(set(missing)),
                "matched_hard_rule_ids": sorted(
                    rule.rule_id for rule in excluded
                ),
                "rule_version": rule_version,
            },
        )

    if excluded:
        # A matched hard rule is evidence for L2, not a terminal decision.
        # L1 must not bypass L2; the model evaluates the actual opportunity.
        rule = excluded[0]
        return L1Result(
            opportunity_id=str(opportunity.get("opportunity_id", "")),
            candidate_id=candidate_id,
            policy_id=policy_id,
            result="PASSED",
            rule_version=rule_version,
            evidence={
                "basis": "configured_hard_rule_matched",
                "hard_rule_matched": True,
                "rule_id": rule.rule_id,
                "field": rule.field,
                "operator": rule.operator,
                "expected": rule.value,
                "reason_summary": rule.reason_summary,
                "matched_hard_rule_ids": [rule.rule_id],
            },
        )

    return L1Result(
        opportunity_id=str(opportunity.get("opportunity_id", "")),
        candidate_id=candidate_id,
        policy_id=policy_id,
        result="PASSED",
        rule_version=rule_version,
        evidence={"basis": "configured_rules_not_matched"},
    )


@dataclass
class L2Result:
    opportunity_id: str
    candidate_id: str
    policy_id: str
    outcome: str
    exclusion_rule_id: str = ""
    exclusion_reason_codes: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    prompt_version: str = ""
    input_hash: str = ""
    output_hash: str = ""
    processing_reason: str = ""
    missing_information: list[str] = field(default_factory=list)
    retryable: bool = False
    review_required: bool = False
    is_current: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        if self.outcome not in L2_OUTCOMES:
            raise ScreeningError(f"invalid L2 outcome: {self.outcome}")
        if self.outcome == "EXCLUDE":
            if not self.exclusion_rule_id:
                raise ScreeningError(
                    "L2 EXCLUDE requires exclusion_rule_id"
                )
            if not self.exclusion_reason_codes:
                raise ScreeningError(
                    "L2 EXCLUDE requires exclusion_reason_codes"
                )
            prohibited = [
                code
                for code in self.exclusion_reason_codes
                if code in PROHIBITED_REASON_CODES
            ]
            if prohibited:
                raise ScreeningError(
                    f"prohibited L2 exclusion reason(s): {prohibited}"
                )
            if not self.evidence:
                raise ScreeningError(
                    "L2 EXCLUDE requires supporting evidence"
                )
        if self.outcome == "NOT_EVALUATED" and not self.processing_reason:
            raise ScreeningError(
                "L2 NOT_EVALUATED requires processing_reason"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "opportunity_id": self.opportunity_id,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "outcome": self.outcome,
            "exclusion_rule_id": self.exclusion_rule_id,
            "exclusion_reason_codes": list(self.exclusion_reason_codes),
            "evidence": dict(self.evidence),
            "model": self.model,
            "prompt_version": self.prompt_version,
            "input_hash": self.input_hash,
            "output_hash": self.output_hash,
            "processing_reason": self.processing_reason,
            "missing_information": list(self.missing_information),
            "retryable": self.retryable,
            "review_required": self.review_required,
            "is_current": self.is_current,
        }


def validate_l2_payload(
    payload: Mapping[str, Any],
    l1: L1Result,
    rules: Sequence[L1Rule] | None = None,
) -> L2Result:
    """Validate an L2 model output against L1 and the approved rules."""

    if l1.result != "PASSED":
        raise ScreeningError(
            "L2 must not be run when L1 is not PASSED"
        )

    if not isinstance(payload, Mapping):
        raise ScreeningError("L2 output must be an object")

    outcome = str(payload.get("outcome") or payload.get("stage_outcome") or "")
    if outcome not in L2_OUTCOMES:
        raise ScreeningError(f"invalid L2 outcome: {outcome!r}")

    raw_rule_id = payload.get("exclusion_rule_id")
    if raw_rule_id is None or (
        isinstance(raw_rule_id, str) and not raw_rule_id.strip()
    ):
        raw_rule_id = payload.get("rule_id")
    if raw_rule_id is not None and not isinstance(raw_rule_id, str):
        raise ScreeningError("L2 exclusion_rule_id must be a string")
    exclusion_rule_id = str(raw_rule_id or "").strip()

    raw_codes = payload.get("exclusion_reason_codes")
    if raw_codes is None or (
        isinstance(raw_codes, (str, list, tuple)) and not raw_codes
    ):
        raw_codes = payload.get("reason_codes")
    if raw_codes is None:
        raw_codes = []
    if not isinstance(raw_codes, (str, list, tuple)):
        raise ScreeningError("L2 exclusion_reason_codes must be a string or list")
    if isinstance(raw_codes, str):
        raw_codes = [raw_codes]
    codes = [str(code) for code in raw_codes if str(code).strip()]

    evidence = payload.get("evidence", {})
    if not isinstance(evidence, Mapping):
        raise ScreeningError("L2 evidence must be an object")
    evidence = dict(evidence)

    raw_missing = payload.get("missing_information")
    if raw_missing is None:
        raw_missing = payload.get("missing_info", [])
    if isinstance(raw_missing, str):
        raw_missing = [raw_missing]
    if not isinstance(raw_missing, (list, tuple)):
        raise ScreeningError("L2 missing_information must be a list")
    missing_information = [
        str(item) for item in raw_missing if str(item).strip()
    ]

    retryable = payload.get("retryable", False)
    if not isinstance(retryable, bool):
        raise ScreeningError("L2 retryable must be a boolean")
    review_required = payload.get("review_required", False)
    if not isinstance(review_required, bool):
        raise ScreeningError("L2 review_required must be a boolean")
    processing_reason = str(payload.get("processing_reason") or "").strip()

    if outcome == "EXCLUDE":
        if retryable or review_required:
            raise ScreeningError(
                "L2 EXCLUDE cannot be retryable or review-only"
            )
        if not exclusion_rule_id or not codes:
            raise ScreeningError(
                "L2 EXCLUDE requires exclusion_rule_id and reason codes"
            )
        prohibited = [
            code for code in codes if code in PROHIBITED_REASON_CODES
        ]
        if prohibited:
            raise ScreeningError(
                f"prohibited L2 exclusion reason(s): {prohibited}"
            )
        if not evidence:
            raise ScreeningError("L2 EXCLUDE requires evidence")

    if outcome == "DEFER":
        if not processing_reason:
            raise ScreeningError(
                "L2 DEFER requires processing_reason"
            )
        if not evidence:
            raise ScreeningError("L2 DEFER requires evidence")
        if not retryable and not missing_information:
            raise ScreeningError(
                "L2 DEFER requires missing_information unless retryable"
            )

    if outcome == "NOT_EVALUATED" and not processing_reason:
        raise ScreeningError("L2 NOT_EVALUATED requires processing_reason")

    return L2Result(
        opportunity_id=str(payload.get("opportunity_id") or l1.opportunity_id),
        candidate_id=str(payload.get("candidate_id") or l1.candidate_id),
        policy_id=str(payload.get("policy_id") or l1.policy_id),
        outcome=outcome,
        exclusion_rule_id=exclusion_rule_id,
        exclusion_reason_codes=codes,
        evidence=evidence,
        model=str(payload.get("model") or ""),
        prompt_version=str(payload.get("prompt_version") or ""),
        input_hash=str(payload.get("input_hash") or ""),
        output_hash=str(payload.get("output_hash") or ""),
        processing_reason=processing_reason,
        missing_information=missing_information,
        retryable=retryable,
        review_required=review_required,
    )


@dataclass
class ScreeningDecision:
    opportunity_id: str
    candidate_id: str
    policy_id: str
    final_outcome: str
    l1_id: str = ""
    l2_id: str = ""
    derivation_rule: str = ""
    reason_codes: list[str] = field(default_factory=list)
    confidence: str = "High"
    is_current: bool = True
    id: int | None = None

    def __post_init__(self) -> None:
        if self.final_outcome not in FINAL_OUTCOMES:
            raise ScreeningError(
                f"invalid final decision: {self.final_outcome}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "opportunity_id": self.opportunity_id,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "final_outcome": self.final_outcome,
            "l1_id": self.l1_id,
            "l2_id": self.l2_id,
            "derivation_rule": self.derivation_rule,
            "reason_codes": list(self.reason_codes),
            "confidence": self.confidence,
            "is_current": self.is_current,
        }


def derive_final_decision(
    l1: L1Result,
    l2: L2Result | None,
    *,
    l1_id: str = "",
    l2_id: str = "",
) -> ScreeningDecision:
    """Derive the single current final screening decision."""

    if l1.result == "NOT_EVALUATED":
        return ScreeningDecision(
            opportunity_id=l1.opportunity_id,
            candidate_id=l1.candidate_id,
            policy_id=l1.policy_id,
            final_outcome="NOT_EVALUATED",
            l1_id=l1_id,
            derivation_rule="L1_NOT_EVALUATED_NO_L2",
            reason_codes=[l1.processing_reason or "L1_NOT_EVALUATED"],
        )

    if l1.result == "HARD_EXCLUDED" and l2 is None:
        # A legacy L1 hard exclusion is a review marker, not a terminal
        # decision. It must not be reported as an L2-based exclusion.
        return ScreeningDecision(
            opportunity_id=l1.opportunity_id,
            candidate_id=l1.candidate_id,
            policy_id=l1.policy_id,
            final_outcome="NOT_EVALUATED",
            l1_id=l1_id,
            derivation_rule="L1_HARD_EXCLUDED_REVIEW_REQUIRED",
            reason_codes=["LEGACY_L1_HARD_EXCLUDED_REVIEW_REQUIRED"],
        )

    if l2 is None:
        return ScreeningDecision(
            opportunity_id=l1.opportunity_id,
            candidate_id=l1.candidate_id,
            policy_id=l1.policy_id,
            final_outcome="NOT_EVALUATED",
            l1_id=l1_id,
            derivation_rule="L2_PENDING",
            reason_codes=["L2_PENDING"],
        )

    if l2.outcome == "RETAIN":
        outcome = "RETAIN"
        rule = "L2_RETAIN"
        reason_codes: list[str] = []
    elif l2.outcome == "EXCLUDE":
        if (
            l2.review_required
            or l2.retryable
            or not l2.exclusion_rule_id
            or not l2.exclusion_reason_codes
            or not l2.evidence
        ):
            outcome = "NOT_EVALUATED"
            rule = "L2_EXCLUDE_REVIEW_REQUIRED"
            reason_codes = [
                l2.processing_reason or "L2_EXCLUDE_REVIEW_REQUIRED"
            ]
        else:
            outcome = "EXCLUDE"
            rule = "L2_EXCLUDE"
            reason_codes = list(l2.exclusion_reason_codes)
    elif l2.outcome == "DEFER":
        if (
            l2.review_required
            or not l2.processing_reason
            or not l2.evidence
        ):
            outcome = "NOT_EVALUATED"
            rule = "L2_DEFER_REVIEW_REQUIRED"
            reason_codes = [
                l2.processing_reason or "L2_DEFER_REVIEW_REQUIRED"
            ]
        elif l2.retryable:
            outcome = "NOT_EVALUATED"
            rule = "L2_DEFER_RETRYABLE"
            reason_codes = [l2.processing_reason]
        elif not l2.missing_information:
            outcome = "NOT_EVALUATED"
            rule = "L2_DEFER_MISSING_INFORMATION"
            reason_codes = [l2.processing_reason]
        else:
            outcome = "DEFER"
            rule = "L2_DEFER"
            reason_codes = [l2.processing_reason, *l2.missing_information]
    else:
        outcome = "NOT_EVALUATED"
        rule = "L2_NOT_EVALUATED"
        reason_codes = [l2.processing_reason or "L2_NOT_EVALUATED"]

    return ScreeningDecision(
        opportunity_id=l1.opportunity_id,
        candidate_id=l1.candidate_id,
        policy_id=l1.policy_id,
        final_outcome=outcome,
        l1_id=l1_id,
        l2_id=l2_id,
        derivation_rule=rule,
        reason_codes=reason_codes,
        confidence="High",
    )


class InMemoryScreeningRepository:
    """In-memory L1/L2/final repository for offline tests and the pipeline."""

    def __init__(self) -> None:
        self.l1_results: list[L1Result] = []
        self.l2_results: list[L2Result] = []
        self.decisions: list[ScreeningDecision] = []

    def _replace_current(
        self,
        collection: list[Any],
        item: Any,
        scope: tuple[str, str, str],
    ) -> None:
        opportunity_id, candidate_id, policy_id = scope
        for existing in collection:
            if (
                existing.opportunity_id == opportunity_id
                and existing.candidate_id == candidate_id
                and existing.policy_id == policy_id
                and existing.is_current
            ):
                existing.is_current = False
        collection.append(item)

    def record_l1(self, result: L1Result) -> L1Result:
        self._replace_current(
            self.l1_results,
            result,
            (result.opportunity_id, result.candidate_id, result.policy_id),
        )
        return result

    def record_l2(self, result: L2Result) -> L2Result:
        self._replace_current(
            self.l2_results,
            result,
            (result.opportunity_id, result.candidate_id, result.policy_id),
        )
        return result

    def record_decision(self, decision: ScreeningDecision) -> ScreeningDecision:
        self._replace_current(
            self.decisions,
            decision,
            (decision.opportunity_id, decision.candidate_id, decision.policy_id),
        )
        return decision

    def current_l1(
        self, opportunity_id: str, candidate_id: str, policy_id: str
    ) -> L1Result | None:
        return next(
            (
                item
                for item in self.l1_results
                if item.is_current
                and item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
            ),
            None,
        )

    def current_l2(
        self, opportunity_id: str, candidate_id: str, policy_id: str
    ) -> L2Result | None:
        return next(
            (
                item
                for item in self.l2_results
                if item.is_current
                and item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
            ),
            None,
        )

    def current_decision(
        self, opportunity_id: str, candidate_id: str, policy_id: str
    ) -> ScreeningDecision | None:
        return next(
            (
                item
                for item in self.decisions
                if item.is_current
                and item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
            ),
            None,
        )

    def coverage(self, opportunity_ids: Iterable[str]) -> dict[str, Any]:
        missing_l1: list[str] = []
        missing_l2: list[str] = []
        missing_decision: list[str] = []

        for opportunity_id in opportunity_ids:
            candidate_id = "candidate"
            policy_id = "policy"
            l1 = self.current_l1(opportunity_id, candidate_id, policy_id)
            if l1 is None:
                missing_l1.append(opportunity_id)
                continue
            if l1.result == "PASSED" and self.current_l2(
                opportunity_id, candidate_id, policy_id
            ) is None:
                missing_l2.append(opportunity_id)
            if self.current_decision(
                opportunity_id, candidate_id, policy_id
            ) is None:
                missing_decision.append(opportunity_id)

        return {
            "confirmed_opportunities": len(list(opportunity_ids)),
            "missing_l1": missing_l1,
            "missing_l2_for_passed": missing_l2,
            "missing_decision": missing_decision,
        }
