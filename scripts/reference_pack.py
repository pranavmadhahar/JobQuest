"""Reference-pack validation, stage-specific section selection, and hashing.

The builder reads actual SKILL.md/reference files, verifies mandatory hashes,
assembles a deterministic packet, and fails closed on missing or changed
mandatory content. It makes no external calls.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml


REFERENCE_STAGES = {
    "l1",
    "l2",
    "preliminary",
    "final",
    "verification",
    "reporting",
}


class ReferencePackError(ValueError):
    """Raised when a reference pack is missing, changed, or incomplete."""


@dataclass
class ReferenceSection:
    section_id: str
    heading: str
    content: str
    file_path: str
    content_hash: str
    ordinal: int


@dataclass
class ReferencePack:
    stage: str
    manifest_version: str
    packet: str
    packet_hash: str
    sections: list[ReferenceSection] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def validated(self) -> bool:
        return not self.errors and bool(self.sections)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "manifest_version": self.manifest_version,
            "packet_hash": self.packet_hash,
            "validated": self.validated(),
            "errors": list(self.errors),
            "sections": [
                {
                    "section_id": section.section_id,
                    "heading": section.heading,
                    "file_path": section.file_path,
                    "content_hash": section.content_hash,
                    "ordinal": section.ordinal,
                }
                for section in self.sections
            ],
        }


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _normalise_hash(value: Any) -> str:
    text = str(value or "").strip()
    if text.startswith("sha256:"):
        return text.split(":", 1)[1]
    if text.startswith("sha256-"):
        return text.split("-", 1)[1]
    return text


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Return (heading, body) for Markdown headings, preserving order."""

    lines = text.splitlines(keepends=True)
    sections: list[tuple[str, str]] = []
    current_heading: str | None = None
    current_body: list[str] = []

    for line in lines:
        match = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
        if match:
            if current_heading is not None:
                sections.append((current_heading, "".join(current_body)))
            current_heading = match.group(2).strip()
            current_body = [line]
        else:
            if current_heading is None:
                current_heading = "(preamble)"
                current_body = []
            current_body.append(line)

    if current_heading is not None:
        sections.append((current_heading, "".join(current_body)))

    return sections


def _select_sections(
    text: str,
    selectors: Sequence[str] | None,
) -> list[tuple[str, str]]:
    sections = _split_sections(text)
    if not selectors:
        return sections

    selected: list[tuple[str, str]] = []
    used: set[str] = set()
    for selector in selectors:
        pattern = re.compile(selector, re.IGNORECASE)
        matches = [
            (heading, body)
            for heading, body in sections
            if pattern.search(heading)
        ]
        if not matches:
            raise ReferencePackError(f"section selector not found: {selector}")
        for heading, body in matches:
            key = heading.casefold()
            if key in used:
                continue
            used.add(key)
            selected.append((heading, body))
    return selected


