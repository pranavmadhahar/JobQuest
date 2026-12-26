"""Focused offline tests for the Excel Gmail report attachment."""

from __future__ import annotations

import base64
import email
import zipfile
from email import policy
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest
from openpyxl import load_workbook

from scripts.gmail import (
    GmailValidationError,
    build_gmail_report,
    send_gmail_report,
    validate_report_content,
)
from scripts.gmail_api import GmailApiSender, GmailTransportError, GMAIL_REQUIRED_SCOPES
from scripts.gmail_ledger import GmailLedger, gmail_ledger_path
from scripts.gmail_workbook import XLSX_MIME_TYPE, build_gmail_attachment
from scripts.jobquest_sheets import TRACKER_HEADERS
from scripts.pipeline import PipelineDependencies, _attempt_gmail


TEST_RECIPIENT = "approved-recipient@example.com"
TEST_SENDER = "sender@example.com"


@pytest.fixture(autouse=True)
def _configured_gmail_recipient(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    return TEST_RECIPIENT


def _row() -> list[Any]:
    row: list[Any] = [None] * 22
    row[0] = "opp_xlsx"
    row[1] = "Full Stack Developer"
    row[2] = "Mobile Programming LLC"
    row[3] = "Chennai"
    row[4] = "Hybrid"
    row[10] = "https://example.com/jobs/xlsx"
    row[11] = "verified"
    row[12] = "2026-12-13T00:00:00+00:00"
    row[14] = "High"
    row[15] = "Strong"
    row[16] = "Strong Match"
    return row


def _pipeline_row() -> list[Any]:
    row = _row() + [None] * 10
    row[27] = "Strong Match"
    row[29] = "Recommended"
    row[30] = "Job-board publisher"
    row[31] = "Final"
    return row


def _report() -> dict[str, Any]:
    return {
        "run_id": "run-xlsx",
        "run_status": "Completed",
        "run_number": 1,
        "generated_at": "2026-12-13T20:30:00+00:00",
        "recommendations": [
            {
                "job_title": "Full Stack Developer",
                "company": "Mobile Programming LLC",
                "location": "Chennai",
                "job_url": "https://example.com/jobs/xlsx",
                "url_verification_status": "verified",
                "overall_suitability": "Strong Match",
                "recommendation": "Recommended",
                "employer_attribution": "Job-board publisher",
                "evaluation_status": "Final",
            }
        ],
        "tracker_rows": [_row()],
        "session_finding_count": 1,
    }


def _attachment(report: dict[str, Any] | None = None) -> dict[str, Any]:
    return build_gmail_attachment(report or _report(), run_id="run-xlsx")


class _FakeService:
    def __init__(self) -> None:
        self.messages = _Messages()

    def users(self) -> "_Users":
        return _Users(self.messages)


class _Users:
    def __init__(self, messages: "_Messages") -> None:
        self._messages = messages

    def __call__(self) -> "_Users":
        return self

    def getProfile(self, userId: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(
            execute=lambda: {"emailAddress": TEST_SENDER}
        )

    def messages(self) -> "_Messages":
        return self._messages

    def users(self) -> "_Users":
        return self


class _Messages:
    def __init__(self) -> None:
        self.sent_raw: str | None = None

    def send(
        self, userId: str | None = None, body: Mapping[str, Any] | None = None
    ) -> SimpleNamespace:
        assert body is not None
        self.sent_raw = body["raw"]
        return SimpleNamespace(
            execute=lambda: {"id": "msg-xlsx", "threadId": "thread-xlsx"}
        )


def _sender(service: _FakeService) -> GmailApiSender:
    return GmailApiSender(
        SimpleNamespace(scopes=GMAIL_REQUIRED_SCOPES),
        expected_account=TEST_SENDER,
        service_factory=lambda: service,
        scopes=GMAIL_REQUIRED_SCOPES,
    )


def test_xlsx_has_exact_headers_and_row_values() -> None:
    report = _report()
    attachment = _attachment(report)

    assert attachment["filename"] == "JobQuest_Report_run-xlsx.xlsx"
    assert attachment["content_type"] == XLSX_MIME_TYPE
    data = attachment["data"]
    assert isinstance(data, bytes)
    assert data.startswith(b"PK\x03\x04")
    with zipfile.ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None

    workbook = load_workbook(BytesIO(data), data_only=True)
    worksheet = workbook["Tracker"]
    headers = [cell.value for cell in worksheet[1]]
    assert headers == list(TRACKER_HEADERS)
    values = [cell.value for cell in worksheet[2]]
    assert ["" if value is None else value for value in values] == [
        "" if value is None else value for value in _row()
    ]


def test_build_gmail_report_projects_v2_to_base_22() -> None:
    result = {
        "run_id": "run-project",
        "status": "Completed",
        "generated_at": "2026-12-13T20:30:00+00:00",
        "tracker_rows": [_pipeline_row()],
    }

    report = build_gmail_report(result, run_number=1)

    assert len(report["tracker_rows"][0]) == len(TRACKER_HEADERS) == 22
    assert report["tracker_rows"] == [_row()]
    assert report["recommendations"][0]["evaluation_status"] == "Final"


def test_encoded_message_has_short_body_and_correct_attachment() -> None:
    service = _FakeService()
    sender = _sender(service)
    report = _report()
    attachment = _attachment(report)

    raw = sender._encode_message(
        {
            "to": TEST_RECIPIENT,
            "run_id": "run-xlsx",
            "report_hash": "report-hash",
            "send_id": "gmail-001",
            "report": report,
            "attachment": attachment,
        }
    )
    message = email.message_from_bytes(
        base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)),
        policy=policy.default,
    )

    assert message["To"] == TEST_RECIPIENT
    assert message["From"] == TEST_SENDER
    assert message["Subject"] == "JobQuest report gmail-001 run-xlsx"
    assert message["Cc"] is None
    assert message["Bcc"] is None
    assert message.get_content_type() == "multipart/mixed"

    body = message.get_body(preferencelist=("plain",))
    assert body is not None
    body_text = body.get_content()
    assert "run run-xlsx" in body_text
    assert "Excel workbook" in body_text
    assert "Recommended jobs: 1" in body_text
    assert '"run_id"' not in body_text
    assert "report_hash" not in body_text

    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    attachment_part = attachments[0]
    assert attachment_part.get_filename() == "JobQuest_Report_run-xlsx.xlsx"
    assert attachment_part.get_content_type() == XLSX_MIME_TYPE
    assert attachment_part.get_payload(decode=True) == attachment["data"]


