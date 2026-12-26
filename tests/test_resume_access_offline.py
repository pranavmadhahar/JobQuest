"""Offline tests for the shared resume access and extraction capability."""

from __future__ import annotations

import io
import json
import os
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import resume_access
from scripts.resume_access import (
    ResumeAccessError,
    discovery_resume_context,
    explicit_text_result,
    load_resume_evidence,
    load_resume_file,
)


def _write_docx(path: Path, *, heading: str = "Experience") -> Path:
    import docx

    document = docx.Document()
    document.add_heading("Candidate Resume", level=0)
    document.add_paragraph("Acme Engineer with Python and data experience.")
    document.add_heading(heading, level=1)
    document.add_paragraph("Built automated job discovery pipelines.")
    document.add_heading("Skills", level=1)
    document.add_paragraph("Python, data pipelines, and automation.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Skill"
    table.cell(0, 1).text = "Level"
    table.cell(1, 0).text = "Python"
    table.cell(1, 1).text = "Advanced"
    section = document.sections[0]
    section.header.paragraphs[0].text = "Confidential header"
    section.footer.paragraphs[0].text = "Confidential footer"
    path.write_bytes(b"")
    document.save(path)
    return path


def _minimal_pdf(text: str) -> bytes:
    """Build a one-page text PDF without external PDF libraries."""

    def stream(content: str) -> bytes:
        return content.encode("latin-1")

    content = (
        "BT /F1 12 Tf 72 720 Td 14 TL "
        f"({text.replace('(', r'\\(').replace(')', r'\\)')}) Tj ET"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream(content))).encode() + b" >>\nstream\n"
        + stream(content)
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode())
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_offset = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n"
        f"{xref_offset}\n%%EOF\n".encode()
    )
    return bytes(out)


def _write_pdf(path: Path, text: str = "Experience\nBuilt pipelines.") -> Path:
    path.write_bytes(_minimal_pdf(text))
    return path


def _candidate(path: Path) -> dict:
    return {
        "candidate": {
            "name": "Test Candidate",
            "resume": {
                "provider": "local",
                "path": str(path),
                "format": "auto",
            },
        }
    }


def test_plain_text_docx_and_pdf_extract_with_provenance(tmp_path: Path) -> None:
    text_path = tmp_path / "resume.txt"
    text_path.write_text("Name: Test Candidate\n\nExperience\nBuilt pipelines.\n", encoding="utf-8")
    docx_path = _write_docx(tmp_path / "resume.docx")
    pdf_path = _write_pdf(tmp_path / "resume.pdf")

    for path, expected_source, expected_format in (
        (text_path, "PLAIN_TEXT", "PLAIN_TEXT"),
        (docx_path, "LOCAL_DOCX", "DOCX"),
        (pdf_path, "LOCAL_PDF", "PDF"),
    ):
        result = load_resume_file(path)
        assert result.status == "EXTRACTED"
        assert result.source_type == expected_source
        assert result.input_format == expected_format
        assert result.text.strip()
        assert result.identity.sha256
        assert result.identity.size_bytes == path.stat().st_size
        assert result.structure.input_format == expected_format
        assert result.extractor in {"plain-text-v1", "python-docx-v1", "pypdf-v1"}
        assert "Built pipelines" in result.text or "Candidate Resume" in result.text


def test_docx_structure_counts_and_header_footer(tmp_path: Path) -> None:
    path = _write_docx(tmp_path / "resume.docx")
    result = load_resume_file(path)
    assert result.structure.paragraph_count >= 2
    assert result.structure.heading_count >= 2
    assert result.structure.table_count == 1
    assert result.structure.section_count == 1
    assert "Confidential header" in result.structure.header_footer_text
    assert "Confidential footer" in result.structure.header_footer_text


def test_pdf_page_count_and_text(tmp_path: Path) -> None:
    path = _write_pdf(tmp_path / "resume.pdf")
    result = load_resume_file(path)
    assert result.input_format == "PDF"
    assert result.structure.page_count == 1
    assert "Experience" in result.text
    assert any("layout" in warning.lower() for warning in result.structure.warnings)


