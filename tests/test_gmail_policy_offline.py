"""Offline Gmail policy, ledger, transport, and crash-recovery tests.

No network, Google credentials, OAuth, or live email is used.  Gmail API
request shapes are exercised through an injected fake service; the production
adapter still calls ``users.messages.send`` and never ``messages.insert``.
"""

from __future__ import annotations

import base64
import email
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from scripts.gmail import (
    SEND_DENIED,
    SEND_NOT_REQUIRED,
    SEND_RECONCILED,
    SEND_SENT,
    SEND_UNCERTAIN,
    GmailValidationError,
    SEND_MISCONFIGURED,
    BLOCKED_NO_CONFIG,
    build_gmail_report,
    default_gmail_state,
    dry_run_gmail_report,
    get_configured_recipient,
    load_gmail_state,
    report_digest,
    require_configured_recipient,
    save_gmail_state,
    send_gmail_report,
)
from scripts.gmail_api import (
    GMAIL_READ_SCOPE,
    GMAIL_SEND_SCOPE,
    GmailApiSender,
    GmailConfigError,
    GmailScopeError,
    GmailTokenConfig,
    build_gmail_sender,
    load_gmail_config,
    load_gmail_token,
)
from scripts.gmail_ledger import (
    GmailLedger,
    GmailLedgerError,
    gmail_ledger_path,
)
from scripts.jobquest_sheets import TRACKER_HEADERS


TEST_RECIPIENT = "approved-recipient@example.com"
TEST_SENDER = "sender@example.com"


