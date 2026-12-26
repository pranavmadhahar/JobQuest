"""Integrated offline acceptance suite for Gmail Phases 1-3.

These tests exercise the combined policy gates, standard/artifact delivery,
read-back reconciliation, OAuth refresh preservation and ledger regression
behaviour with temporary state and fake senders/OAuth flows.  They never use
live Google credentials, browser consent, the production Gmail state/ledger, or
real email.
"""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any

import pytest

from scripts.gmail import (
    SEND_DENIED,
    SEND_DRY_RUN,
    SEND_SENT,
    SEND_UNCERTAIN,
    load_gmail_state,
    report_digest,
    save_gmail_state,
    send_gmail_report,
)
from scripts import gmail_artifact as artifact_module
from scripts.gmail_artifact import load_artifact_report
from scripts.gmail_ledger import GmailLedger, gmail_ledger_path
from scripts.gmail_reauth import (
    GmailReauthError,
    GmailReauthValidationError,
    begin_gmail_reauthorization,
    complete_gmail_reauthorization,
    load_gmail_reauth_config,
    refresh_gmail_access_token,
)
from scripts.jobquest_sheets import TRACKER_HEADERS
from tests.test_gmail_artifact_offline import (
    TEST_RECIPIENT,
    _artifact,
    _enabled_state,
    _RecordingSender,
    _row,
    _row22,
    _sha256,
    _write_artifact,
)
from tests.test_gmail_policy_offline import _report, _seed_sent

RUN_ID = "run-phase4"
OTHER_RUN_ID = "run-other"


@pytest.fixture(autouse=True)
def _gmail_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("JOBQUEST_GMAIL_APPROVED_RECIPIENT", TEST_RECIPIENT)
    monkeypatch.delenv("JOBQUEST_GMAIL_ENABLED", raising=False)
    monkeypatch.setattr(artifact_module, "DEFAULT_REPORTS_ROOT", tmp_path)


def _enable_global(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBQUEST_GMAIL_ENABLED", "true")


def _enabled_state_counts(
    path: Path,
    *,
    count: int,
    pilot_runs: int,
) -> None:
    _enabled_state(path)
    state = load_gmail_state(path)
    state.authorization_count = count
    state.pilot_run_count = pilot_runs
    save_gmail_state(path, state)


def _ledger_entries(state_path: Path) -> list[dict[str, Any]]:
    ledger_path = gmail_ledger_path(state_path)
    if not ledger_path.exists():
        return []
    return GmailLedger(ledger_path).read()


def test_global_disabled_by_default_blocks_authorized_send_without_side_effects(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


@pytest.mark.parametrize("authorized", [False], ids=["explicit-false"])
def test_per_run_false_blocks_live_send_without_side_effects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    authorized: bool,
) -> None:
    _enable_global(monkeypatch)
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=authorized,
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_per_run_omitted_defaults_to_false_and_blocks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_global(monkeypatch)
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_both_gates_true_sends_standard_report_and_consumes_one_attempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_global(monkeypatch)
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.status == SEND_SENT
    assert sender.calls == 1
    entries = _ledger_entries(state_path)
    assert [entry["event"] for entry in entries] == ["intent", "sent"]
    ledger = GmailLedger(gmail_ledger_path(state_path))
    assert ledger.confirmed_count(entries) == 1
    assert ledger.live_run_count(entries) == 1
    state = load_gmail_state(state_path)
    assert state.authorization_count == 1
    assert state.pilot_run_count == 1


def test_dry_run_with_both_gates_true_is_non_mutating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_global(monkeypatch)
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        dry_run=True,
    )

    assert result.status == SEND_DRY_RUN
    assert result.allowed is True
    assert result.dry_run is True
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_dry_run_with_global_false_is_denied_without_writes(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        dry_run=True,
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


@pytest.mark.parametrize(
    "case",
    ["sha_mismatch", "run_id_mismatch"],
    ids=["sha-mismatch", "run-id-mismatch"],
)
def test_artifact_identity_failures_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    _enable_global(monkeypatch)
    path = _write_artifact(
        tmp_path / "approved.xlsx", [_row()], run_id=RUN_ID
    )
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()
    if case == "sha_mismatch":
        artifact = _artifact(path, sha256="0" * 64)
    else:
        artifact = _artifact(path, run_id=OTHER_RUN_ID)

    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
        artifact=artifact,
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


@pytest.mark.parametrize(
    "case",
    ["22_columns", "not_checked_url", "non_final_recommended"],
    ids=["22-columns", "not-checked-url", "non-final-recommended"],
)
def test_artifact_content_eligibility_failures_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    _enable_global(monkeypatch)
    if case == "22_columns":
        path = _write_artifact(
            tmp_path / "approved.xlsx",
            [_row22()],
            headers=TRACKER_HEADERS,
            run_id=RUN_ID,
        )
    elif case == "not_checked_url":
        path = _write_artifact(
            tmp_path / "approved.xlsx",
            [_row(verification="not_checked")],
            run_id=RUN_ID,
        )
    else:
        path = _write_artifact(
            tmp_path / "approved.xlsx",
            [_row(evaluation="Preliminary")],
            run_id=RUN_ID,
        )
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
        artifact=_artifact(path, run_id=RUN_ID),
    )

    assert result.status == SEND_DENIED
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_artifact_dry_run_with_global_true_is_non_mutating(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_global(monkeypatch)
    path = _write_artifact(
        tmp_path / "approved.xlsx", [_row()], run_id=RUN_ID
    )
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    before = state_path.read_bytes()
    sender = _RecordingSender()

    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        dry_run=True,
        artifact=_artifact(path, run_id=RUN_ID),
    )

    assert result.status == SEND_DRY_RUN
    assert result.allowed is True
    assert sender.calls == 0
    assert not gmail_ledger_path(state_path).exists()
    assert state_path.read_bytes() == before