def test_drive_google_doc_uses_existing_hermes_interface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake_api(*args: str) -> dict:
        calls.append(args)
        if args[:2] == ("drive", "get"):
            return {
                "mimeType": "application/vnd.google-apps.document",
                "name": "Candidate Resume",
                "size": "1234",
                "modifiedTime": "2026-01-02T03:04:05Z",
                "version": "7",
            }
        if args[:2] == ("docs", "get"):
            return {
                "body": "Experience\nBuilt pipelines with Python.",
                "tabs": [],
            }
        raise AssertionError(f"unexpected call: {args}")

    monkeypatch.setattr(resume_access, "_run_hermes_google_api", fake_api)
    result = load_resume_evidence(
        {
            "candidate": {
                "resume": {
                    "provider": "google_drive",
                    "file_id": "doc-file-id",
                }
            }
        },
        cache_dir=tmp_path / "cache",
    )
    assert result.status == "EXTRACTED"
    assert result.input_format == "PLAIN_TEXT"
    assert result.identity.provider == "google_drive"
    assert result.identity.file_id == "doc-file-id"
    assert result.identity.version == "7"
    assert "Built pipelines" in result.text
    assert any(call[:2] == ("docs", "get") for call in calls)
    assert not any(call[:2] == ("drive", "download") for call in calls)


def test_drive_docx_download_extracts_and_uses_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docx_bytes = _write_docx(tmp_path / "source.docx").read_bytes()

    def fake_api(*args: str) -> dict:
        if args[:2] == ("drive", "get"):
            return {
                "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "name": "Candidate Resume",
                "size": str(len(docx_bytes)),
                "modifiedTime": "2026-02-03T04:05:06Z",
                "version": "etag-9",
            }
        if args[:2] == ("drive", "download"):
            output = Path(args[-1])
            output.write_bytes(docx_bytes)
            return {}
        raise AssertionError(f"unexpected call: {args}")

    monkeypatch.setattr(resume_access, "_run_hermes_google_api", fake_api)
    result = load_resume_evidence(
        {
            "candidate": {
                "resume": {
                    "provider": "google_drive",
                    "file_id": "docx-file-id",
                }
            }
        }
    )
    assert result.status == "EXTRACTED"
    assert result.input_format == "DOCX"
    assert result.identity.provider == "google_drive"
    assert result.identity.file_id == "docx-file-id"
    assert result.identity.version == "etag-9"
    assert result.identity.size_bytes == len(docx_bytes)
    assert "Candidate Resume" in result.text


def test_drive_auth_failure_maps_to_auth_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Keep the test independent of the ambient HERMES_HOME: the project-owned
    # script path must exist before the subprocess boundary is exercised.
    script = tmp_path / "google_api.py"
    script.write_text("# test double\n", encoding="utf-8")
    monkeypatch.setenv("JOBQUEST_HERMES_GOOGLE_API", str(script))
    completed = subprocess.CompletedProcess(
        args=["fake"],
        returncode=1,
        stdout="",
        stderr="Error 401: invalid_grant: Token has been expired or revoked",
    )

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return completed

    monkeypatch.setattr(resume_access.subprocess, "run", fake_run)
    with pytest.raises(ResumeAccessError) as excinfo:
        resume_access._run_hermes_google_api("drive", "get", "file-id")
    assert excinfo.value.status == "AUTH_FAILED"
    assert "expired or revoked" in str(excinfo.value)


