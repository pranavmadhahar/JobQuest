#!/usr/bin/env python3
"""Shared, read-only resume access and extraction.

This module is the single JobQuest entry point for obtaining actual resume
content.  It supports embedded profile text and local plain-text/DOCX/PDF
files.  The local DOCX at the configured path is the canonical JobQuest
Resume Intelligence source.  Google Drive/Docs retrieval remains an opt-in
legacy path through the existing Hermes Google Workspace skill for existing
configurations; it is not the canonical source.  It does not create OAuth
credentials, scopes, or a second token store; Drive calls use the skill's
existing CLI and its existing credential file.

The returned :class:`ExtractionResult` carries normalized text plus document
identity, extraction status, format-specific structure metadata, and provenance.
Callers must fail closed on any status other than ``EXTRACTED``.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = (
    Path(os.environ.get("JOBQUEST_DATA_DIR", PROJECT_ROOT / ".jobquest"))
    / "resume_cache"
)
EXTRACTOR_VERSION = "resume-access-1"


def _resolve_local_path(value: str | Path) -> Path:
    """Resolve a configured local path against the JobQuest project root.

    Relative paths are project-root-relative (for example
    ``data/resume/current_resume.docx``); absolute paths are used as-is.
    """
    path = Path(str(value)).expanduser()
    if path.is_absolute():
        return path
    return (PROJECT_ROOT / path).resolve()


GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
DOCX_MIME = (
    "application/vnd.openxmlformats-officedocument"
    ".wordprocessingml.document"
)
PDF_MIME = "application/pdf"
TEXT_MIME_TYPES = {
    "text/plain",
    "text/markdown",
    "text/csv",
    "application/x-empty",
}
DOCX_MIME_TYPES = {DOCX_MIME}
PDF_MIME_TYPES = {PDF_MIME}
SUPPORTED_DRIVE_MIMES = DOCX_MIME_TYPES | PDF_MIME_TYPES | TEXT_MIME_TYPES | {GOOGLE_DOC_MIME}

PLAIN_TEXT_SUFFIXES = {".txt", ".text", ".md"}
DOCX_SUFFIXES = {".docx"}
PDF_SUFFIXES = {".pdf"}

_SECTION_HEADINGS = {
    "summary",
    "professional summary",
    "experience",
    "professional experience",
    "work experience",
    "employment history",
    "education",
    "skills",
    "technical skills",
    "projects",
    "certifications",
    "certifications",
    "training",
    "training and development",
    "awards",
    "publications",
    "languages",
    "additional experience",
    "volunteer experience",
    "leadership",
}

_COMMON_DOCX_MIME = DOCX_MIME


class ResumeAccessError(Exception):
    """A resume could not be loaded or extracted, with a stable status."""

    def __init__(
        self,
        status: str,
        message: str,
        *,
        identity: DocumentIdentity | None = None,
        errors: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.status = status
        self.identity = identity
        self.errors = tuple(errors)


@dataclass(frozen=True)
class DocumentIdentity:
    provider: str
    file_id: str
    name: str = ""
    mime_type: str = ""
    size_bytes: int | None = None
    modified_time: str | None = None
    version: str | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "file_id": self.file_id,
            "name": self.name,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "modified_time": self.modified_time,
            "version": self.version,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class DocumentStructure:
    """Structure that can be inspected without an ATS parser."""

    input_format: str
    page_count: int | None = None
    paragraph_count: int | None = None
    heading_count: int | None = None
    table_count: int | None = None
    section_count: int | None = None
    header_footer_text: str = ""
    image_count: int | None = None
    page_size: str = ""
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_format": self.input_format,
            "page_count": self.page_count,
            "paragraph_count": self.paragraph_count,
            "heading_count": self.heading_count,
            "table_count": self.table_count,
            "section_count": self.section_count,
            "header_footer_text": self.header_footer_text,
            "image_count": self.image_count,
            "page_size": self.page_size,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class ExtractionResult:
    """Actual resume text plus provenance and extraction status."""

    text: str
    status: str
    source_type: str
    input_format: str
    identity: DocumentIdentity
    structure: DocumentStructure
    extractor: str = EXTRACTOR_VERSION
    extracted_at: str = ""
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    cache_key: str = ""

    def __post_init__(self) -> None:
        if not self.extracted_at:
            object.__setattr__(self, "extracted_at", _now_iso())

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_type": self.source_type,
            "status": self.status,
            "input_format": self.input_format,
            "text": self.text,
            "identity": self.identity.to_dict(),
            "structure": self.structure.to_dict(),
            "extractor": self.extractor,
            "extracted_at": self.extracted_at,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
            "char_count": len(self.text),
            "line_count": len(self.text.splitlines()),
            "cache_key": self.cache_key,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalise_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    text = unicodedata.normalize("NFKC", text)
    output: list[str] = []
    blank_run = 0
    for raw_line in text.split("\n"):
        line = raw_line.rstrip()
        if not line.strip():
            blank_run += 1
            if blank_run <= 2:
                output.append("")
        else:
            blank_run = 0
            output.append(line)
    return "\n".join(output).strip("\n")


def _looks_like_heading(line: str) -> bool:
    stripped = line.strip().rstrip(":").strip()
    if not stripped or len(stripped) > 100:
        return False
    lowered = stripped.lower()
    if lowered in _SECTION_HEADINGS:
        return True
    if len(stripped) <= 80 and stripped.isupper() and not any(
        char in stripped for char in ".:;,"
    ):
        return True
    return False


def _plain_structure(text: str) -> DocumentStructure:
    lines = [line for line in text.splitlines() if line.strip()]
    return DocumentStructure(
        input_format="PLAIN_TEXT",
        paragraph_count=len(lines),
        heading_count=sum(1 for line in lines if _looks_like_heading(line)),
        table_count=0,
        warnings=(),
    )


def _decode_plain_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encoding = "utf-32"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ResumeAccessError(
            "CORRUPTED",
            "plain-text resume is not valid UTF-8/UTF-16/UTF-32 text",
        ) from exc
    if "\x00" in text:
        raise ResumeAccessError(
            "CORRUPTED",
            "plain-text resume contains NUL bytes and appears binary",
        )
    return _normalise_text(text)


def _mime_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in DOCX_SUFFIXES:
        return DOCX_MIME
    if suffix in PDF_SUFFIXES:
        return PDF_MIME
    if suffix in PLAIN_TEXT_SUFFIXES:
        return "text/plain"
    return "application/octet-stream"


def _local_identity(path: Path, data: bytes) -> DocumentIdentity:
    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
    return DocumentIdentity(
        provider="local",
        file_id=str(path.resolve()),
        name=path.name,
        mime_type=_mime_for_path(path),
        size_bytes=stat.st_size,
        modified_time=modified,
        version=f"mtime:{stat.st_mtime_ns}",
        sha256=_sha256(data),
    )


def _docx_page_size(document: Any) -> str:
    try:
        section = document.sections[0]
        width = section.page_width
        height = section.page_height
        if width is None or height is None:
            return ""
        return f"{width.inches:.2f}x{height.inches:.2f} inches"
    except Exception:
        return ""


def _header_footer_text(part: object) -> str:
    try:
        paragraphs = getattr(part, "paragraphs")
        return "\n".join(
            paragraph.text for paragraph in paragraphs if paragraph.text.strip()
        ).strip()
    except Exception:
        try:
            return str(getattr(part, "text", "")).strip()
        except Exception:
            return ""


def _extract_docx_bytes(
    data: bytes,
    identity: DocumentIdentity,
) -> tuple[str, DocumentStructure]:
    try:
        import docx
        from docx.oxml.table import CT_Tbl
        from docx.oxml.text.paragraph import CT_P
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except Exception as exc:  # pragma: no cover - dependency guard
        raise ResumeAccessError(
            "UNSUPPORTED",
            "DOCX parsing is unavailable; install python-docx",
        ) from exc

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if "word/document.xml" not in archive.namelist():
                raise ResumeAccessError(
                    "CORRUPTED",
                    "DOCX is missing word/document.xml",
                )
        document = docx.Document(io.BytesIO(data))
    except ResumeAccessError:
        raise
    except Exception as exc:
        raise ResumeAccessError(
            "CORRUPTED",
            "DOCX is corrupted or is not a valid Word document",
        ) from exc

    blocks: list[str] = []
    paragraph_count = 0
    heading_count = 0
    table_count = 0
    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            paragraph = Paragraph(child, document)
            text = paragraph.text
            if text.strip():
                blocks.append(text)
                paragraph_count += 1
                style = (paragraph.style.name or "").lower() if paragraph.style else ""
                if "heading" in style or _looks_like_heading(text):
                    heading_count += 1
        elif isinstance(child, CT_Tbl):
            table = Table(child, document)
            table_count += 1
            rows: list[str] = []
            for row in table.rows:
                cells = [
                    cell.text.replace("\n", " ").strip()
                    for cell in row.cells
                ]
                rows.append(" | ".join(cells))
            if any(rows):
                blocks.append("\n".join(rows))

    header_parts: list[str] = []
    try:
        sections = list(document.sections)
    except Exception:
        sections = []
    for section in sections:
        for part in (section.header, section.footer):
            try:
                value = _header_footer_text(part)
            except Exception:
                continue
            if value:
                header_parts.append(value)

    text = _normalise_text("\n\n".join(blocks))
    if not text.strip():
        raise ResumeAccessError(
            "EMPTY",
            "DOCX contains no extractable text; it may be image-only",
        )
    structure = DocumentStructure(
        input_format="DOCX",
        paragraph_count=paragraph_count,
        heading_count=heading_count,
        table_count=table_count,
        section_count=len(sections),
        header_footer_text="\n".join(header_parts),
        image_count=len(document.inline_shapes),
        page_size=_docx_page_size(document),
    )
    return text, structure


def _extract_pdf_bytes(
    data: bytes,
    identity: DocumentIdentity,
) -> tuple[str, DocumentStructure]:
    try:
        from pypdf import PdfReader
    except Exception as exc:  # pragma: no cover - dependency guard
        raise ResumeAccessError(
            "UNSUPPORTED",
            "PDF parsing is unavailable; install pypdf",
        ) from exc

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception:
                decrypted = 0
            if not decrypted:
                raise ResumeAccessError(
                    "UNSUPPORTED",
                    "PDF is encrypted or password-protected; extraction is not supported",
                )
        pages = [page.extract_text() or "" for page in reader.pages]
    except ResumeAccessError:
        raise
    except Exception as exc:
        raise ResumeAccessError(
            "CORRUPTED",
            "PDF is corrupted or unreadable",
        ) from exc

    text = _normalise_text("\n\n".join(pages))
    if not text.strip():
        raise ResumeAccessError(
            "EMPTY",
            "PDF contains no extractable text; it may be scanned/image-only "
            "and require OCR",
        )
    lines = [line for line in text.splitlines() if line.strip()]
    structure = DocumentStructure(
        input_format="PDF",
        page_count=len(reader.pages),
        paragraph_count=len(lines),
        heading_count=sum(1 for line in lines if _looks_like_heading(line)),
        table_count=0,
        warnings=(
            "PDF layout, columns, headers/footers and typography were not "
            "structurally parsed; text extraction only.",
        ),
    )
    return text, structure


def _extract_bytes(
    data: bytes,
    *,
    filename: str,
    mime_type: str,
    identity: DocumentIdentity,
) -> ExtractionResult:
    suffix = Path(filename).suffix.lower()
    normalized_mime = (mime_type or "").lower()

    if suffix in PLAIN_TEXT_SUFFIXES or normalized_mime in TEXT_MIME_TYPES:
        text = _decode_plain_text(data)
        if not text.strip():
            raise ResumeAccessError(
                "EMPTY",
                "plain-text resume contains no extractable text",
            )
        structure = _plain_structure(text)
        source_type = "PLAIN_TEXT"
        extractor_name = "plain-text-v1"
    elif suffix in DOCX_SUFFIXES or normalized_mime in DOCX_MIME_TYPES:
        text, structure = _extract_docx_bytes(data, identity)
        source_type = "LOCAL_DOCX"
        extractor_name = "python-docx-v1"
    elif suffix in PDF_SUFFIXES or normalized_mime in PDF_MIME_TYPES:
        text, structure = _extract_pdf_bytes(data, identity)
        source_type = "LOCAL_PDF"
        extractor_name = "pypdf-v1"
    else:
        raise ResumeAccessError(
            "UNSUPPORTED",
            f"unsupported resume format {suffix or normalized_mime or 'unknown'}; "
            "supported formats are plain text, DOCX and text-based PDF",
        )

    identity = replace(
        identity,
        sha256=_sha256(data),
        size_bytes=len(data),
    )
    return ExtractionResult(
        text=text,
        status="EXTRACTED",
        source_type=source_type,
        input_format=structure.input_format,
        identity=identity,
        structure=structure,
        extractor=extractor_name,
    )


def _local_cache_key(path: Path, data: bytes) -> str:
    return _sha256(
        b"local\n"
        + str(path.resolve()).encode("utf-8")
        + b"\n"
        + data
        + b"\n"
        + EXTRACTOR_VERSION.encode()
    )


def _drive_cache_key(identity: DocumentIdentity) -> str:
    payload = {
        "provider": identity.provider,
        "file_id": identity.file_id,
        "name": identity.name,
        "mime_type": identity.mime_type,
        "size_bytes": identity.size_bytes,
        "modified_time": identity.modified_time,
        "version": identity.version,
        "extractor": EXTRACTOR_VERSION,
    }
    return _sha256(json.dumps(payload, sort_keys=True).encode())


def _cache_path(cache_dir: Path | None, key: str) -> Path | None:
    if cache_dir is None:
        return None
    return Path(cache_dir) / f"{key}.json"


def _cache_get(cache_dir: Path | None, key: str) -> ExtractionResult | None:
    path = _cache_path(cache_dir, key)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, Mapping):
        return None
    if data.get("schema_version") != 1 or data.get("key") != key:
        return None
    if data.get("extractor") != EXTRACTOR_VERSION:
        return None
    if data.get("extraction_status") != "EXTRACTED":
        return None
    text = data.get("text")
    identity = data.get("identity")
    structure = data.get("structure")
    if not isinstance(text, str) or not text.strip():
        return None
    if not isinstance(identity, Mapping) or not isinstance(structure, Mapping):
        return None
    try:
        identity_obj = DocumentIdentity(
            provider=str(identity.get("provider") or ""),
            file_id=str(identity.get("file_id") or ""),
            name=str(identity.get("name") or ""),
            mime_type=str(identity.get("mime_type") or ""),
            size_bytes=(
                int(identity["size_bytes"])
                if identity.get("size_bytes") is not None
                else None
            ),
            modified_time=(
                str(identity["modified_time"])
                if identity.get("modified_time") is not None
                else None
            ),
            version=(
                str(identity["version"])
                if identity.get("version") is not None
                else None
            ),
            sha256=(
                str(identity["sha256"])
                if identity.get("sha256") is not None
                else None
            ),
        )
        structure_obj = DocumentStructure(
            input_format=str(structure.get("input_format") or "PLAIN_TEXT"),
            page_count=(
                int(structure["page_count"])
                if structure.get("page_count") is not None
                else None
            ),
            paragraph_count=(
                int(structure["paragraph_count"])
                if structure.get("paragraph_count") is not None
                else None
            ),
            heading_count=(
                int(structure["heading_count"])
                if structure.get("heading_count") is not None
                else None
            ),
            table_count=(
                int(structure["table_count"])
                if structure.get("table_count") is not None
                else None
            ),
            section_count=(
                int(structure["section_count"])
                if structure.get("section_count") is not None
                else None
            ),
            header_footer_text=str(structure.get("header_footer_text") or ""),
            image_count=(
                int(structure["image_count"])
                if structure.get("image_count") is not None
                else None
            ),
            page_size=str(structure.get("page_size") or ""),
            warnings=tuple(str(item) for item in structure.get("warnings") or ()),
        )
    except (TypeError, ValueError):
        return None
    return ExtractionResult(
        text=text,
        status="EXTRACTED",
        source_type=str(data.get("source_type") or ""),
        input_format=str(data.get("input_format") or structure_obj.input_format),
        identity=identity_obj,
        structure=structure_obj,
        extractor=str(data.get("extractor") or EXTRACTOR_VERSION),
        extracted_at=str(data.get("extracted_at") or ""),
        warnings=tuple(str(item) for item in data.get("warnings") or ()),
        errors=tuple(str(item) for item in data.get("errors") or ()),
        cache_key=key,
    )


def _cache_put(cache_dir: Path | None, key: str, result: ExtractionResult) -> bool:
    path = _cache_path(cache_dir, key)
    if path is None:
        return False
    payload = {
        "schema_version": 1,
        "key": key,
        "extractor": EXTRACTOR_VERSION,
        "extraction_status": result.status,
        "source_type": result.source_type,
        "input_format": result.input_format,
        "text": result.text,
        "identity": result.identity.to_dict(),
        "structure": result.structure.to_dict(),
        "extracted_at": result.extracted_at,
        "warnings": list(result.warnings),
        "errors": list(result.errors),
    }
    assert cache_dir is not None
    temporary: Path | None = None
    try:
        cache_dir = Path(cache_dir)
        cache_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            os.chmod(cache_dir, 0o700)
        except OSError:
            pass
        temporary = cache_dir / f".{key}.{os.getpid()}.tmp"
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        return True
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
        return False


def _hermes_google_api_path() -> Path:
    override = os.environ.get("JOBQUEST_HERMES_GOOGLE_API")
    if override:
        return Path(override).expanduser()
    hermes_home = Path(
        os.environ.get("HERMES_HOME", Path.home() / ".hermes")
    ).expanduser()
    return (
        hermes_home
        / "skills/productivity/google-workspace/scripts/google_api.py"
    )


def _run_hermes_google_api(*args: str) -> dict[str, Any]:
    script = _hermes_google_api_path()
    if not script.is_file():
        raise ResumeAccessError(
            "CONFIGURATION",
            "Hermes Google Workspace skill script was not found at "
            f"{script}; install/configure the existing skill before Drive resume access",
        )
    try:
        completed = subprocess.run(
            [sys.executable, str(script), *args],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ResumeAccessError(
            "FETCH_FAILED",
            "Hermes Google Workspace request timed out",
        ) from exc
    except OSError as exc:
        raise ResumeAccessError(
            "FETCH_FAILED",
            f"could not run Hermes Google Workspace CLI: {exc}",
        ) from exc

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        stdout = (completed.stdout or "").strip()
        detail = stderr or stdout or "unknown error"
        lowered = detail.lower()
        if "invalid_grant" in lowered or "token_revoked" in lowered:
            raise ResumeAccessError(
                "AUTH_FAILED",
                "Hermes Google Workspace token is expired or revoked. "
                "Re-run the existing setup flow to re-consent; no new OAuth "
                "client, scopes or credential store were created.",
            )
        if "404" in detail or "not found" in lowered:
            raise ResumeAccessError(
                "NOT_FOUND",
                "the configured Google Drive/Docs resume was not found",
            )
        if "unsupported" in lowered:
            raise ResumeAccessError(
                "UNSUPPORTED",
                f"Hermes Google Workspace request is unsupported: {detail[:500]}",
            )
        raise ResumeAccessError(
            "FETCH_FAILED",
            f"Hermes Google Workspace request failed: {detail[:500]}",
        )

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ResumeAccessError(
            "FETCH_FAILED",
            "Hermes Google Workspace CLI returned non-JSON output",
        ) from exc
    if not isinstance(payload, dict):
        raise ResumeAccessError(
            "FETCH_FAILED",
            "Hermes Google Workspace CLI returned a non-object payload",
        )
    return payload


def _optional_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _drive_version(meta: Mapping[str, Any]) -> str:
    for key in ("version", "etag"):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            return value
    modified = meta.get("modifiedTime") or ""
    size = meta.get("size") or ""
    return f"modified:{modified}:size:{size}"


def _google_doc_text(doc: Mapping[str, Any]) -> str:
    body = doc.get("body")
    if isinstance(body, str) and body.strip():
        return _normalise_text(body)
    tabs = doc.get("tabs")
    if isinstance(tabs, list):
        parts: list[str] = []
        for tab in tabs:
            if not isinstance(tab, Mapping):
                continue
            tab_body = tab.get("body")
            if isinstance(tab_body, str) and tab_body.strip():
                parts.append(_normalise_text(tab_body))
        if parts:
            return _normalise_text("\n\n".join(parts))
    raise ResumeAccessError(
        "EMPTY",
        "Google Docs document returned no extractable text",
    )


def _suffix_for_mime(mime_type: str) -> str:
    normalized = (mime_type or "").lower()
    if normalized in DOCX_MIME_TYPES:
        return ".docx"
    if normalized in PDF_MIME_TYPES:
        return ".pdf"
    if normalized in TEXT_MIME_TYPES:
        return ".txt"
    return ".bin"


def _load_drive(
    file_id: str,
    *,
    cache_dir: Path | None,
) -> ExtractionResult:
    meta = _run_hermes_google_api("drive", "get", file_id)
    if not isinstance(meta, Mapping):
        raise ResumeAccessError(
            "FETCH_FAILED",
            "Google Drive metadata was not an object",
        )
    mime_type = str(meta.get("mimeType") or "").lower()
    name = str(meta.get("name") or file_id)
    identity = DocumentIdentity(
        provider="google_drive",
        file_id=file_id,
        name=name,
        mime_type=mime_type,
        size_bytes=_optional_int(meta.get("size")),
        modified_time=(
            str(meta["modifiedTime"])
            if meta.get("modifiedTime") is not None
            else None
        ),
        version=_drive_version(meta),
    )
    key = _drive_cache_key(identity)
    cached = _cache_get(cache_dir, key)
    if cached is not None:
        return cached

    if mime_type == GOOGLE_DOC_MIME:
        doc = _run_hermes_google_api("docs", "get", file_id)
        if not isinstance(doc, Mapping):
            raise ResumeAccessError(
                "FETCH_FAILED",
                "Google Docs content was not an object",
            )
        text = _google_doc_text(doc)
        structure = _plain_structure(text)
        structure = replace(
            structure,
            warnings=(
                "Google Docs text was extracted via docs get; visual "
                "formatting was not inspected.",
            ),
        )
        result = ExtractionResult(
            text=text,
            status="EXTRACTED",
            source_type="GOOGLE_DRIVE",
            input_format="PLAIN_TEXT",
            identity=replace(identity, sha256=None),
            structure=structure,
            warnings=(
                "Google Docs text was extracted via docs get; visual "
                "formatting was not inspected.",
            ),
        )
    else:
        if mime_type not in SUPPORTED_DRIVE_MIMES:
            raise ResumeAccessError(
                "UNSUPPORTED",
                f"unsupported Google Drive resume format {mime_type or 'unknown'}; "
                "supported formats are plain text, DOCX and text-based PDF",
            )
        suffix = _suffix_for_mime(mime_type)
        base = (
            Path(cache_dir)
            if cache_dir is not None
            else Path(
                os.environ.get(
                    "JOBQUEST_SCRATCH_DIR",
                    Path.home() / ".hermes/cache/scratch",
                )
            ).expanduser()
        )
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="jobquest-resume-",
            dir=base,
        ) as tmp:
            output = Path(tmp) / f"resume{suffix}"
            _run_hermes_google_api(
                "drive",
                "download",
                file_id,
                "--output",
                str(output),
            )
            if not output.is_file():
                raise ResumeAccessError(
                    "FETCH_FAILED",
                    "Hermes Google Workspace download did not create a file",
                )
            data = output.read_bytes()
        result = _extract_bytes(
            data,
            filename=output.name,
            mime_type=mime_type,
            identity=identity,
        )

    if cache_dir is not None:
        result = replace(result, cache_key=key)
        _cache_put(cache_dir, key, result)
    return result


def _extract_local_bytes(
    data: bytes,
    *,
    path: Path,
    mime_type: str,
    identity: DocumentIdentity,
) -> ExtractionResult:
    """Extract a local document and include the full path in failures."""
    try:
        return _extract_bytes(
            data,
            filename=path.name,
            mime_type=mime_type,
            identity=identity,
        )
    except ResumeAccessError as exc:
        raise ResumeAccessError(
            exc.status,
            f"{exc} (resume file: {path})",
            identity=exc.identity,
            errors=exc.errors,
        ) from exc


def _load_local(
    path: Path,
    *,
    cache_dir: Path | None,
) -> ExtractionResult:
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise ResumeAccessError(
            "NOT_FOUND",
            f"resume file not found: {path}. "
            "Set candidate.resume.path to the local DOCX (for example "
            "data/resume/current_resume.docx) or update the configured path.",
        ) from exc
    except OSError as exc:
        raise ResumeAccessError(
            "FETCH_FAILED",
            f"could not read resume file {path}: {exc}. "
            "Check that the file exists, is a regular file, and is readable "
            "by the JobQuest process (directory 700, file 0600).",
        ) from exc

    identity = _local_identity(path, data)
    key = _local_cache_key(path, data)
    cached = _cache_get(cache_dir, key)
    if cached is not None:
        return cached

    result = _extract_local_bytes(
        data,
        path=path,
        mime_type=_mime_for_path(path),
        identity=identity,
    )
    if cache_dir is not None:
        result = replace(result, cache_key=key)
        if not _cache_put(cache_dir, key, result):
            result = replace(
                result,
                warnings=result.warnings
                + ("Resume cache was unavailable; the document was extracted again.",),
            )
    return result


def explicit_text_result(
    text: str,
    *,
    reference: str = "explicit resume text",
) -> ExtractionResult:
    """Build an extraction result for explicitly supplied plain text."""

    if not isinstance(text, str):
        raise ResumeAccessError("INVALID_INPUT", "resume text must be a string")
    normalized = _normalise_text(text)
    if not normalized.strip():
        raise ResumeAccessError("EMPTY", "resume text is empty after normalization")
    identity = DocumentIdentity(
        provider="explicit_text",
        file_id=reference,
        name=reference,
        mime_type="text/plain",
        sha256=_sha256(normalized.encode("utf-8")),
        version="explicit",
    )
    return ExtractionResult(
        text=normalized,
        status="EXTRACTED",
        source_type="PLAIN_TEXT",
        input_format="PLAIN_TEXT",
        identity=identity,
        structure=_plain_structure(normalized),
    )


def load_resume_file(
    path: str | Path,
    *,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
) -> ExtractionResult:
    """Load and extract a local plain-text, DOCX or text-based PDF resume.

    Relative paths resolve against the JobQuest project root; absolute paths
    are used as-is.  The configured local DOCX is the canonical JobQuest
    Resume Intelligence source.
    """

    resume_path = _resolve_local_path(path)
    if not resume_path.exists():
        raise ResumeAccessError(
            "NOT_FOUND",
            f"resume file not found: {resume_path}. "
            "Set candidate.resume.path to the local DOCX (for example "
            "data/resume/current_resume.docx) or update the configured path.",
        )
    if not resume_path.is_file():
        raise ResumeAccessError(
            "UNSUPPORTED",
            f"resume path is not a regular file: {resume_path}. "
            "Configure candidate.resume.path to a local file.",
        )
    return _load_local(resume_path, cache_dir=cache_dir)


def discovery_resume_context(
    candidate: Mapping[str, Any],
    *,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
) -> dict[str, Any]:
    """Build a non-fatal discovery context from actual resume content.

    Resume access is optional for a run that must still proceed, but the
    returned status is explicit.  The structured candidate profile is never
    substituted here; an unavailable result carries no resume text.
    """

    try:
        evidence = load_resume_evidence(candidate, cache_dir=cache_dir)
    except ResumeAccessError as exc:
        return {
            "status": "UNAVAILABLE",
            "error": {"status": exc.status, "message": str(exc)},
        }
    return {"status": "AVAILABLE", "evidence": evidence.to_dict()}


def load_resume_evidence(
    candidate: Mapping[str, Any],
    *,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
) -> ExtractionResult:
    """Load actual resume content for a candidate profile.

    Local paths are canonical for JobQuest Resume Intelligence; Google
    Drive/Docs remains an opt-in legacy source for existing configurations.
    The candidate YAML profile is never used as a substitute for the resume
    document.  If ``candidate.resume`` is missing, this fails closed.
    """

    if not isinstance(candidate, Mapping):
        raise ResumeAccessError("INVALID_CANDIDATE", "candidate must be a mapping")
    section = candidate.get("candidate")
    if not isinstance(section, Mapping):
        section = candidate
    resume = section.get("resume")
    if not isinstance(resume, Mapping):
        resume = candidate.get("resume")
    if not isinstance(resume, Mapping):
        raise ResumeAccessError(
            "MISSING",
            "candidate.resume is required; the structured candidate profile "
            "is not a substitute for the resume document",
        )

    embedded = resume.get("text")
    if isinstance(embedded, str) and embedded.strip():
        text = _normalise_text(embedded)
        if not text.strip():
            raise ResumeAccessError(
                "EMPTY",
                "candidate.resume.text is empty after normalization",
            )
        identity = DocumentIdentity(
            provider="embedded_profile_text",
            file_id="candidate.resume.text",
            name="candidate.resume.text",
            mime_type="text/plain",
            sha256=_sha256(text.encode("utf-8")),
            version="embedded",
        )
        return ExtractionResult(
            text=text,
            status="EXTRACTED",
            source_type="EMBEDDED_PROFILE_TEXT",
            input_format="PLAIN_TEXT",
            identity=identity,
            structure=_plain_structure(text),
        )

    provider = str(resume.get("provider") or "").strip().lower()
    path_value = resume.get("path") or resume.get("file_path")
    file_id = resume.get("file_id") or resume.get("id")

    if provider in {"google_drive", "google_doc", "google_docs"}:
        if not file_id:
            raise ResumeAccessError(
                "MISSING",
                "candidate.resume.file_id is required for Google Drive/Docs",
            )
        return _load_drive(str(file_id), cache_dir=cache_dir)

    # Local is canonical for JobQuest Resume Intelligence. Google Drive/Docs
    # remains an opt-in legacy source for existing configurations.
    if provider in {"local", "file", "filesystem", ""}:
        path: Path | None = None
        if path_value:
            path = _resolve_local_path(path_value)
        elif file_id:
            path = _resolve_local_path(file_id)
        if path is None:
            raise ResumeAccessError(
                "MISSING",
                "candidate.resume.path (local) or candidate.resume.file_id "
                "(local path fallback) is required; the structured candidate "
                "profile is not a substitute for the resume document",
            )
        if not path.exists():
            raise ResumeAccessError(
                "NOT_FOUND",
                f"resume file not found: {path}. "
                "Set candidate.resume.path to the local DOCX (for example "
                "data/resume/current_resume.docx) or update the configured path.",
            )
        if not path.is_file():
            raise ResumeAccessError(
                "UNSUPPORTED",
                f"resume path is not a regular file: {path}. "
                "Configure candidate.resume.path to a local file.",
            )
        return _load_local(path, cache_dir=cache_dir)

    raise ResumeAccessError(
        "UNSUPPORTED",
        f"unsupported resume provider: {provider!r}",
    )