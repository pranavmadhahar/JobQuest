"""Offline tests for Gmail-specific OAuth reauthorization and refresh safety.

These tests use isolated temporary client/token files and injected fake OAuth
flows.  They never contact Google, open a browser, refresh the production token,
or send mail.
"""

from __future__ import annotations

import json
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlparse

import pytest

from scripts.gmail_api import (
    GMAIL_READ_SCOPE,
    GMAIL_REQUIRED_SCOPES,
    GMAIL_SEND_SCOPE,
    GOOGLE_OAUTH_TOKEN_URI,
    GmailConfigError,
    GmailConfig,
    GmailScopeError,
    GmailTokenConfig,
    build_gmail_credentials,
    build_gmail_sender,
    save_gmail_token,
)
from scripts.gmail_reauth import (
    GmailReauthError,
    GmailReauthValidationError,
    begin_gmail_reauthorization,
    complete_gmail_reauthorization,
    exchange_gmail_authorization_code,
    load_gmail_reauth_config,
    refresh_gmail_access_token,
)

SEND = GMAIL_SEND_SCOPE
READ = GMAIL_READ_SCOPE
CLIENT_ID = "project-client"
CLIENT_SECRET = "project-secret"
REDIRECT_URI = "http://localhost:1"


def _write_client(path: Path, *, client_id: str = CLIENT_ID, secret: str = CLIENT_SECRET) -> None:
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": client_id,
                    "client_secret": secret,
                    "redirect_uris": [REDIRECT_URI],
                }
            }
        ),
        encoding="utf-8",
    )


def _token_data(
    *,
    access_token: str = "old-access",
    refresh_token: str = "old-refresh",
    client_id: str = CLIENT_ID,
    scopes: list[str] | None = None,
    expired: bool = False,
    token_type: str = "Bearer",
    token_uri: str = GOOGLE_OAUTH_TOKEN_URI,
) -> dict[str, object]:
    if scopes is None:
        scopes = [SEND, READ]
    expiry = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
        if expired
        else datetime.now(timezone.utc) + timedelta(hours=1)
    )
    return {
        "type": "authorized_user",
        "client_id": client_id,
        "refresh_token": refresh_token,
        "access_token": access_token,
        "token_uri": token_uri,
        "scopes": scopes,
        "token_type": token_type,
        "expiry": expiry.replace(tzinfo=None).isoformat(),
        "expires_in": 60 if expired else 3600,
    }


def _write_token(path: Path, data: dict[str, object]) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)


def _response(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "access_token": "new-access",
        "refresh_token": "new-refresh",
        "token_type": "Bearer",
        "scope": f"{SEND} {READ}",
        "expires_in": 3600,
    }
    data.update(overrides)
    return data


class FakeFlow:
    def __init__(
        self,
        config: GmailTokenConfig,
        *,
        response: dict[str, object] | None = None,
        failure: Exception | None = None,
        redirect_uri: str | None = None,
    ) -> None:
        self.config = config
        self.response = response if response is not None else _response()
        self.failure = failure
        self.redirect_uri = redirect_uri or config.redirect_uri
        self.code_verifier = "test-code-verifier"
        self.state = "test-state"
        self.auth_kwargs: dict[str, object] | None = None
        self.fetch_calls: list[tuple[str | None, str | None]] = []

    def authorization_url(self, **kwargs: object) -> tuple[str, str]:
        self.auth_kwargs = kwargs
        query = {
            "client_id": self.config.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": f"{SEND} {READ}",
            "access_type": "offline",
            "prompt": "consent",
            "state": self.state,
        }
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(query)
        return url, self.state

    def fetch_token(
        self,
        code: str | None = None,
        code_verifier: str | None = None,
        **kwargs: object,
    ) -> object:
        self.fetch_calls.append((code, code_verifier))
        if self.failure is not None:
            raise self.failure
        return self.response