def test_transport_requires_configured_recipient_and_rejects_mismatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sender = _sender(_FakeService())
    report = _report()
    attachment = _attachment(report)
    base = {
        "run_id": "run-xlsx",
        "report_hash": "report-hash",
        "send_id": "gmail-001",
        "report": report,
        "attachment": attachment,
    }

    monkeypatch.delenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", raising=False)
    with pytest.raises(GmailTransportError, match="approved recipient is required"):
        sender._encode_message({**base, "to": TEST_RECIPIENT})

    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", "not-an-email")
    with pytest.raises(GmailTransportError, match="not configured or valid"):
        sender._encode_message({**base, "to": TEST_RECIPIENT})

    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    with pytest.raises(GmailTransportError, match="restricted to the configured"):
        sender._encode_message({**base, "to": "someone-else@example.com"})
    with pytest.raises(GmailTransportError, match="restricted to the configured"):
        sender._encode_message(base)

    raw = sender._encode_message({**base, "to": TEST_RECIPIENT})
    assert raw


def test_sender_requires_excel_attachment_and_rejects_wrong_mime() -> None:
    sender = _sender(_FakeService())
    report = _report()

    with pytest.raises(GmailTransportError, match="Excel workbook attachment"):
        sender._encode_message(
            {
                "to": TEST_RECIPIENT,
                "run_id": "run-xlsx",
                "report": report,
            }
        )

    bad = _attachment(report)
    bad["content_type"] = "application/json"
    with pytest.raises(GmailTransportError, match="MIME type"):
        sender._encode_message(
            {
                "to": TEST_RECIPIENT,
                "run_id": "run-xlsx",
                "report": report,
                "attachment": bad,
            }
        )


