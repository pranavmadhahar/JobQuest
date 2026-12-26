"""Offline acceptance tests for approved Gmail report artifacts (Phase 2)."""

from __future__ import annotations

import base64
import hashlib
import email
from email import policy
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest
from openpyxl import Workbook

import scripts.gmail_artifact as artifact_module
from scripts.gmail import (
    default_gmail_state,
    dry_run_gmail_report,
    load_gmail_state,
    report_digest,
    save_gmail_state,
    send_gmail_report,
)
from scripts.gmail_api import GMAIL_REQUIRED_SCOPES, GmailApiSender
from scripts.gmail_ledger import GmailLedger, gmail_ledger_path
from scripts.gmail_workbook import XLSX_MIME_TYPE
from scripts.jobquest_sheets import TRACKER_HEADERS
from scripts.reporting import TRACKER_V2_HEADERS

TEST_RECIPIENT = "approved-recipient@example.com"
TEST_SENDER = "sender@example.com"
REPO_ROOT = Path(__file__).resolve().parents[1]
D1_PATH = (
    REPO_ROOT
    / "reports"
    / "JobQuest_Control_Discovery_Page2_20261221t123000z_D1_fixed.xlsx"
)
D1_RUN_ID = "jq-e2e-20261221t123000z"


@pytest.fixture(autouse=True)
def _configured_gmail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    monkeypatch.setattr(artifact_module, "DEFAULT_REPORTS_ROOT", tmp_path)
    return tmp_path


def _row(
    *,
    opportunity_id: str = "opp_artifact",
    verification: str = "verified",
    recommendation: str = "Recommended",
    evaluation: str = "Final",
    job_url: str = "https://example.com/jobs/artifact",
) -> list[Any]:
    row: list[Any] = [None] * 32
    row[0] = opportunity_id
    row[1] = "Artifact Engineer"
    row[2] = "Artifact Company"
    row[3] = "Remote"
    row[4] = "Full-time"
    row[10] = job_url
    row[11] = verification
    row[27] = "Strong Match"
    row[29] = recommendation
    row[30] = "Direct employer"
    row[31] = evaluation
    return row


def _row22() -> list[Any]:
    return _row()[:22]


def _write_artifact(
    path: Path,
    rows: list[list[Any]],
    *,
    run_id: str = "run-artifact",
    include_generated: bool = True,
    include_run_id: bool = True,
    headers: list[str] | tuple[str, ...] = TRACKER_V2_HEADERS,
    include_summary: bool = True,
) -> Path:
    workbook = Workbook()
    worksheet = workbook.active
    assert worksheet is not None
    worksheet.title = "Tracker"
    worksheet.append(list(headers))
    for row in rows:
        worksheet.append(row)
    if include_summary:
        summary = workbook.create_sheet("Run Summary")
        summary.append(["Field", "Value"])
        if include_run_id:
            summary.append(["Run ID", run_id])
        if include_generated:
            summary.append(["Generated At", "2026-12-21T00:00:00+00:00"])
    workbook.save(path)
    return path


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _artifact(path: Path, *, run_id: str = "run-artifact", sha256: str | None = None) -> dict[str, str]:
    return {
        "path": path.name,
        "sha256": sha256 or _sha256(path),
        "run_id": run_id,
    }


def _enabled_state(path: Path) -> None:
    state = default_gmail_state()
    state.enabled = True
    state.recipient = TEST_RECIPIENT
    save_gmail_state(path, state)


class _RecordingSender:
    def __init__(
        self,
        *,
        corrupt_field: str | None = None,
        missing_attachment: bool = False,
        wrong_correlation: str | None = None,
    ) -> None:
        self.messages: list[dict[str, Any]] = []
        self.calls = 0
        self.corrupt_field = corrupt_field
        self.missing_attachment = missing_attachment
        self.wrong_correlation = wrong_correlation

    def assert_sender_ready(self) -> str:
        return TEST_SENDER

    def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
        self.calls += 1
        self.messages.append(dict(message))
        return {"status": "sent", "message_id": "msg-artifact"}

    def read_back(self, context: Mapping[str, Any]) -> dict[str, Any] | None:
        if not self.messages:
            return None
        attachment = dict(self.messages[0]["attachment"])
        data = attachment["data"]
        actual = {
            "filename": attachment["filename"],
            "content_type": attachment["content_type"],
            "byte_length": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        if self.corrupt_field == "filename":
            actual["filename"] = "other.xlsx"
        elif self.corrupt_field == "content_type":
            actual["content_type"] = "application/json"
        elif self.corrupt_field == "byte_length":
            actual["byte_length"] = len(data) + 1
        elif self.corrupt_field == "sha256":
            actual["sha256"] = hashlib.sha256(b"wrong").hexdigest()
        if self.missing_attachment:
            actual = None  # type: ignore[assignment]
        send_id = context.get("send_id")
        run_id = context.get("run_id")
        report_hash = context.get("report_hash")
        if self.wrong_correlation == "send_id":
            send_id = "wrong-send-id"
        elif self.wrong_correlation == "run_id":
            run_id = "wrong-run-id"
        elif self.wrong_correlation == "report_hash":
            report_hash = "wrong-report-hash"
        result = {
            "status": "sent",
            "message_id": "msg-artifact",
            "send_id": send_id,
            "run_id": run_id,
            "report_hash": report_hash,
        }
        if actual is not None:
            result["attachment"] = actual
        else:
            result["attachment"] = None
        return result


def _send(
    *,
    state_path: Path,
    artifact: Mapping[str, str],
    sender: _RecordingSender | None = None,
    send_authorized: bool = True,
) -> tuple[Any, _RecordingSender]:
    if sender is None:
        sender = _RecordingSender()
    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id="run-artifact",
        run_number=1,
        sender=sender,
        send_authorized=send_authorized,
        artifact=artifact,
    )
    return result, sender