def test_valid_artifact_with_both_gates_true_binds_bytes_and_ledger(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_global(monkeypatch)
    path = _write_artifact(
        tmp_path / "approved.xlsx", [_row()], run_id=RUN_ID
    )
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender()
    artifact = _artifact(path, run_id=RUN_ID)

    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
        artifact=artifact,
    )

    assert result.status == SEND_SENT
    assert sender.calls == 1
    assert sender.messages[0]["attachment"]["data"] == path.read_bytes()
    binding = load_artifact_report(artifact, run_number=1)
    entries = _ledger_entries(state_path)
    assert [entry["event"] for entry in entries] == ["intent", "sent"]
    for entry in entries:
        assert entry["report_hash"] == report_digest(binding.envelope)
        assert entry["report_hash"] != _sha256(path)
        assert entry["artifact"]["sha256"] == _sha256(path)
        assert entry["artifact"]["run_id"] == RUN_ID
        assert entry["attachment"]["sha256"] == _sha256(path)
        assert entry["attachment"]["byte_length"] == path.stat().st_size


def test_artifact_read_back_metadata_mismatch_remains_uncertain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_global(monkeypatch)
    path = _write_artifact(
        tmp_path / "approved.xlsx", [_row()], run_id=RUN_ID
    )
    state_path = tmp_path / "gmail-state.json"
    _enabled_state(state_path)
    sender = _RecordingSender(corrupt_field="sha256")

    result = send_gmail_report(
        None,
        state_path=state_path,
        run_id=RUN_ID,
        run_number=1,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
        artifact=_artifact(path, run_id=RUN_ID),
    )

    assert result.status == SEND_UNCERTAIN
    assert sender.calls == 1
    entries = _ledger_entries(state_path)
    assert entries[-1]["event"] == "uncertain"
    assert not any(entry["event"] == "sent" for entry in entries)
    state = load_gmail_state(state_path)
    assert state.uncertain_run_id == RUN_ID


def test_oauth_revoked_refresh_preserves_existing_token_bytes(
    tmp_path: Path,
) -> None:
    client_path = tmp_path / "gmail-client-secret.json"
    client_path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "phase4-client",
                    "client_secret": "phase4-secret",
                    "redirect_uris": ["http://localhost:1"],
                }
            }
        ),
        encoding="utf-8",
    )
    token_path = tmp_path / "gmail-token.json"
    token_path.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "phase4-client",
                "refresh_token": "phase4-refresh",
                "access_token": "expired-access",
                "token_uri": "https://oauth2.googleapis.com/token",
                "scopes": [
                    "https://www.googleapis.com/auth/gmail.send",
                    "https://www.googleapis.com/auth/gmail.readonly",
                ],
                "token_type": "Bearer",
                "expiry": "2020-01-01T00:00:00+00:00",
                "expires_in": 0,
            }
        ),
        encoding="utf-8",
    )
    token_path.chmod(0o600)
    before = token_path.read_bytes()
    config = load_gmail_reauth_config(
        client_secrets_path=client_path,
        token_path=token_path,
    )

    def refresher(credentials: object) -> None:
        raise RuntimeError("invalid_grant: refresh token revoked")

    with pytest.raises(GmailReauthError):
        refresh_gmail_access_token(
            config,
            token_path=token_path,
            refresher=refresher,
        )

    assert token_path.read_bytes() == before
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600