def test_drive_missing_file_maps_to_not_found(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = tmp_path / "google_api.py"
    script.write_text("# test double\n", encoding="utf-8")
    monkeypatch.setenv("JOBQUEST_HERMES_GOOGLE_API", str(script))
    completed = subprocess.CompletedProcess(
        args=["fake"],
        returncode=1,
        stdout="",
        stderr="404: File not found",
    )

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return completed

    monkeypatch.setattr(resume_access.subprocess, "run", fake_run)
    with pytest.raises(ResumeAccessError) as excinfo:
        resume_access._run_hermes_google_api("drive", "get", "missing-id")
    assert excinfo.value.status == "NOT_FOUND"


def test_drive_unsupported_mime_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_api(*args: str) -> dict:
        if args[:2] == ("drive", "get"):
            return {"mimeType": "application/zip", "name": "resume.zip"}
        raise AssertionError(f"unexpected call: {args}")

    monkeypatch.setattr(resume_access, "_run_hermes_google_api", fake_api)
    with pytest.raises(ResumeAccessError) as excinfo:
        load_resume_evidence(
            {
                "candidate": {
                    "resume": {
                        "provider": "google_drive",
                        "file_id": "zip-id",
                    }
                }
            }
        )
    assert excinfo.value.status == "UNSUPPORTED"


def test_missing_local_file_and_corrupt_docx_fail_closed(tmp_path: Path) -> None:
    with pytest.raises(ResumeAccessError) as excinfo:
        load_resume_file(tmp_path / "missing.txt")
    assert excinfo.value.status == "NOT_FOUND"

    corrupt = tmp_path / "resume.docx"
    corrupt.write_bytes(b"not a zip")
    with pytest.raises(ResumeAccessError) as corrupt_error:
        load_resume_file(corrupt)
    assert corrupt_error.value.status == "CORRUPTED"


def test_relative_local_resume_path_resolves_against_project_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resume_access, "PROJECT_ROOT", tmp_path)
    (tmp_path / "resume").mkdir()
    docx = _write_docx(tmp_path / "resume" / "current_resume.docx")
    result = load_resume_file("resume/current_resume.docx", cache_dir=tmp_path / "cache")
    assert result.status == "EXTRACTED"
    assert result.input_format == "DOCX"
    assert result.identity.provider == "local"
    assert result.identity.file_id == str(docx.resolve())
    assert "Candidate Resume" in result.text


def test_relative_missing_local_resume_path_reports_resolved_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resume_access, "PROJECT_ROOT", tmp_path)
    missing = tmp_path / "resume" / "missing.docx"
    with pytest.raises(ResumeAccessError) as excinfo:
        load_resume_evidence(
            {"candidate": {"resume": {"provider": "local", "path": "resume/missing.docx"}}},
            cache_dir=tmp_path / "cache",
        )
    assert excinfo.value.status == "NOT_FOUND"
    assert str(missing.resolve()) in str(excinfo.value)


def test_relative_corrupt_local_resume_path_reports_resolved_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(resume_access, "PROJECT_ROOT", tmp_path)
    (tmp_path / "resume").mkdir()
    corrupt = tmp_path / "resume" / "bad.docx"
    corrupt.write_bytes(b"not a zip")
    with pytest.raises(ResumeAccessError) as excinfo:
        load_resume_evidence(
            {"candidate": {"resume": {"provider": "local", "path": "resume/bad.docx"}}},
            cache_dir=tmp_path / "cache",
        )
    assert excinfo.value.status == "CORRUPTED"
    assert str(corrupt.resolve()) in str(excinfo.value)