def test_valid_artifact_attaches_exact_bytes_and_binds_ledger(tmp_path: Path) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result, sender = _send(
        state_path=state_path,
        artifact=_artifact(path),
        sender=sender,
    )

    assert result.status == "Sent"
    assert sender.calls == 1
    assert sender.messages[0]["attachment"]["data"] == path.read_bytes()
    assert sender.messages[0]["attachment"]["filename"] == path.name
    assert sender.messages[0]["attachment"]["content_type"] == XLSX_MIME_TYPE

    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert [entry["event"] for entry in entries] == ["intent", "sent"]
    binding = artifact_module.load_artifact_report(_artifact(path), run_number=1)
    for entry in entries:
        assert entry["report_hash"] == report_digest(binding.envelope)
        assert entry["artifact"]["path"] == path.name
        assert entry["artifact"]["filename"] == path.name
        assert entry["artifact"]["sha256"] == _sha256(path)
        assert entry["artifact"]["size"] == path.stat().st_size
        assert entry["artifact"]["run_id"] == "run-artifact"
        assert entry["attachment"]["filename"] == path.name
        assert entry["attachment"]["content_type"] == XLSX_MIME_TYPE
        assert entry["attachment"]["byte_length"] == path.stat().st_size
        assert entry["attachment"]["sha256"] == _sha256(path)
    assert entries[0]["report_hash"] != _sha256(path)


def test_invalid_artifacts_are_denied_before_sender_or_ledger(
    tmp_path: Path,
) -> None:
    cases = {
        "sha_mismatch": lambda directory: (
            _write_artifact(directory / "report.xlsx", [_row()]),
            "0" * 64,
            "run-artifact",
        ),
        "invalid_filename": lambda directory: (
            _write_artifact(directory / "bad name.xlsx", [_row()]),
            None,
            "run-artifact",
        ),
        "path_traversal": lambda directory: (
            _write_artifact(directory / "inside.xlsx", [_row()]),
            None,
            "run-artifact",
        ),
        "invalid_hash": lambda directory: (
            _write_artifact(directory / "report.xlsx", [_row()]),
            "xyz",
            "run-artifact",
        ),
        "invalid_xlsx": lambda directory: (
            lambda path: (
                path.write_text("not a workbook", encoding="utf-8"),
                (path, None, "run-artifact"),
            )[1]
        )(directory / "not.xlsx"),
        "missing_summary": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row()],
                include_summary=False,
            ),
            None,
            "run-artifact",
        ),
        "missing_run_id": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row()],
                include_run_id=False,
            ),
            None,
            "run-artifact",
        ),
        "missing_generated": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row()],
                include_generated=False,
            ),
            None,
            "run-artifact",
        ),
        "missing_recommended": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row(recommendation="Not Recommended")],
            ),
            None,
            "run-artifact",
        ),
        "non_final_recommended": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row(evaluation="Preliminary")],
            ),
            None,
            "run-artifact",
        ),
        "not_checked_url": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row(verification="not_checked")],
            ),
            None,
            "run-artifact",
        ),
        "22_columns": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row22()],
                headers=TRACKER_HEADERS,
            ),
            None,
            "run-artifact",
        ),
        "extra_header": lambda directory: (
            _write_artifact(
                directory / "report.xlsx",
                [_row() + [None]],
                headers=list(TRACKER_V2_HEADERS) + ["Extra"],
            ),
            None,
            "run-artifact",
        ),
    }

    for case, factory in cases.items():
        path, sha_override, run_id = factory(tmp_path)
        if case == "path_traversal":
            artifact = {
                "path": f"../{tmp_path.name}/{path.name}",
                "sha256": _sha256(path),
                "run_id": run_id,
            }
        else:
            artifact = _artifact(
                path,
                run_id=run_id,
                sha256=sha_override,
            )
        state_path = tmp_path / f"state-{case}.json"
        _enabled_state(state_path)
        before = state_path.read_bytes()
        sender = _RecordingSender()

        result, _ = _send(
            state_path=state_path,
            artifact=artifact,
            sender=sender,
        )

        assert result.status == "Denied", case
        assert sender.calls == 0, case
        assert not gmail_ledger_path(state_path).exists(), case
        assert state_path.read_bytes() == before, case