def test_reauthorization_missing_scope_preserves_existing_token(
    tmp_path: Path,
) -> None:
    client_path = tmp_path / "gmail-client-secret.json"
    client_path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "phase4-client",
                    "client_secret": "phase4-secret",
                    "redirect_uris": ["http://localhost:1"],
                }
            }
        ),
        encoding="utf-8",
    )
    token_path = tmp_path / "gmail-token.json"
    token_path.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "phase4-client",
                "refresh_token": "phase4-refresh",
                "access_token": "current-access",
                "token_uri": "https://oauth2.googleapis.com/token",
                "scopes": [
                    "https://www.googleapis.com/auth/gmail.send",
                    "https://www.googleapis.com/auth/gmail.readonly",
                ],
                "token_type": "Bearer",
                "expiry": "2999-01-01T00:00:00+00:00",
                "expires_in": 3600,
            }
        ),
        encoding="utf-8",
    )
    token_path.chmod(0o600)
    before = token_path.read_bytes()
    config = load_gmail_reauth_config(
        client_secrets_path=client_path,
        token_path=token_path,
    )

    class MissingScopeFlow:
        code_verifier = "phase4-verifier"

        def authorization_url(self, **kwargs: object) -> tuple[str, str]:
            return (
                "https://accounts.google.com/o/oauth2/v2/auth?"
                "client_id=phase4-client"
                "&redirect_uri=http%3A%2F%2Flocalhost%3A1"
                "&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fgmail.send"
                " https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fgmail.readonly"
                "&access_type=offline&prompt=consent&state=phase4-state",
                "phase4-state",
            )

        def fetch_token(self, **kwargs: object) -> dict[str, Any]:
            return {
                "access_token": "new-access",
                "refresh_token": "new-refresh",
                "token_type": "Bearer",
                "scope": "https://www.googleapis.com/auth/gmail.send",
                "expires_in": 3600,
            }

    flow = MissingScopeFlow()
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    with pytest.raises(GmailReauthValidationError):
        complete_gmail_reauthorization(
            config,
            request,
            authorization_code="phase4-code",
            state=request.state,
            token_path=token_path,
            flow_factory=lambda candidate: flow,
        )

    assert token_path.read_bytes() == before
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600


def test_standard_report_builder_projects_v2_to_base_22() -> None:
    from scripts.gmail import build_gmail_report

    row = [None] * 32
    row[0] = "opp-phase4"
    row[1] = "Engineer"
    row[2] = "Acme"
    row[3] = "Remote"
    row[10] = "https://example.com/jobs/phase4"
    row[11] = "verified"
    row[16] = "Good Match"
    row[27] = "Good Match"
    row[29] = "Recommended"
    row[30] = "Direct"
    row[31] = "Final"
    result = {
        "run_id": RUN_ID,
        "run_status": "Completed",
        "run_number": 1,
        "generated_at": "2026-12-21T00:00:00+00:00",
        "tracker_rows": [row],
        "checklist_failures": [],
    }
    report = build_gmail_report(result, run_number=1)

    assert len(report["tracker_rows"]) == 1
    assert len(report["tracker_rows"][0]) == 22
    assert len(report["recommendations"]) == 1
    assert report["session_finding_count"] == 1


def test_historical_ledger_entry_remains_compatible(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_global(monkeypatch)
    state_path = tmp_path / "gmail-state.json"
    _enabled_state_counts(
        state_path, count=1, pilot_runs=1
    )
    ledger = GmailLedger(gmail_ledger_path(state_path))
    _seed_sent(
        ledger,
        "run-historical",
        1,
        send_id="msg-historical",
        message_id="msg-historical",
    )
    before_entries = ledger.read()
    sender = _RecordingSender()

    result = send_gmail_report(
        _report(RUN_ID),
        state_path=state_path,
        run_id=RUN_ID,
        run_number=2,
        sender=sender,
        read_back=sender.read_back,
        send_authorized=True,
    )

    assert result.status == SEND_SENT
    entries = _ledger_entries(state_path)
    assert entries[: len(before_entries)] == before_entries
    assert entries[-1]["event"] == "sent"
    assert entries[-1]["run_id"] == RUN_ID