@pytest.fixture(autouse=True)
def _configured_gmail_recipient(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    return TEST_RECIPIENT


def _recommendation(job_url: str = "https://example.com/jobs/1") -> dict[str, str]:
    return {
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "job_url": job_url,
        "url_verification_status": "verified",
        "overall_suitability": "Good Match",
        "recommendation": "Recommended",
        "employer_attribution": "Direct",
        "evaluation_status": "Final",
    }


def _tracker_row(job_url: str = "https://example.com/jobs/1") -> list[Any]:
    row: list[Any] = [None] * 22
    row[0] = "opp-test"
    row[1] = "Engineer"
    row[2] = "Acme"
    row[3] = "Remote"
    row[10] = job_url
    row[11] = "verified"
    row[16] = "Good Match"
    return row


def _pipeline_row(job_url: str = "https://example.com/jobs/1") -> list[Any]:
    row = _tracker_row(job_url) + [None] * 10
    row[27] = "Good Match"
    row[29] = "Recommended"
    row[30] = "Direct"
    row[31] = "Final"
    return row


def _report(
    run_id: str = "run-1",
    *,
    run_status: str = "Completed",
    recommendations: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "run_status": run_status,
        "run_number": 1,
        "generated_at": "2026-12-13T20:30:00+00:00",
        "recommendations": (
            recommendations if recommendations is not None else [_recommendation()]
        ),
        "tracker_rows": [_tracker_row()],
        "session_finding_count": 1,
    }


def _enabled_state(
    path: Path,
    *,
    count: int = 0,
    pilot_runs: int = 0,
    max_reports: int = 3,
    max_pilot_runs: int = 3,
) -> None:
    state = default_gmail_state()
    state.enabled = True
    state.recipient = TEST_RECIPIENT
    state.authorization_count = count
    state.pilot_run_count = pilot_runs
    state.max_reports = max_reports
    state.max_pilot_runs = max_pilot_runs
    save_gmail_state(path, state)


def test_live_send_requires_per_run_authorization(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path, count=1, pilot_runs=1)
    ledger = GmailLedger(gmail_ledger_path(path))
    _seed_sent(ledger, "run-prior", 1, send_id="msg-prior", message_id="msg-prior")
    sender = _Sender()
    before_state = path.read_bytes()
    before_entries = len(ledger.read())
    assert before_entries == 1

    result = send_gmail_report(
        _report("run-no-auth"),
        state_path=path,
        run_id="run-no-auth",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
    )

    assert result.allowed is False
    assert result.status == SEND_DENIED
    assert "per-run Gmail authorization" in result.message
    assert sender.calls == 0
    assert len(ledger.read()) == before_entries
    assert not ledger.has_run("run-no-auth")
    assert path.read_bytes() == before_state
    state = load_gmail_state(path)
    assert state.authorization_count == 1
    assert state.pilot_run_count == 1


def test_dry_run_global_false_blocks_would_send_without_sending(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.delenv("JOBQUEST_GMAIL_ENABLED", raising=False)
    sender = _Sender()
    report = _report("run-dry-global-off")
    ledger_path = gmail_ledger_path(path)
    assert not ledger_path.exists()

    dry = dry_run_gmail_report(
        report,
        state_path=path,
        run_id="run-dry-global-off",
        run_number=1,
    )

    assert dry.allowed is False
    assert dry.status == SEND_DENIED
    assert dry.would_send is False
    assert "not enabled" in dry.message
    assert not ledger_path.exists()

    sent_dry = send_gmail_report(
        report,
        state_path=path,
        run_id="run-dry-global-off",
        run_number=1,
        sender=sender,
        dry_run=True,
    )

    assert sent_dry.allowed is False
    assert sent_dry.status == SEND_DENIED
    assert sender.calls == 0
    assert not ledger_path.exists()


def test_missing_activation_setting_blocks_live_send_with_pilot_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.delenv("JOBQUEST_GMAIL_ENABLED", raising=False)
    sender = _Sender()

    result = send_gmail_report(
        _report("run-no-feature"),
        state_path=path,
        run_id="run-no-feature",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_DENIED
    assert "not enabled" in result.message
    assert sender.calls == 0
    assert not GmailLedger(gmail_ledger_path(path)).has_run("run-no-feature")
    state = load_gmail_state(path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0


def test_explicit_activation_does_not_imply_pilot_authorization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    state = default_gmail_state()
    state.recipient = TEST_RECIPIENT
    save_gmail_state(path, state)
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    sender = _Sender()

    result = send_gmail_report(
        _report("run-no-pilot-auth"),
        state_path=path,
        run_id="run-no-pilot-auth",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_DENIED
    assert BLOCKED_NO_CONFIG in result.reasons
    assert sender.calls == 0
    state = load_gmail_state(path)
    assert state.enabled is False
    assert state.authorization_count == 0
    assert not any(
        entry.get("event") == "sent" for entry in GmailLedger(gmail_ledger_path(path)).read()
    )


def test_persisted_pilot_state_cannot_enable_disabled_feature(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.delenv("JOBQUEST_GMAIL_ENABLED", raising=False)
    sender = _Sender()

    result = send_gmail_report(
        _report("run-state-only"),
        state_path=path,
        run_id="run-state-only",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_DENIED
    assert "not enabled" in result.message
    assert sender.calls == 0
    assert not GmailLedger(gmail_ledger_path(path)).has_run("run-state-only")


def test_deactivation_blocks_send_after_pilot_authorization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path, count=1, pilot_runs=1)
    _seed_sent(
        GmailLedger(gmail_ledger_path(path)),
        "run-prior",
        1,
        send_id="msg-prior",
        message_id="msg-prior",
    )
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    sender = _Sender()

    first = send_gmail_report(
        _report("run-deactivate-1"),
        state_path=path,
        run_id="run-deactivate-1",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )
    assert first.status == SEND_SENT
    assert sender.calls == 1

    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "false")
    second = send_gmail_report(
        _report("run-deactivate-2"),
        state_path=path,
        run_id="run-deactivate-2",
        run_number=2,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert second.allowed is False
    assert second.status == SEND_DENIED
    assert "not enabled" in second.message
    assert sender.calls == 1
    assert not GmailLedger(gmail_ledger_path(path)).has_run("run-deactivate-2")
    state = load_gmail_state(path)
    assert state.authorization_count == 2
    assert state.pilot_run_count == 2


def test_enabled_still_enforces_approved_recipient(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    monkeypatch.delenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", raising=False)
    sender = _Sender()

    result = send_gmail_report(
        _report("run-enabled-no-recipient"),
        state_path=path,
        run_id="run-enabled-no-recipient",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_MISCONFIGURED
    assert "approved recipient" in result.message
    assert sender.calls == 0
    state = load_gmail_state(path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0


def test_enabled_still_enforces_pilot_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path, count=3, pilot_runs=3)
    ledger = GmailLedger(gmail_ledger_path(path))
    for index in range(1, 4):
        _seed_sent(
            ledger,
            f"run-prior-{index}",
            index,
            send_id=f"msg-prior-{index}",
            message_id=f"msg-prior-{index}",
        )
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")
    sender = _Sender()

    result = send_gmail_report(
        _report("run-enabled-limit"),
        state_path=path,
        run_id="run-enabled-limit",
        run_number=4,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_DENIED
    assert any(
        "first 3 live runs" in reason
        or "authorization limit of 3 reports" in reason
        for reason in result.reasons
    )
    assert sender.calls == 0


def test_configured_recipient_reads_and_validates_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    assert get_configured_recipient() == TEST_RECIPIENT

    monkeypatch.delenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", raising=False)
    assert get_configured_recipient() == ""
    with pytest.raises(GmailValidationError, match="approved recipient is required"):
        require_configured_recipient()

    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", "not-an-email")
    with pytest.raises(GmailValidationError, match="valid single email"):
        require_configured_recipient()


def test_missing_configured_recipient_fails_closed_without_send(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.delenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", raising=False)
    sender = _Sender()

    result = send_gmail_report(
        _report("run-missing-recipient"),
        state_path=path,
        run_id="run-missing-recipient",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_MISCONFIGURED
    assert "approved recipient" in result.message
    assert sender.calls == 0


def test_missing_configured_recipient_blocks_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.delenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", raising=False)

    dry = dry_run_gmail_report(
        _report("run-dry-missing-recipient"),
        state_path=path,
        run_id="run-dry-missing-recipient",
        run_number=1,
    )

    assert dry.allowed is False
    assert dry.status == SEND_MISCONFIGURED
    assert "approved recipient" in dry.message
    assert not gmail_ledger_path(path).exists()


def test_invalid_configured_recipient_fails_closed_without_send(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", "not-an-email")
    sender = _Sender()

    result = send_gmail_report(
        _report("run-invalid-recipient"),
        state_path=path,
        run_id="run-invalid-recipient",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert result.status == SEND_MISCONFIGURED
    assert "approved recipient" in result.message
    assert sender.calls == 0


def test_configured_recipient_must_match_state_recipient(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "gmail-state.json"
    state = default_gmail_state()
    state.enabled = True
    state.recipient = "someone-else@example.com"
    save_gmail_state(path, state)
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    sender = _Sender()

    result = send_gmail_report(
        _report("run-wrong-recipient"),
        state_path=path,
        run_id="run-wrong-recipient",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.allowed is False
    assert "recipient" in result.message
    assert sender.calls == 0


def _seed_sent(
    ledger: GmailLedger,
    run_id: str,
    run_number: int,
    *,
    send_id: str,
    message_id: str,
) -> None:
    ledger.append_unlocked(
        {
            "event": "sent",
            "status": "Sent",
            "run_id": run_id,
            "run_number": run_number,
            "report_hash": report_digest(_report(run_id)),
            "send_id": send_id,
            "message_id": message_id,
            "reason": "",
            "account": "",
            "authorization_count": run_number,
            "pilot_run_count": run_number,
        }
    )


class _Sender:
    def __init__(self, response: dict[str, Any] | None = None) -> None:
        self.response = response or {"status": "sent", "message_id": "msg-1"}
        self.calls = 0
        self.messages: list[dict[str, Any]] = []
        self.sent: dict[str, str] = {}

    def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
        self.calls += 1
        self.messages.append(message)
        message_id = self.response.get("message_id")
        if message_id is not None:
            self.sent[str(message["send_id"])] = str(message_id)
        return self.response

    def read_back(self, context: Mapping[str, Any]) -> dict[str, Any] | None:
        message_id = self.sent.get(str(context.get("send_id")))
        if message_id is None:
            return None
        return {
            "status": "sent",
            "message_id": message_id,
            "send_id": context.get("send_id"),
            "run_id": context.get("run_id"),
            "report_hash": context.get("report_hash"),
        }


class _UncertainTransport:
    """A transport that reports uncertainty but whose message did arrive."""

    def __init__(self, *, confirm: bool = True) -> None:
        self.calls = 0
        self.sent: dict[str, str] = {}
        self.confirm = confirm

    def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
        self.calls += 1
        message_id = f"msg-{self.calls}"
        self.sent[str(message["send_id"])] = message_id
        return {"status": "uncertain", "message_id": message_id}

    def read_back(self, context: Mapping[str, Any]) -> dict[str, Any] | None:
        if not self.confirm:
            return None
        message_id = self.sent.get(str(context.get("send_id")))
        if message_id is None:
            return None
        return {
            "status": "sent",
            "message_id": message_id,
            "send_id": context.get("send_id"),
            "run_id": context.get("run_id"),
            "report_hash": context.get("report_hash"),
        }


class _Executable:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response

    def execute(self) -> dict[str, Any]:
        return self.response


class _FakeMessages:
    def __init__(self, service: "_FakeGmailService") -> None:
        self.service = service

    def send(self, userId: str, body: dict[str, Any]) -> _Executable:
        self.service.endpoints.append("messages.send")
        raw = body["raw"]
        padding = "=" * (-len(raw) % 4)
        message = email.message_from_bytes(
            base64.urlsafe_b64decode(raw + padding)
        )
        message_id = f"msg-{len(self.service.by_id) + 1}"
        self.service.by_id[message_id] = message
        self.service.sent.append(message_id)
        return _Executable({"id": message_id, "threadId": "thread-1"})

    def get(self, userId: str, id: str, format: str) -> _Executable:
        self.service.endpoints.append("messages.get")
        message = self.service.by_id[id]
        headers = [
            {"name": name, "value": value}
            for name, value in message.items()
            if name not in {"MIME-Version", "Content-Type"}
        ]
        return _Executable(
            {"id": id, "payload": {"headers": headers}}
        )

    def list(self, userId: str, q: str, maxResults: int) -> _Executable:
        self.service.endpoints.append("messages.list")
        return _Executable({"messages": []})


class _FakeUsers:
    def __init__(self, service: "_FakeGmailService") -> None:
        self.service = service

    def getProfile(self, userId: str) -> _Executable:
        self.service.endpoints.append("users.getProfile")
        return _Executable({"emailAddress": "sender@example.com"})

    def messages(self) -> _FakeMessages:
        return _FakeMessages(self.service)


class _FakeGmailService:
    def __init__(self) -> None:
        self.endpoints: list[str] = []
        self.by_id: dict[str, email.message.Message] = {}
        self.sent: list[str] = []

    def users(self) -> _FakeUsers:
        return _FakeUsers(self)


def test_gmail_api_uses_messages_send_and_reads_back_message_id(tmp_path: Path) -> None:
    service = _FakeGmailService()
    credentials = SimpleNamespace(
        scopes=(GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE)
    )
    sender = GmailApiSender(
        credentials,
        expected_account="sender@example.com",
        service_factory=lambda: service,
    )
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    transport = _UncertainAfterSend(sender)

    result = send_gmail_report(
        _report("run-api"),
        state_path=path,
        run_id="run-api",
        run_number=1,
        sender=transport,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.status == SEND_RECONCILED
    assert service.endpoints.count("messages.send") == 1
    assert "messages.insert" not in service.endpoints
    assert "messages.get" in service.endpoints
    assert transport.calls == 1
    sent_message = next(iter(service.by_id.values()))
    assert sent_message["To"] == TEST_RECIPIENT
    assert sent_message["From"] == "sender@example.com"
    assert "Cc" not in sent_message
    assert "Bcc" not in sent_message
    state = load_gmail_state(path)
    assert state.authorization_count == 1
    assert state.uncertain_run_id == ""
    assert state.last_send_status == SEND_RECONCILED


class _UncertainAfterSend:
    def __init__(self, inner: GmailApiSender) -> None:
        self.inner = inner
        self.calls = 0

    def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
        result = self.inner.send(message)
        self.calls += 1
        # Simulate an ambiguous transport acknowledgment after the message was
        # actually accepted; read-back must reconcile by the returned message id.
        return {"status": "uncertain", "message_id": result["message_id"]}

    def read_back(self, context: Mapping[str, Any]) -> dict[str, Any] | None:
        return self.inner.read_back(context)


def test_transport_sender_refuses_direct_send_when_feature_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _FakeGmailService()
    credentials = SimpleNamespace(scopes=(GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE))
    sender = GmailApiSender(
        credentials,
        expected_account="sender@example.com",
        service_factory=lambda: service,
    )
    monkeypatch.delenv("JOBQUEST_GMAIL_ENABLED", raising=False)

    result = sender.send(
        {
            "to": TEST_RECIPIENT,
            "report": _report("run-direct-transport"),
            "send_id": "send-direct",
            "run_id": "run-direct-transport",
            "report_hash": report_digest(_report("run-direct-transport")),
        }
    )

    assert result["status"] == "denied"
    assert "not enabled" in result["reason"]
    assert service.endpoints == []


def test_gmail_api_requires_send_and_readonly_scopes() -> None:
    send_only = SimpleNamespace(scopes=(GMAIL_SEND_SCOPE,))
    with pytest.raises(GmailScopeError):
        GmailApiSender(send_only, expected_account="sender@example.com", service_factory=lambda: None)

    both = SimpleNamespace(scopes=(GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE))
    GmailApiSender(both, expected_account="sender@example.com", service_factory=lambda: None)


def test_build_gmail_sender_from_project_config_with_fake_service(tmp_path: Path) -> None:
    client_path = tmp_path / "gmail-client-secret.json"
    token_path = tmp_path / "gmail-token.json"
    client_path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "project-client",
                    "client_secret": "project-secret",
                    "redirect_uris": ["http://localhost"],
                }
            }
        ),
        encoding="utf-8",
    )
    token_path.write_text(
        json.dumps(
            {
                "access_token": "access",
                "client_id": "project-client",
                "scopes": [GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE],
                "expiry": "2999-01-01T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    config = load_gmail_config(
        client_secrets_path=client_path,
        token_path=token_path,
        expected_account="sender@example.com",
    )
    service = _FakeGmailService()
    sender = build_gmail_sender(
        config,
        service_factory=lambda: service,
    )
    assert sender.assert_sender_ready() == "sender@example.com"
    _enabled_state(tmp_path / "gmail-state.json")

    result = send_gmail_report(
        _report("run-construct"),
        state_path=tmp_path / "gmail-state.json",
        run_id="run-construct",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )
    assert result.status == SEND_SENT
    assert service.endpoints.count("messages.send") == 1
    assert "messages.get" in service.endpoints


def test_gmail_token_requires_both_scopes_and_no_global_fallback(tmp_path: Path) -> None:
    token_path = tmp_path / "gmail-token.json"
    token = {
        "refresh_token": "refresh",
        "client_id": "project-client",
        "scopes": [GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE],
    }
    token_path.write_text(json.dumps(token), encoding="utf-8")
    config = GmailTokenConfig(
        client_id="project-client",
        client_secret="secret",
        redirect_uri="http://localhost:1",
        oauth_client_type="installed",
        token_file=token_path,
    )
    assert load_gmail_token(config)["refresh_token"] == "refresh"

    token["scopes"] = [GMAIL_SEND_SCOPE]
    token_path.write_text(json.dumps(token), encoding="utf-8")
    with pytest.raises(GmailScopeError):
        load_gmail_token(config)

    missing = GmailTokenConfig(
        client_id="project-client",
        client_secret="secret",
        redirect_uri="http://localhost:1",
        oauth_client_type="installed",
        token_file=tmp_path / "absent-gmail-token.json",
    )
    with pytest.raises(GmailConfigError):
        load_gmail_token(missing)


def test_caps_are_ledger_authoritative_not_state_tamperable(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path, count=0, pilot_runs=0, max_reports=99, max_pilot_runs=99)
    ledger = GmailLedger(gmail_ledger_path(path))
    for index in range(1, 4):
        _seed_sent(
            ledger,
            f"seed-{index}",
            index,
            send_id=f"seed-{index}",
            message_id=f"seed-msg-{index}",
        )
    state = load_gmail_state(path)
    assert state.authorization_count == 0

    sender = _Sender()
    result = send_gmail_report(
        _report("run-extra"),
        state_path=path,
        run_id="run-extra",
        run_number=4,
        sender=sender,
        send_authorized=True,
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    state = load_gmail_state(path)
    assert state.authorization_count == 3
    assert state.pilot_run_count == 3
    assert state.enabled is False

    entries = GmailLedger(gmail_ledger_path(path)).read()
    assert any(entry.get("event") == "blocked" for entry in entries)


def test_missing_readback_blocks_new_attempt_before_send(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    transport = _Sender()
    sender = SimpleNamespace(send=transport.send)

    result = send_gmail_report(
        _report("run-norb"),
        state_path=path,
        run_id="run-norb",
        run_number=1,
        sender=sender,  # type: ignore[arg-type]
        send_authorized=True,
    )

    assert result.status == SEND_MISCONFIGURED
    assert transport.calls == 0
    state = load_gmail_state(path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0
    assert not GmailLedger(gmail_ledger_path(path)).has_run("run-norb")


def test_incomplete_correlation_stays_uncertain(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    transport = _UncertainTransport(confirm=False)

    first = send_gmail_report(
        _report("run-inc"),
        state_path=path,
        run_id="run-inc",
        run_number=1,
        sender=transport,
        read_back=transport.read_back,
        send_authorized=True,
    )
    assert first.status == SEND_UNCERTAIN
    assert transport.calls == 1

    incomplete = send_gmail_report(
        _report("run-inc"),
        state_path=path,
        run_id="run-inc",
        run_number=1,
        sender=transport,
        read_back=lambda context: {
            "status": "sent",
            "message_id": transport.sent[str(context["send_id"])],
            "send_id": context["send_id"],
            "run_id": context["run_id"],
        },
        send_authorized=True,
    )
    assert incomplete.status == SEND_UNCERTAIN
    assert transport.calls == 1
    assert load_gmail_state(path).authorization_count == 0

    transport.confirm = True
    full = send_gmail_report(
        _report("run-inc"),
        state_path=path,
        run_id="run-inc",
        run_number=1,
        sender=transport,
        read_back=transport.read_back,
        send_authorized=True,
    )
    assert full.status == SEND_RECONCILED
    assert transport.calls == 1
    assert load_gmail_state(path).authorization_count == 1


def test_mismatched_sender_identity_blocks_send(tmp_path: Path) -> None:
    service = _FakeGmailService()
    credentials = SimpleNamespace(scopes=(GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE))
    sender = GmailApiSender(
        credentials,
        expected_account="other@example.com",
        service_factory=lambda: service,
    )
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)

    result = send_gmail_report(
        _report("run-identity"),
        state_path=path,
        run_id="run-identity",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.status == SEND_MISCONFIGURED
    assert "messages.send" not in service.endpoints
    state = load_gmail_state(path)
    assert state.authorization_count == 0
    assert state.pilot_run_count == 0
    assert not GmailLedger(gmail_ledger_path(path)).has_run("run-identity")


def test_third_denied_attempt_consumes_attempt_and_fourth_is_rejected(
    tmp_path: Path,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()

    first = send_gmail_report(
        _report("run-third-denied-1"),
        state_path=path,
        run_id="run-third-denied-1",
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )
    second = send_gmail_report(
        _report("run-third-denied-2"),
        state_path=path,
        run_id="run-third-denied-2",
        run_number=2,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )
    assert first.status == SEND_SENT
    assert second.status == SEND_SENT

    denied_sender = _Sender(response={"status": "denied", "reason": "quota"})
    third = send_gmail_report(
        _report("run-third-denied-3"),
        state_path=path,
        run_id="run-third-denied-3",
        run_number=3,
        sender=denied_sender,
        read_back=denied_sender.read_back,
        send_authorized=True,
    )
    assert third.status == SEND_DENIED
    assert denied_sender.calls == 1
    state = load_gmail_state(path)
    assert state.authorization_count == 2
    assert state.pilot_run_count == 3
    assert state.enabled is False
    assert "third pilot attempt" in state.disabled_reason

    fourth_sender = _Sender()
    fourth = send_gmail_report(
        _report("run-third-denied-4"),
        state_path=path,
        run_id="run-third-denied-4",
        run_number=4,
        sender=fourth_sender,
        read_back=fourth_sender.read_back,
        send_authorized=True,
    )
    assert fourth.status == SEND_DENIED
    assert fourth_sender.calls == 0
    entries = GmailLedger(gmail_ledger_path(path)).read()
    assert any(entry.get("event") == "blocked" for entry in entries)


def test_duplicate_run_id_rejected_regardless_of_report_digest(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()

    first = send_gmail_report(
        _report("run-dup"),
        state_path=path,
        run_id="run-dup",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert first.status == SEND_SENT

    mutated = _report("run-dup")
    mutated["recommendations"][0]["job_url"] = "https://example.com/jobs/2"
    second = send_gmail_report(
        mutated,
        state_path=path,
        run_id="run-dup",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )

    assert second.status == SEND_DENIED
    assert sender.calls == 1

    # A duplicate denial is temporary, not a permanent disablement.
    assert load_gmail_state(path).enabled is True
    after = send_gmail_report(
        _report("run-after-dup"),
        state_path=path,
        run_id="run-after-dup",
        run_number=2,
        sender=sender,
        send_authorized=True,
    )
    assert after.status == SEND_SENT
    assert sender.calls == 2
    assert load_gmail_state(path).enabled is True


def test_concurrent_same_run_id_sends_only_once(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()
    barrier = threading.Barrier(2)
    results: list[Any] = []

    def call() -> Any:
        barrier.wait()
        return send_gmail_report(
            _report("run-concurrent"),
            state_path=path,
            run_id="run-concurrent",
            run_number=1,
            sender=sender,
            send_authorized=True,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(call) for _ in range(2)]
        results = [future.result() for future in futures]

    statuses = sorted(result.status for result in results)
    assert set(statuses) == {SEND_SENT, SEND_RECONCILED}
    assert sender.calls == 1
    assert load_gmail_state(path).authorization_count == 1


def test_uncertain_remains_uncertain_until_readback_then_reconciles(
    tmp_path: Path,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    transport = _UncertainTransport(confirm=False)

    first = send_gmail_report(
        _report("run-unc"),
        state_path=path,
        run_id="run-unc",
        run_number=1,
        sender=transport,
        read_back=transport.read_back,
        send_authorized=True,
    )
    assert first.status == SEND_UNCERTAIN
    assert transport.calls == 1
    state = load_gmail_state(path)
    assert state.authorization_count == 0
    assert state.uncertain_run_id == "run-unc"

    wrong = send_gmail_report(
        _report("run-unc"),
        state_path=path,
        run_id="run-unc",
        run_number=1,
        sender=transport,
        read_back=lambda context: {
            "status": "sent",
            "message_id": "msg-wrong",
            "send_id": context["send_id"],
            "run_id": context["run_id"],
            "report_hash": context["report_hash"],
        },
        send_authorized=True,
    )
    assert wrong.status == SEND_UNCERTAIN
    assert load_gmail_state(path).authorization_count == 0

    transport.confirm = True
    second = send_gmail_report(
        _report("run-unc"),
        state_path=path,
        run_id="run-unc",
        run_number=1,
        sender=transport,
        read_back=transport.read_back,
        send_authorized=True,
    )
    assert second.status == SEND_RECONCILED
    assert transport.calls == 1
    assert load_gmail_state(path).authorization_count == 1


def test_third_uncertain_reconciliation_auto_disables(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    transport = _UncertainTransport()

    for index in range(1, 4):
        result = send_gmail_report(
            _report(f"run-third-{index}"),
            state_path=path,
            run_id=f"run-third-{index}",
            run_number=index,
            sender=transport,
            read_back=transport.read_back,
            send_authorized=True,
        )
        assert result.status == SEND_RECONCILED

    state = load_gmail_state(path)
    assert state.authorization_count == 3
    assert state.enabled is False
    assert "third pilot report" in state.disabled_reason
    assert transport.calls == 3


def test_crash_after_intent_requires_manual_or_readback_reconciliation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    report = _report("run-crash")
    ledger = GmailLedger(gmail_ledger_path(path))
    ledger.append_unlocked(
        {
            "event": "intent",
            "status": "IntentPersisted",
            "run_id": "run-crash",
            "run_number": 1,
            "report_hash": report_digest(report),
            "send_id": "gmail-001",
            "message_id": "",
            "reason": "simulated crash after intent",
            "account": "",
            "authorization_count": 0,
            "pilot_run_count": 1,
        }
    )
    state = load_gmail_state(path)
    state.last_run_id = "run-crash"
    state.last_report_hash = report_digest(report)
    state.last_send_status = "IntentPersisted"
    save_gmail_state(path, state)

    sender = _Sender()
    uncertain = send_gmail_report(
        report,
        state_path=path,
        run_id="run-crash",
        run_number=1,
        sender=sender,
        read_back=None,
        send_authorized=True,
    )
    assert uncertain.status == SEND_UNCERTAIN
    assert sender.calls == 0

    reconciled = send_gmail_report(
        report,
        state_path=path,
        run_id="run-crash",
        run_number=1,
        sender=sender,
        read_back=lambda context: {
            "status": "sent",
            "message_id": "msg-crash",
            "send_id": context["send_id"],
            "run_id": context["run_id"],
            "report_hash": context["report_hash"],
        },
        send_authorized=True,
    )
    assert reconciled.status == SEND_RECONCILED
    assert sender.calls == 0
    assert load_gmail_state(path).authorization_count == 1


def test_content_allowlist_rejects_raw_fields_bad_urls_and_empty(
    tmp_path: Path,
) -> None:
    def send_case(name: str, report: dict[str, Any]) -> tuple[str, int]:
        path = tmp_path / f"{name}-state.json"
        _enabled_state(path)
        sender = _Sender()
        result = send_gmail_report(
            report,
            state_path=path,
            run_id=report["run_id"],
            run_number=1,
            sender=sender,
            send_authorized=True,
        )
        return result.status, sender.calls

    with_raw = _report("run-raw")
    with_raw["raw_listings"] = []  # type: ignore[typeddict-item]
    assert send_case("raw", with_raw)[0] == SEND_DENIED

    search = _report("run-search")
    search["recommendations"][0]["job_url"] = "https://example.com/search?q=job"
    assert send_case("search", search)[0] == SEND_DENIED

    non_http = _report("run-nonhttp")
    non_http["recommendations"][0]["job_url"] = "mailto:test@example.com"
    assert send_case("nonhttp", non_http)[0] == SEND_DENIED

    empty = _report("run-empty", recommendations=[])
    status, calls = send_case("empty", empty)
    assert status == SEND_NOT_REQUIRED
    assert calls == 0


def test_content_denial_does_not_permanently_disable(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()

    bad = _report("run-bad-denial")
    bad["raw_listings"] = []  # type: ignore[typeddict-item]
    denied = send_gmail_report(
        bad,
        state_path=path,
        run_id="run-bad-denial",
        run_number=1,
        sender=sender,
        send_authorized=True,
    )
    assert denied.status == SEND_DENIED
    assert load_gmail_state(path).enabled is True

    good = send_gmail_report(
        _report("run-after-denial"),
        state_path=path,
        run_id="run-after-denial",
        run_number=2,
        sender=sender,
        send_authorized=True,
    )
    assert good.status == SEND_SENT
    assert load_gmail_state(path).enabled is True
    assert sender.calls == 1


def test_dry_run_does_not_write_ledger_or_send(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    sender = _Sender()
    report = _report("run-dry")

    result = send_gmail_report(
        report,
        state_path=path,
        run_id="run-dry",
        run_number=1,
        sender=sender,
        dry_run=True,
    )

    assert result.status == "DryRun"
    assert result.allowed is True
    assert result.content_summary["recommendation_count"] == 1
    assert sender.calls == 0
    assert not gmail_ledger_path(path).exists()

    dry = dry_run_gmail_report(
        report,
        state_path=path,
        run_id="run-dry",
        run_number=1,
    )
    assert dry.would_send is True
    assert dry.recipient == TEST_RECIPIENT
    assert dry.run_id == "run-dry"
    assert dry.content_summary["recommendation_count"] == 1
    assert dry.pilot["confirmed_reports"] == 0
    assert dry.pilot["live_runs"] == 0


def test_base_22_rows_fail_closed_for_gmail_report(tmp_path: Path) -> None:
    base_row = [None] * 22
    result = {
        "run_id": "run-base",
        "status": "Completed",
        "tracker_rows": [base_row],
        "checklist_failures": [],
    }
    with pytest.raises(GmailValidationError):
        build_gmail_report(result, run_number=1)


def test_build_gmail_report_projects_v2_to_base_22() -> None:
    result = {
        "run_id": "run-project",
        "status": "Completed",
        "generated_at": "2026-12-13T20:30:00+00:00",
        "tracker_rows": [_pipeline_row()],
    }

    report = build_gmail_report(result, run_number=1)

    assert len(report["tracker_rows"][0]) == len(TRACKER_HEADERS) == 22
    assert report["tracker_rows"] == [_tracker_row()]
    assert report["recommendations"][0]["evaluation_status"] == "Final"


def test_v2_32_rows_build_curated_report() -> None:
    result = {
        "run_id": "run-v2",
        "status": "Completed",
        "generated_at": "2026-12-13T20:30:00+00:00",
        "tracker_rows": [_pipeline_row()],
        "checklist_failures": [],
    }
    report = build_gmail_report(result, run_number=1)
    assert len(report["recommendations"]) == 1
    assert report["recommendations"][0]["job_url"] == (
        "https://example.com/jobs/1"
    )
    assert len(report["tracker_rows"][0]) == len(TRACKER_HEADERS) == 22
    assert report["tracker_rows"] == [_tracker_row()]
    assert "raw_listings" not in report
    assert "session_findings" not in report
    assert report["generated_at"] == "2026-12-13T20:30:00+00:00"
    assert report["session_finding_count"] == 1


def test_ledger_tamper_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "gmail-state.json"
    _enabled_state(path)
    ledger = GmailLedger(gmail_ledger_path(path))
    _seed_sent(ledger, "run-1", 1, send_id="gmail-001", message_id="msg-1")
    lines = gmail_ledger_path(path).read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace('"Sent"', '"SentTampered"')
    gmail_ledger_path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(GmailLedgerError):
        GmailLedger(gmail_ledger_path(path)).read()

    sender = _Sender()
    result = send_gmail_report(
        _report("run-2"),
        state_path=path,
        run_id="run-2",
        run_number=2,
        sender=sender,
        send_authorized=True,
    )
    assert result.status == "Misconfigured"
    assert sender.calls == 0