def test_oversized_artifact_is_denied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_module, "MAX_GMAIL_ARTIFACT_BYTES", 1024)
    path = _write_artifact(tmp_path / "large.xlsx", [_row() for _ in range(40)])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result, _ = _send(state_path=state_path, artifact=_artifact(path), sender=sender)

    assert result.status == "Denied"
    assert "too large" in result.message
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()


def test_symlink_file_and_symlink_directory_are_denied(tmp_path: Path) -> None:
    target = _write_artifact(tmp_path / "target.xlsx", [_row()])
    link = tmp_path / "link.xlsx"
    link.symlink_to(target)
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result, _ = _send(
        state_path=state_path,
        artifact=_artifact(link),
        sender=sender,
    )
    assert result.status == "Denied"
    assert "symlink" in result.message
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()

    outside_dir = tmp_path.parent / f"outside-{tmp_path.name}"
    outside_dir.mkdir(exist_ok=True)
    outside_target = _write_artifact(outside_dir / "target.xlsx", [_row()])
    directory_link = tmp_path / "linked"
    directory_link.symlink_to(outside_dir, target_is_directory=True)
    state_path2 = tmp_path / "gmail-state2.json"
    _enabled_state(state_path2)
    sender2 = _RecordingSender()
    result2, _ = _send(
        state_path=state_path2,
        artifact={
            "path": str(directory_link / "target.xlsx"),
            "sha256": _sha256(outside_target),
            "run_id": "run-artifact",
        },
        sender=sender2,
    )
    assert result2.status == "Denied"
    assert "symlink" in result2.message or "outside" in result2.message
    assert sender2.calls == 0
    assert not gmail_ledger_path(state_path2).exists()


def test_outside_root_and_non_regular_artifacts_are_denied(tmp_path: Path) -> None:
    outside_dir = tmp_path.parent / f"outside-artifacts-{tmp_path.name}"
    outside_dir.mkdir(exist_ok=True)
    outside = _write_artifact(outside_dir / "outside.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result, _ = _send(
        state_path=state_path,
        artifact={
            "path": str(outside),
            "sha256": _sha256(outside),
            "run_id": "run-artifact",
        },
        sender=sender,
    )
    assert result.status == "Denied"
    assert "outside" in result.message
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()

    directory = tmp_path / "directory.xlsx"
    directory.mkdir()
    state_path2 = tmp_path / "gmail-state2.json"
    _enabled_state(state_path2)
    sender2 = _RecordingSender()
    result2, _ = _send(
        state_path=state_path2,
        artifact={
            "path": "directory.xlsx",
            "sha256": "0" * 64,
            "run_id": "run-artifact",
        },
        sender=sender2,
    )
    assert result2.status == "Denied"
    assert "regular file" in result2.message
    assert sender2.calls == 0
    assert not gmail_ledger_path(state_path2).exists()