def _config(tmp_path: Path, *, token_name: str = "gmail-token.json") -> GmailTokenConfig:
    client_path = tmp_path / "gmail-client-secret.json"
    _write_client(client_path)
    return load_gmail_reauth_config(
        client_secrets_path=client_path,
        token_path=tmp_path / token_name,
    )


def _url_params(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query, keep_blank_values=True)


def test_begin_requests_exact_scopes_offline_consent(tmp_path: Path) -> None:
    client_path = tmp_path / "gmail-client-secret.json"
    _write_client(client_path)
    token_path = tmp_path / "gmail-token.json"
    config = load_gmail_reauth_config(
        client_secrets_path=client_path, token_path=token_path
    )

    request = begin_gmail_reauthorization(config)

    params = _url_params(request.authorization_url)
    assert params["scope"] == [f"{SEND} {READ}"]
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]
    assert params["client_id"] == [CLIENT_ID]
    assert params["redirect_uri"] == [REDIRECT_URI]
    assert request.state
    assert request.code_verifier
    assert not token_path.exists()


def test_complete_stores_exact_token_with_mode_0600(tmp_path: Path) -> None:
    config = _config(tmp_path)
    flow = FakeFlow(config)
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    saved = complete_gmail_reauthorization(
        config,
        request,
        authorization_code="authorization-code-123",
        state=request.state,
        token_path=tmp_path / "gmail-token.json",
        flow_factory=lambda candidate: flow,
    )

    assert saved == tmp_path / "gmail-token.json"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["type"] == "authorized_user"
    assert data["client_id"] == CLIENT_ID
    assert data["refresh_token"] == "new-refresh"
    assert data["access_token"] == "new-access"
    assert data["token_type"] == "Bearer"
    assert data["token_uri"] == GOOGLE_OAUTH_TOKEN_URI
    assert data["scopes"] == [SEND, READ]
    assert data["expires_in"] == 3600
    assert "client_secret" not in data
    assert flow.fetch_calls == [("authorization-code-123", "test-code-verifier")]


def test_complete_replaces_existing_token_with_private_mode(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(access_token="old-access", refresh_token="old-refresh")
    _write_token(token_path, old)
    token_path.chmod(0o644)

    flow = FakeFlow(config, response=_response(access_token="new-access"))
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )
    complete_gmail_reauthorization(
        config,
        request,
        authorization_code="code-2",
        state=request.state,
        token_path=token_path,
        flow_factory=lambda candidate: flow,
    )

    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    data = json.loads(token_path.read_text(encoding="utf-8"))
    assert data["access_token"] == "new-access"
    assert data["refresh_token"] == "new-refresh"
    assert data["scopes"] == [SEND, READ]