def _load_manifest(manifest_path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ReferencePackError(f"reference manifest not found: {manifest_path}") from exc
    except yaml.YAMLError as exc:
        raise ReferencePackError(f"invalid reference manifest YAML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ReferencePackError("reference manifest must be a mapping")
    return dict(data)


def build_reference_pack(
    manifest_path: str | Path,
    stage: str,
    *,
    root: str | Path | None = None,
) -> ReferencePack:
    """Build and validate a stage-specific reference packet."""

    manifest_path = Path(manifest_path)
    root = Path(root) if root is not None else manifest_path.parent.parent
    errors: list[str] = []

    if stage not in REFERENCE_STAGES:
        return ReferencePack(
            stage=stage,
            manifest_version="",
            packet="",
            packet_hash="",
            errors=[f"unknown reference stage: {stage}"],
        )

    manifest = _load_manifest(manifest_path)
    manifest_version = str(manifest.get("schema_version") or manifest.get("version") or "1")
    entries = manifest.get("references")
    if not isinstance(entries, list):
        return ReferencePack(
            stage=stage,
            manifest_version=manifest_version,
            packet="",
            packet_hash="",
            errors=["reference manifest has no references list"],
        )

    sections: list[ReferenceSection] = []
    ordinal = 0

    for index, entry_raw in enumerate(entries):
        if not isinstance(entry_raw, Mapping):
            errors.append(f"reference entry {index} is not an object")
            continue

        entry = dict(entry_raw)
        relative = str(entry.get("path") or "")
        if not relative:
            errors.append(f"reference entry {index} has no path")
            continue

        file_path = Path(relative)
        if not file_path.is_absolute():
            file_path = root / file_path

        if not file_path.is_file():
            message = f"reference file missing: {relative}"
            if entry.get("mandatory"):
                errors.append(message)
            else:
                errors.append(message)
            continue

        try:
            text = file_path.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"reference file unreadable: {relative}: {exc}")
            continue

        expected_hash = entry.get("hash") or entry.get("sha256")
        if entry.get("mandatory") and not expected_hash:
            errors.append(f"mandatory reference has no hash: {relative}")
            continue
        if expected_hash:
            actual_hash = sha256_file(file_path)
            if _normalise_hash(expected_hash) != actual_hash:
                errors.append(
                    f"reference hash mismatch: {relative} "
                    f"(expected {_normalise_hash(expected_hash)}, "
                    f"got {actual_hash})"
                )
                continue

        stages = entry.get("stages") or entry.get("applicable_stages") or []
        if isinstance(stages, str):
            stages = [stages]
        stages = {str(item) for item in stages}
        mandatory = bool(entry.get("mandatory", False))

        if stages and stage not in stages and not mandatory:
            continue

        selectors = entry.get("sections")
        if selectors is None:
            selectors = entry.get("section_ids")
        if isinstance(selectors, str):
            selectors = [selectors]
        selectors = [str(item) for item in selectors] if selectors else None

        try:
            selected = _select_sections(text, selectors or [])
        except ReferencePackError as exc:
            if mandatory:
                errors.append(str(exc))
            else:
                errors.append(str(exc))
            continue

        file_hash = sha256_text(text)
        for heading, body in selected:
            ordinal += 1
            sections.append(
                ReferenceSection(
                    section_id=(
                        str(entry.get("id") or f"ref_{index}")
                        + ":"
                        + heading.casefold()
                    ),
                    heading=heading,
                    content=body,
                    file_path=str(file_path),
                    content_hash=sha256_text(body),
                    ordinal=ordinal,
                )
            )

    if not sections:
        errors.append("reference pack contains no sections")

    packet_parts = [
        f"# JobQuest reference packet: {stage}",
        f"Manifest version: {manifest_version}",
        "",
    ]
    for section in sections:
        packet_parts.append(f"## {section.heading}")
        packet_parts.append(f"<!-- file: {section.file_path} -->")
        packet_parts.append(section.content.rstrip())
        packet_parts.append("")

    packet = "\n".join(packet_parts)
    packet_hash = sha256_text(packet)

    return ReferencePack(
        stage=stage,
        manifest_version=manifest_version,
        packet=packet,
        packet_hash=packet_hash,
        sections=sections,
        errors=errors,
    )


def validate_manifest(manifest_path: str | Path) -> list[str]:
    """Return manifest errors without building a packet."""

    manifest = _load_manifest(Path(manifest_path))
    errors: list[str] = []
    entries = manifest.get("references")
    if not isinstance(entries, list):
        return ["reference manifest has no references list"]

    for index, entry_raw in enumerate(entries):
        if not isinstance(entry_raw, Mapping):
            errors.append(f"reference entry {index} is not an object")
            continue
        if not entry_raw.get("path"):
            errors.append(f"reference entry {index} has no path")
        if entry_raw.get("mandatory") and not (
            entry_raw.get("hash") or entry_raw.get("sha256")
        ):
            errors.append(
                f"mandatory reference {entry_raw.get('path')} has no hash"
            )
    return errors