def test_d1_remains_ineligible_for_unverified_recommended_row(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(artifact_module, "DEFAULT_REPORTS_ROOT", REPO_ROOT / "reports")
    assert D1_PATH.is_file()
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result, _ = _send(
        state_path=state_path,
        artifact={
            "path": str(D1_PATH),
            "sha256": _sha256(D1_PATH),
            "run_id": D1_RUN_ID,
        },
        sender=sender,
    )

    assert result.status == "Denied"
    assert "not 'verified'" in result.message
    assert "URL Verification Status" in result.message
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()


@pytest.mark.parametrize(
    "corrupt_field",
    ["filename", "content_type", "byte_length", "sha256"],
)
def test_read_back_attachment_mismatch_is_uncertain(
    tmp_path: Path,
    corrupt_field: str,
) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender(corrupt_field=corrupt_field)

    result, _ = _send(state_path=state_path, artifact=_artifact(path), sender=sender)

    assert result.status == "Uncertain"
    assert sender.calls == 1
    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert entries[-1]["event"] == "uncertain"
    assert entries[-1]["attachment"]["sha256"] == _sha256(path)
    assert entries[-1]["artifact"]["sha256"] == _sha256(path)
    state = load_gmail_state(state_path)
    assert state.uncertain_run_id == "run-artifact"


def test_read_back_missing_attachment_is_uncertain(tmp_path: Path) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender(missing_attachment=True)

    result, _ = _send(state_path=state_path, artifact=_artifact(path), sender=sender)

    assert result.status == "Uncertain"
    assert sender.calls == 1
    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert entries[-1]["event"] == "uncertain"


@pytest.mark.parametrize("wrong_correlation", ["send_id", "run_id", "report_hash"])
def test_read_back_correlation_mismatch_is_uncertain(
    tmp_path: Path,
    wrong_correlation: str,
) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender(wrong_correlation=wrong_correlation)

    result, _ = _send(state_path=state_path, artifact=_artifact(path), sender=sender)

    assert result.status == "Uncertain"
    assert sender.calls == 1
    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert entries[-1]["event"] == "uncertain"


def test_unauthorized_artifact_send_is_denied_without_side_effects(
    tmp_path: Path,
) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result, _ = _send(
        state_path=state_path,
        artifact=_artifact(path),
        sender=sender,
        send_authorized=False,
    )

    assert result.status == "Denied"
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_dry_run_artifact_requires_global_enabled_and_is_non_mutating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    artifact = _artifact(path)

    dry = dry_run_gmail_report(
        None,
        state_path=state_path,
        run_id="run-artifact",
        run_number=1,
        artifact=artifact,
    )
    assert dry.would_send is True
    assert dry.status == "DryRun"
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before

    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "false")
    blocked = dry_run_gmail_report(
        None,
        state_path=state_path,
        run_id="run-artifact",
        run_number=1,
        artifact=artifact,
    )
    assert blocked.would_send is False
    assert blocked.status == "Denied"
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_dry_run_invalid_artifact_is_denied(tmp_path: Path) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row(verification="not_checked")])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)

    dry = dry_run_gmail_report(
        None,
        state_path=state_path,
        run_id="run-artifact",
        run_number=1,
        artifact=_artifact(path),
    )

    assert dry.would_send is False
    assert dry.status == "Denied"
    assert "not 'verified'" in dry.message


class _FullFakeMessages:
    def __init__(self, service: "_FullFakeService") -> None:
        self.service = service

    def send(
        self,
        userId: str | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> SimpleNamespace:
        assert body is not None
        raw = body["raw"]
        padding = "=" * (-len(raw) % 4)
        message = email.message_from_bytes(
            base64.urlsafe_b64decode(raw + padding),
            policy=policy.default,
        )
        message_id = f"msg-{len(self.service.messages) + 1}"
        self.service.messages[message_id] = message
        return SimpleNamespace(
            execute=lambda: {"id": message_id, "threadId": "thread-full"}
        )

    def get(
        self,
        userId: str | None = None,
        id: str | None = None,
        format: str | None = None,
    ) -> SimpleNamespace:
        assert id is not None
        message = self.service.messages[id]
        return SimpleNamespace(
            execute=lambda: {
                "id": id,
                "payload": _gmail_api_payload(message),
            }
        )


class _FullFakeService:
    def __init__(self) -> None:
        self.messages: dict[str, EmailMessage] = {}

    def users(self) -> "_FullFakeUsers":
        return _FullFakeUsers(self)


class _FullFakeUsers:
    def __init__(self, service: "_FullFakeService") -> None:
        self.service = service

    def getProfile(self, userId: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(
            execute=lambda: {"emailAddress": TEST_SENDER}
        )

    def messages(self) -> _FullFakeMessages:
        return _FullFakeMessages(self.service)


def _gmail_api_payload(message: EmailMessage) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if not filename:
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, (bytes, bytearray)):
            payload = b""
        payload = bytes(payload)
        parts.append(
            {
                "filename": filename,
                "mimeType": part.get_content_type(),
                "body": {
                    "size": len(payload),
                    "data": base64.urlsafe_b64encode(payload)
                    .decode("ascii")
                    .rstrip("="),
                },
            }
        )
    headers = [
        {"name": name, "value": value}
        for name, value in message.items()
        if name.lower() not in {"mime-version", "content-type"}
    ]
    return {
        "mimeType": message.get_content_type(),
        "headers": headers,
        "parts": parts,
    }


def test_gmail_api_read_back_verifies_full_attachment_metadata(tmp_path: Path) -> None:
    path = _write_artifact(tmp_path / "approved.xlsx", [_row()])
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    service = _FullFakeService()
    sender = GmailApiSender(
        SimpleNamespace(scopes=GMAIL_REQUIRED_SCOPES),
        expected_account=TEST_SENDER,
        service_factory=lambda: service,
    )

    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id="run-artifact",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
        artifact=_artifact(path),
    )

    assert result.status == "Sent"
    assert result.message_id == "msg-1"
    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert [entry["event"] for entry in entries] == ["intent", "sent"]
    assert entries[1]["attachment"]["sha256"] == _sha256(path)
    assert entries[1]["attachment"]["byte_length"] == path.stat().st_size