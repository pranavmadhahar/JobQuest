"""Canonical completion hashing and audit serialization for Resume Intelligence.

The audit ledger must recognize equivalent transports of the same model
completion: a native JSON object and the JSON serialization of that object are
the same completion.  At the same time, different JSON values, key orders,
number spellings where they change the value, Unicode escapes, malformed
JSON, duplicate keys, and altered content must be handled deterministically.

Canonical form (version ``v2``)
------------------------------
* The completion is an object whose ``content`` value is the only meaningful
  payload for hashing; any additional keys are preserved in their original
  roles but do not affect content equivalence beyond their own values.
* ``content`` that is a JSON object is serialized canonically to a string and
  used as the envelope value.  A JSON string that parses to a JSON object is
  parsed and serialized the same way.  This makes a native object and its
  serialized representation hash identically.
* Canonical JSON is UTF-8, ``ensure_ascii=False``, ``sort_keys=True``,
  ``separators=(",", ":")``, and ``allow_nan=False``.  Key order is therefore
  irrelevant, non-ASCII characters are emitted as literal UTF-8, and NaN/Infinity
  are rejected.
* Malformed JSON is rejected by the valid-completion canonicalizer. To keep a
  failed submission auditable, the workflow stores a separate ``invalid-v2``
  digest over the exact JSON-compatible raw completion, tagged as invalid
  output; this digest is never accepted as a valid-completion digest.
* JSON objects with duplicate keys are ambiguous and rejected. Unsupported
  Python types (sets, tuples, bytes, arbitrary objects, non-string mapping
  keys) are rejected rather than coerced.

Legacy form (version ``v1``)
---------------------------
Pre-repair ledger entries used the previous helper, which hashed the whole
completion mapping after converting an object ``content`` to a
``ensure_ascii=False`` serialized string, but still used ``ensure_ascii=True``
for the envelope and did not normalize a string ``content``.  ``v1`` is
reproduced exactly only to verify historical lineage.  New ledger entries
record ``"canonicalization": "v2"`` and are never rewritten.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

CANONICALIZATION_VERSION = "v2"
LEGACY_CANONICALIZATION_VERSION = "v1"
INVALID_OUTPUT_CANONICALIZATION_VERSION = "invalid-v2"

_NON_OBJECT_CONTENT_TAG = "__jobquest_non_object_content__"


class CompletionCanonicalizationError(ValueError):
    """Raised when a completion cannot be represented by the canonical contract."""


def _reject_json_constant(value: str) -> None:
    raise CompletionCanonicalizationError(
        f"non-standard JSON constant is not allowed: {value}"
    )


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CompletionCanonicalizationError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def strict_json_loads(text: str) -> Any:
    """Parse JSON while rejecting duplicate keys and non-standard constants."""

    if not isinstance(text, str):
        raise CompletionCanonicalizationError("JSON content must be a string")
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except CompletionCanonicalizationError:
        raise
    except json.JSONDecodeError as exc:
        raise CompletionCanonicalizationError(
            f"model output is not valid JSON: {exc}"
        ) from exc


def _ensure_json_compatible(value: Any, path: str = "$") -> None:
    if isinstance(value, str):
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise CompletionCanonicalizationError(
                f"{path} contains a string that is not valid Unicode scalar text"
            ) from exc
        return
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CompletionCanonicalizationError(
                f"{path} contains a non-finite number"
            )
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CompletionCanonicalizationError(
                    f"{path} contains a non-string object key: {key!r}"
                )
            _ensure_json_compatible(key, f"{path}.<key>")
            _ensure_json_compatible(item, f"{path}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _ensure_json_compatible(item, f"{path}[{index}]")
        return
    raise CompletionCanonicalizationError(
        f"{path} contains unsupported JSON value type {type(value).__name__}"
    )


def canonical_json_dumps(
    value: Any, *, default: Any = None, strict: bool = True
) -> str:
    """Serialize with the canonical JSON contract.

    ``default`` is only for non-completion state metadata (for example
    database date/time values); completion hashing never passes a default.
    """

    if strict:
        _ensure_json_compatible(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=default,
    )


def canonical_json_bytes(value: Any, *, default: Any = None) -> bytes:
    return canonical_json_dumps(value, default=default).encode("utf-8")


def _canonical_content_value(content: Any) -> Any:
    if isinstance(content, Mapping):
        _ensure_json_compatible(content)
        return json.dumps(
            content,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    if isinstance(content, str):
        parsed = strict_json_loads(content)
        if isinstance(parsed, Mapping):
            _ensure_json_compatible(parsed)
            return json.dumps(
                parsed,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        return {_NON_OBJECT_CONTENT_TAG: parsed}
    raise CompletionCanonicalizationError(
        "completion.content must be a JSON string or JSON object"
    )


def canonical_completion_envelope(completion: Mapping[str, Any]) -> dict[str, Any]:
    """Return the deterministic v2 representation used for hashing.

    The returned mapping is not submitted to the model validator; it exists so
    native-object and serialized-string transports produce one digest.
    """

    if not isinstance(completion, Mapping):
        raise CompletionCanonicalizationError("completion must be an object")
    if "content" not in completion:
        raise CompletionCanonicalizationError("completion must contain content")
    envelope = dict(completion)
    envelope["content"] = _canonical_content_value(envelope["content"])
    _ensure_json_compatible(envelope)
    return envelope


def invalid_completion_sha256(completion: Mapping[str, Any]) -> str:
    """Hash malformed submissions as explicit invalid-output evidence.

    This is not a canonical hash of a valid completion. It preserves the exact
    malformed representation so the failed attempt remains auditable and
    cannot be confused with a valid ``v2`` digest.
    """

    _ensure_json_compatible(completion)
    envelope = {
        "canonicalization": INVALID_OUTPUT_CANONICALIZATION_VERSION,
        "raw_completion": dict(completion),
    }
    return hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def canonical_sha256(value: Any) -> str:
    """Return the canonical SHA-256 of any JSON-compatible value."""

    _ensure_json_compatible(value)
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def completion_sha256(
    completion: Mapping[str, Any], *, version: str = CANONICALIZATION_VERSION
) -> str:
    if version == CANONICALIZATION_VERSION:
        envelope = canonical_completion_envelope(completion)
        return hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
    if version == INVALID_OUTPUT_CANONICALIZATION_VERSION:
        return invalid_completion_sha256(completion)
    if version == LEGACY_CANONICALIZATION_VERSION:
        normalized = dict(completion)
        content = normalized.get("content")
        if isinstance(content, Mapping):
            _ensure_json_compatible(content)
            normalized["content"] = json.dumps(
                content,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        _ensure_json_compatible(normalized)
        return hashlib.sha256(
            json.dumps(
                normalized,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    raise CompletionCanonicalizationError(f"unsupported canonicalization version: {version}")


def completion_digest_matches(
    completion: Mapping[str, Any], expected: str, *, canonicalization: str | None
) -> bool:
    versions = (
        [canonicalization]
        if canonicalization
        else [CANONICALIZATION_VERSION, LEGACY_CANONICALIZATION_VERSION]
    )
    if canonicalization == LEGACY_CANONICALIZATION_VERSION:
        versions = [LEGACY_CANONICALIZATION_VERSION]
    for version in versions:
        if version not in {
            CANONICALIZATION_VERSION,
            LEGACY_CANONICALIZATION_VERSION,
            INVALID_OUTPUT_CANONICALIZATION_VERSION,
        }:
            continue
        try:
            if completion_sha256(completion, version=version) == expected:
                return True
        except CompletionCanonicalizationError:
            continue
    return False