def _assert_token_unchanged(path: Path, original: bytes) -> None:
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "response",
    [
        _response(scope=SEND),
        _response(scope=f"{SEND} {READ} https://www.googleapis.com/auth/drive.readonly"),
        _response(scope=f"{SEND} {READ} {SEND}"),
        _response(refresh_token=""),
        _response(token_type="refresh_token"),
        _response(client_id="other-client"),
        _response(token_uri="https://oauth2.example.com/token"),
        _response(expires_in=0),
    ],
    ids=[
        "missing-scope",
        "extra-scope",
        "duplicate-scope",
        "missing-refresh-token",
        "wrong-token-type",
        "client-mismatch",
        "unexpected-token-uri",
        "invalid-expiry",
    ],
)
def test_complete_rejects_invalid_token_responses_and_preserves_token(
    tmp_path: Path, response: dict[str, object]
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data()
    _write_token(token_path, old)
    original = token_path.read_bytes()

    flow = FakeFlow(config, response=response)
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    with pytest.raises(GmailReauthValidationError):
        complete_gmail_reauthorization(
            config,
            request,
            authorization_code="code-bad",
            state=request.state,
            token_path=token_path,
            flow_factory=lambda candidate: flow,
        )

    _assert_token_unchanged(token_path, original)


def test_complete_wrong_state_does_not_call_token_endpoint(tmp_path: Path) -> None:
    config = _config(tmp_path)
    flow = FakeFlow(config)
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    with pytest.raises(GmailReauthValidationError):
        complete_gmail_reauthorization(
            config,
            request,
            authorization_code="code-123",
            state="different-state",
            token_path=tmp_path / "gmail-token.json",
            flow_factory=lambda candidate: flow,
        )

    assert flow.fetch_calls == []


def test_complete_exchange_failure_leaves_token_unchanged(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data()
    _write_token(token_path, old)
    original = token_path.read_bytes()

    flow = FakeFlow(
        config,
        failure=RuntimeError("network failure with client_secret=super-secret"),
    )
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    with pytest.raises(GmailReauthError) as excinfo:
        complete_gmail_reauthorization(
            config,
            request,
            authorization_code="code-123",
            state=request.state,
            token_path=token_path,
            flow_factory=lambda candidate: flow,
        )

    assert "super-secret" not in str(excinfo.value)
    _assert_token_unchanged(token_path, original)


def test_complete_redirect_mismatch_is_rejected_before_exchange(tmp_path: Path) -> None:
    config = _config(tmp_path)
    flow = FakeFlow(config, redirect_uri="http://localhost:2")

    with pytest.raises(GmailReauthValidationError):
        begin_gmail_reauthorization(
            config, flow_factory=lambda candidate: flow
        )

    assert flow.fetch_calls == []
    assert not (tmp_path / "gmail-token.json").exists()


def test_existing_token_client_mismatch_is_not_replaced(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(client_id="other-client")
    _write_token(token_path, old)
    original = token_path.read_bytes()

    with pytest.raises(GmailReauthValidationError):
        load_gmail_reauth_config(
            client_secrets_path=tmp_path / "gmail-client-secret.json",
            token_path=token_path,
        )

    _assert_token_unchanged(token_path, original)


@pytest.mark.parametrize(
    "scopes",
    [
        [SEND],
        [SEND, READ, "https://www.googleapis.com/auth/drive.readonly"],
        [SEND, READ, SEND],
    ],
    ids=["missing-scope", "extra-scope", "duplicate-scope"],
)
def test_existing_token_must_have_exact_scopes(
    tmp_path: Path, scopes: list[str]
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(scopes=scopes)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    with pytest.raises(GmailReauthValidationError):
        load_gmail_reauth_config(
            client_secrets_path=tmp_path / "gmail-client-secret.json",
            token_path=token_path,
        )

    _assert_token_unchanged(token_path, original)


def test_refresh_updates_expired_token_and_persists_private_exact_scopes(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(access_token="old-access", expired=True)
    _write_token(token_path, old)

    def refresher(credentials: object) -> None:
        assert isinstance(credentials, SimpleNamespace) or hasattr(
            credentials, "token"
        )
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = [SEND, READ]  # type: ignore[attr-defined]
        credentials._refresh_token = "new-refresh"  # type: ignore[attr-defined]

    saved = refresh_gmail_access_token(
        config,
        token_path=token_path,
        refresher=refresher,
    )

    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["access_token"] == "new-access"
    assert data["refresh_token"] == "new-refresh"
    assert data["scopes"] == [SEND, READ]
    assert data["token_type"] == "Bearer"
    assert data["client_id"] == CLIENT_ID
    assert "client_secret" not in data


def test_refresh_revoked_token_is_wrapped_and_token_unchanged(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    def refresher(credentials: object) -> None:
        raise RuntimeError("invalid_grant: refresh token revoked")

    with pytest.raises(GmailReauthError) as excinfo:
        refresh_gmail_access_token(
            config,
            token_path=token_path,
            refresher=refresher,
        )

    assert "invalid_grant" in str(excinfo.value.__cause__)
    _assert_token_unchanged(token_path, original)


def test_refresh_with_extra_granted_scopes_is_rejected_and_token_unchanged(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    def refresher(credentials: object) -> None:
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = [  # type: ignore[attr-defined]
            SEND,
            READ,
            "https://www.googleapis.com/auth/drive.readonly",
        ]

    with pytest.raises(GmailScopeError):
        refresh_gmail_access_token(
            config,
            token_path=token_path,
            refresher=refresher,
        )

    _assert_token_unchanged(token_path, original)


def test_build_credentials_rejects_extra_refreshed_scopes_without_saving(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    def refresher(credentials: object) -> None:
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = [  # type: ignore[attr-defined]
            SEND,
            READ,
            "https://www.googleapis.com/auth/drive.readonly",
        ]

    with pytest.raises(GmailScopeError):
        build_gmail_credentials(
            config,
            old,
            refresh=True,
            refresher=refresher,
        )

    _assert_token_unchanged(token_path, original)


def test_build_credentials_rejects_non_exact_scopes_before_refresh(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(
        expired=True,
        scopes=[SEND, READ, "https://www.googleapis.com/auth/drive.readonly"],
    )
    _write_token(token_path, old)
    original = token_path.read_bytes()

    with pytest.raises(GmailScopeError):
        build_gmail_credentials(
            config,
            old,
            refresh=True,
            refresher=lambda credentials: pytest.fail("refresher must not run"),
        )

    _assert_token_unchanged(token_path, original)


def test_build_credentials_rejects_expired_token_without_refresh_token(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(
        access_token="old-access",
        refresh_token="",
        expired=True,
    )
    _write_token(token_path, old)
    original = token_path.read_bytes()

    with pytest.raises(GmailConfigError):
        build_gmail_credentials(
            config,
            old,
            refresh=True,
            refresher=lambda credentials: pytest.fail("refresher must not run"),
        )

    _assert_token_unchanged(token_path, original)


def test_build_sender_expired_token_without_refresh_fails_closed(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(access_token="old-access", refresh_token="", expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    with pytest.raises(GmailConfigError):
        build_gmail_sender(
            GmailConfig(token=config, expected_account="sender@example.com"),
            refresh=True,
            service_factory=lambda: None,
        )

    _assert_token_unchanged(token_path, original)


def test_build_sender_refreshes_expired_token_and_validates_scopes(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(access_token="old-access", expired=True)
    _write_token(token_path, old)

    def refresher(credentials: object) -> None:
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = [SEND, READ]  # type: ignore[attr-defined]
        save_gmail_token(
            config,
            credentials,  # type: ignore[arg-type]
            token_path=token_path,
        )

    sender = build_gmail_sender(
        GmailConfig(token=config, expected_account="sender@example.com"),
        refresh=True,
        refresher=refresher,
        service_factory=lambda: None,
    )

    assert sender is not None
    data = json.loads(token_path.read_text(encoding="utf-8"))
    assert data["access_token"] == "new-access"
    assert data["scopes"] == [SEND, READ]
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600


def test_build_sender_revoked_refresh_does_not_write_token(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    def refresher(credentials: object) -> None:
        raise RuntimeError("invalid_grant: refresh token revoked")

    with pytest.raises(RuntimeError):
        build_gmail_sender(
            GmailConfig(token=config, expected_account="sender@example.com"),
            refresh=True,
            refresher=refresher,
            service_factory=lambda: None,
        )

    _assert_token_unchanged(token_path, original)


@pytest.mark.parametrize(
    "granted_scopes",
    [
        [SEND],
        [SEND, READ, "https://www.googleapis.com/auth/drive.readonly"],
    ],
    ids=["missing-scope", "extra-scope"],
)
def test_refresh_rejects_missing_or_extra_granted_scopes(
    tmp_path: Path, granted_scopes: list[str]
) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    def refresher(credentials: object) -> None:
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = granted_scopes  # type: ignore[attr-defined]

    with pytest.raises(GmailScopeError):
        refresh_gmail_access_token(
            config,
            token_path=token_path,
            refresher=refresher,
        )

    _assert_token_unchanged(token_path, original)


def test_refresh_rejects_empty_granted_scopes(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    original = token_path.read_bytes()

    def refresher(credentials: object) -> None:
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = []  # type: ignore[attr-defined]

    with pytest.raises(GmailScopeError):
        refresh_gmail_access_token(
            config,
            token_path=token_path,
            refresher=refresher,
        )

    _assert_token_unchanged(token_path, original)


def test_refresh_rejects_existing_token_missing_client_id(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    old.pop("client_id")
    _write_token(token_path, old)
    original = token_path.read_bytes()

    with pytest.raises(GmailReauthValidationError):
        refresh_gmail_access_token(
            config,
            token_path=token_path,
            refresher=lambda credentials: pytest.fail("refresher must not run"),
        )

    _assert_token_unchanged(token_path, original)


def test_refresh_does_not_fall_back_to_env_token(tmp_path: Path, monkeypatch) -> None:
    config = _config(tmp_path, token_name="missing-token.json")
    env_token = tmp_path / "env-token.json"
    _write_token(env_token, _token_data(expired=True))
    monkeypatch.setenv("JOBQUEST_GMAIL_TOKEN_FILE", str(env_token))
    missing = tmp_path / "missing-token.json"
    original = b""

    with pytest.raises(GmailConfigError):
        refresh_gmail_access_token(
            config,
            token_path=missing,
            refresher=lambda credentials: pytest.fail("refresher must not run"),
        )

    assert not missing.exists()
    assert env_token.read_bytes() == original or json.loads(
        env_token.read_text(encoding="utf-8")
    )["access_token"] == "old-access"


def test_refresh_preserves_private_mode_when_updating(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(expired=True)
    _write_token(token_path, old)
    token_path.chmod(0o644)

    def refresher(credentials: object) -> None:
        credentials.token = "new-access"  # type: ignore[attr-defined]
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)  # type: ignore[attr-defined]
        credentials._granted_scopes = [SEND, READ]  # type: ignore[attr-defined]

    saved = refresh_gmail_access_token(
        config,
        token_path=token_path,
        refresher=refresher,
    )

    assert stat.S_IMODE(saved.stat().st_mode) == 0o600


def test_complete_directly_loaded_bad_token_is_rejected(tmp_path: Path) -> None:
    config = _config(tmp_path)
    token_path = tmp_path / "gmail-token.json"
    old = _token_data(client_id="other-client")
    _write_token(token_path, old)
    original = token_path.read_bytes()

    flow = FakeFlow(config)
    request = begin_gmail_reauthorization(config, flow_factory=lambda candidate: flow)

    with pytest.raises(GmailReauthValidationError):
        complete_gmail_reauthorization(
            config,
            request,
            authorization_code="code-123",
            state=request.state,
            token_path=token_path,
            flow_factory=lambda candidate: flow,
        )

    assert flow.fetch_calls == []
    _assert_token_unchanged(token_path, original)


def test_complete_accepts_scope_list_response(tmp_path: Path) -> None:
    config = _config(tmp_path)
    flow = FakeFlow(config, response=_response(scope=[SEND, READ]))
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    saved = complete_gmail_reauthorization(
        config,
        request,
        authorization_code="code-list",
        state=request.state,
        token_path=tmp_path / "gmail-token.json",
        flow_factory=lambda candidate: flow,
    )

    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["scopes"] == [SEND, READ]


def test_exchange_helper_accepts_matching_state_and_verifier(tmp_path: Path) -> None:
    config = _config(tmp_path)
    flow = FakeFlow(config)
    request = begin_gmail_reauthorization(
        config, flow_factory=lambda candidate: flow
    )

    saved = exchange_gmail_authorization_code(
        config,
        "code-helper",
        state=request.state,
        code_verifier=request.code_verifier,
        token_path=tmp_path / "gmail-token.json",
        flow_factory=lambda candidate: flow,
    )

    assert saved == tmp_path / "gmail-token.json"
    data = json.loads(saved.read_text(encoding="utf-8"))
    assert data["access_token"] == "new-access"
    assert flow.fetch_calls == [("code-helper", request.code_verifier)]