def test_unreadable_local_resume_path_fails_closed(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can read mode-000 files")
    path = _write_docx(tmp_path / "resume.docx")
    path.chmod(0)
    try:
        with pytest.raises(ResumeAccessError) as excinfo:
            load_resume_file(path)
        assert excinfo.value.status == "FETCH_FAILED"
        assert "could not read resume file" in str(excinfo.value)
    finally:
        path.chmod(0o600)


def test_empty_inputs_fail_closed(tmp_path: Path) -> None:
    empty_text = tmp_path / "empty.txt"
    empty_text.write_text("   \n\t\n", encoding="utf-8")
    with pytest.raises(ResumeAccessError) as excinfo:
        load_resume_file(empty_text)
    assert excinfo.value.status == "EMPTY"

    empty_pdf = tmp_path / "empty.pdf"
    empty_pdf.write_bytes(_minimal_pdf(""))
    with pytest.raises(ResumeAccessError) as pdf_error:
        load_resume_file(empty_pdf)
    assert pdf_error.value.status == "EMPTY"

    with pytest.raises(ResumeAccessError) as text_error:
        explicit_text_result("  \n ")
    assert text_error.value.status == "EMPTY"


def test_cache_reuses_unchanged_document_and_reextracts_changed_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "resume.txt"
    path.write_text("Experience\nFirst version.\n", encoding="utf-8")
    cache_dir = tmp_path / "cache"
    calls: list[str] = []
    original = resume_access._extract_bytes

    def counting_extract(*args: object, **kwargs: object):
        calls.append("extract")
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(resume_access, "_extract_bytes", counting_extract)

    first = load_resume_file(path, cache_dir=cache_dir)
    assert len(calls) == 1
    second = load_resume_file(path, cache_dir=cache_dir)
    assert len(calls) == 1
    assert first.cache_key == second.cache_key
    assert first.text == second.text

    path.write_text("Experience\nSecond version.\n", encoding="utf-8")
    third = load_resume_file(path, cache_dir=cache_dir)
    assert len(calls) == 2
    assert third.cache_key != first.cache_key
    assert "Second version" in third.text


def test_candidate_profile_local_resume_is_used_not_profile_only(tmp_path: Path) -> None:
    path = _write_docx(tmp_path / "resume.docx")
    candidate = _candidate(path)
    result = load_resume_evidence(candidate)
    assert result.status == "EXTRACTED"
    assert result.input_format == "DOCX"
    assert result.identity.provider == "local"
    assert result.identity.file_id == str(path)
    assert "Candidate Resume" in result.text


def test_missing_candidate_resume_fails_closed() -> None:
    with pytest.raises(ResumeAccessError) as excinfo:
        load_resume_evidence({"candidate": {"name": "No resume"}})
    assert excinfo.value.status == "MISSING"
    assert "structured candidate profile" in str(excinfo.value)


def test_explicit_text_result_is_normalised_and_has_identity() -> None:
    result = explicit_text_result("  Experience\n  Built pipelines.  \n")
    assert result.input_format == "PLAIN_TEXT"
    assert result.source_type == "PLAIN_TEXT"
    assert result.text.strip().startswith("Experience")
    assert "Built pipelines." in result.text
    assert result.identity.provider == "explicit_text"
    assert result.identity.sha256
    assert result.structure.paragraph_count >= 1


def test_cache_payload_roundtrip_is_valid_json(tmp_path: Path) -> None:
    path = tmp_path / "resume.txt"
    path.write_text("Experience\nCached.\n", encoding="utf-8")
    result = load_resume_file(path, cache_dir=tmp_path / "cache")
    payload_path = tmp_path / "cache" / f"{result.cache_key}.json"
    assert payload_path.is_file()
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["key"] == result.cache_key
    assert payload["extraction_status"] == "EXTRACTED"
    assert payload["identity"]["sha256"] == result.identity.sha256


def test_discovery_resume_context_is_non_fatal_and_distinguishes_profile(
    tmp_path: Path,
) -> None:
    docx_path = _write_docx(tmp_path / "resume.docx")
    available = discovery_resume_context(
        _candidate(docx_path),
        cache_dir=tmp_path / "cache",
    )
    assert available["status"] == "AVAILABLE"
    assert "error" not in available
    assert "Candidate Resume" in available["evidence"]["text"]
    assert available["evidence"]["identity"]["provider"] == "local"

    missing = discovery_resume_context(
        {
            "candidate": {
                "resume": {
                    "provider": "local",
                    "path": str(tmp_path / "missing.txt"),
                }
            }
        },
        cache_dir=tmp_path / "cache",
    )
    assert missing["status"] == "UNAVAILABLE"
    assert missing["error"]["status"] == "NOT_FOUND"
    assert "evidence" not in missing