class _RecordingSender:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.calls = 0

    def assert_sender_ready(self) -> str:
        return TEST_SENDER

    def send(self, message: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        self.messages.append(message)
        return {"status": "sent", "message_id": "msg-xlsx"}

    def read_back(self, context: dict[str, Any]) -> dict[str, Any] | None:
        return {
            "status": "sent",
            "message_id": "msg-xlsx",
            "send_id": context.get("send_id"),
            "run_id": context.get("run_id"),
            "report_hash": context.get("report_hash"),
        }


def _enabled_state(path: Path) -> None:
    from scripts.gmail import default_gmail_state, save_gmail_state

    state = default_gmail_state()
    state.enabled = True
    state.recipient = TEST_RECIPIENT
    save_gmail_state(path, state)


def test_send_uses_attachment_and_reconciles_once(tmp_path: Path) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(),
        state_path=state_path,
        run_id="run-xlsx",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )

    assert result.status == "Sent"
    assert sender.calls == 1
    message = sender.messages[0]
    assert isinstance(message["attachment"], dict)
    assert message["attachment"]["filename"] == "JobQuest_Report_run-xlsx.xlsx"
    assert message["attachment"]["content_type"] == XLSX_MIME_TYPE

    entries = GmailLedger(gmail_ledger_path(state_path)).read()
    assert len(entries) == 2
    assert entries[0]["event"] == "intent"
    assert entries[1]["event"] == "sent"
    assert entries[1]["message_id"] == "msg-xlsx"
    for entry in (entries[0], entries[1]):
        assert entry["authorization_source"] == "per_run"
        assert entry["authorized"] is True

    duplicate = send_gmail_report(
        _report(),
        state_path=state_path,
        run_id="run-xlsx",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert duplicate.status == "Reconciled"
    assert sender.calls == 1


def test_build_rejects_not_checked_url() -> None:
    row = _pipeline_row()
    row[11] = "not_checked"
    result = {
        "run_id": "run-xlsx",
        "status": "Completed",
        "generated_at": "2026-12-13T20:30:00+00:00",
        "tracker_rows": [row],
        "checklist_failures": [],
    }
    with pytest.raises(GmailValidationError, match="not URL-verified"):
        build_gmail_report(result, run_number=1)


def test_report_policy_rejects_empty_generated_at_or_bad_rows() -> None:
    report = _report()
    report["generated_at"] = ""
    reasons = validate_report_content(report)
    assert any("generated_at" in reason for reason in reasons)

    report = _report()
    report["tracker_rows"] = []
    reasons = validate_report_content(report)
    assert any("tracker_rows" in reason for reason in reasons)


def test_attempt_gmail_denies_unverified_url_without_sending(tmp_path: Path) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()
    row = _row()
    row[11] = "not_checked"
    result = {
        "run_id": "run-xlsx",
        "status": "Completed",
        "generated_at": "2026-12-13T20:30:00+00:00",
        "tracker_rows": [row],
        "checklist_failures": [],
    }
    dependencies = PipelineDependencies(
        gmail_state_path=str(state_path),
        gmail_sender=sender,
        gmail_run_number=1,
        gmail_read_back=sender.read_back,
        gmail_send_authorized=True,
    )

    assert _attempt_gmail(result, dependencies, "run-xlsx", 1, []) == "Denied"
    assert sender.calls == 0


def test_attempt_gmail_unauthorized_live_is_disabled_without_side_effects(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()
    dependencies = PipelineDependencies(
        gmail_state_path=str(state_path),
        gmail_sender=sender,
        gmail_run_number=1,
        gmail_read_back=sender.read_back,
        gmail_send_authorized=False,
    )
    before_state = state_path.read_bytes()

    assert _attempt_gmail(_report(), dependencies, "run-xlsx", 1, []) == "Disabled"
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before_state
