"""Offline tests for simplified project-owned Google Workspace OAuth config.

These tests never perform OAuth consent, token exchange, refresh, or live Google
API calls.  They use temporary token fixtures, injected flows/credentials, and
injected service builders.
"""

from __future__ import annotations

import json
import stat
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

import scripts.google_workspace as gw
import scripts.jobquest_sheets as jobquest_sheets

REPO_ROOT = Path(__file__).resolve().parents[1]
CLIENT_ID = "test-client-id"
CLIENT_SECRET = "test-client-secret"
REDIRECT_URI = "http://localhost:1"
CLIENT_TYPE = "web"
TOKEN_URI = "https://oauth2.googleapis.com/token"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _token(
    path: Path,
    *,
    client_id: str = CLIENT_ID,
    client_secret: str | None = None,
    refresh_token: str | None = "test-refresh-token",
    access_token: str | None = None,
    expiry: str | None = None,
) -> Path:
    payload: dict[str, Any] = {
        "type": "authorized_user",
        "client_id": client_id,
        "token_uri": TOKEN_URI,
    }
    if client_secret is not None:
        payload["client_secret"] = client_secret
    if refresh_token is not None:
        payload["refresh_token"] = refresh_token
    if access_token is not None:
        payload["access_token"] = access_token
    if expiry is not None:
        payload["expiry"] = expiry
    _write_json(path, payload)
    return path


def _environment(
    *,
    client_id: str = CLIENT_ID,
    client_secret: str = CLIENT_SECRET,
    redirect_uri: str = REDIRECT_URI,
    client_type: str = CLIENT_TYPE,
    token_file: str = "config/local/google-token.json",
) -> dict[str, str]:
    return {
        "JOBQUEST_GOOGLE_CLIENT_ID": client_id,
        "JOBQUEST_GOOGLE_CLIENT_SECRET": client_secret,
        "JOBQUEST_GOOGLE_REDIRECT_URI": redirect_uri,
        "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE": client_type,
        "JOBQUEST_GOOGLE_TOKEN_FILE": token_file,
    }


def _project(tmp_path: Path, *, token: Path | None = None) -> Path:
    root = tmp_path / "project"
    token = token or _token(root / "config/local/google-token.json")
    return root


_ENV_KEYS = {
    "client_id": "JOBQUEST_GOOGLE_CLIENT_ID",
    "client_secret": "JOBQUEST_GOOGLE_CLIENT_SECRET",
    "redirect_uri": "JOBQUEST_GOOGLE_REDIRECT_URI",
    "client_type": "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE",
    "token_file": "JOBQUEST_GOOGLE_TOKEN_FILE",
}


def _load(root: Path, **overrides: str) -> gw.GoogleWorkspaceConfig:
    environment = _environment()
    for key, value in overrides.items():
        environment[_ENV_KEYS.get(key, key)] = value
    return gw.load_google_workspace_config(environ=environment, root=root)


def test_env_example_uses_simplified_client_configuration() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()

    assert values["JOBQUEST_GOOGLE_CLIENT_ID"] == "your-google-oauth-client-id"
    assert values["JOBQUEST_GOOGLE_CLIENT_SECRET"] == (
        "your-google-oauth-client-secret"
    )
    assert values["JOBQUEST_GOOGLE_REDIRECT_URI"] == "http://localhost:1"
    assert values["JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE"] == "web"
    assert "JOBQUEST_GOOGLE_CREDENTIALS_FILE" not in text
    assert "JOBQUEST_GOOGLE_TOKEN_FILE" in text
    assert values["JOBQUEST_GOOGLE_CLIENT_SECRET"] != "***"
    assert len(values["JOBQUEST_GOOGLE_CLIENT_SECRET"]) < 40


def test_sheets_scope_is_minimal_without_unrelated_workspace_scopes() -> None:
    assert gw.GOOGLE_SCOPES == ("https://www.googleapis.com/auth/spreadsheets",)
    assert not any(
        scope in gw.GOOGLE_SCOPES
        for scope in (
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/drive.readonly",
            "https://www.googleapis.com/auth/documents",
        )
    )


def test_naive_utc_expiry_normalizes_aware_expiry_for_google_auth() -> None:
    aware = gw._parse_expiry("2026-12-09T18:35:17.712696Z")
    assert aware is not None
    assert aware.tzinfo is not None

    naive = gw._naive_utc_expiry("2026-12-09T18:35:17.712696Z")
    assert naive == datetime(2026, 12, 9, 18, 35, 17, 712696)
    assert naive.tzinfo is None

    offset = datetime(
        2026,
        12,
        9,
        23,
        35,
        17,
        712696,
        tzinfo=timezone(timedelta(hours=5)),
    )
    assert gw._naive_utc_expiry(offset) == naive


def test_build_google_credentials_normalizes_aware_expiry(tmp_path: Path) -> None:
    pytest.importorskip("google.oauth2.credentials")

    token_path = tmp_path / "google-token.json"
    token_path.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "test-client-id",
                "token_uri": "https://oauth2.googleapis.com/token",
                "refresh_token": "test-refresh-token",
                "scopes": ["https://www.googleapis.com/auth/spreadsheets"],
                "expiry": "2020-01-01T00:00:00Z",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    config = gw.GoogleWorkspaceConfig(
        client_id="test-client-id",
        client_secret="test-client-secret",
        redirect_uri="http://localhost",
        oauth_client_type="installed",
        token_file=token_path,
    )
    seen_expiry: datetime | None = None

    def refresher(credentials: Any) -> None:
        nonlocal seen_expiry
        seen_expiry = credentials.expiry
        credentials.expiry = datetime(2030, 1, 1, 0, 0, 0)
        credentials.token = "new-access-token"

    credentials = gw.build_google_credentials(
        config,
        refresh=True,
        refresher=refresher,
    )

    assert seen_expiry is not None
    assert seen_expiry == datetime(2020, 1, 1, 0, 0, 0)
    assert seen_expiry.tzinfo is None
    assert credentials.expiry == datetime(2030, 1, 1, 0, 0, 0)
    assert credentials.expiry.tzinfo is None
    assert credentials.token == "new-access-token"


def test_expired_token_without_refresh_token_fails_closed(tmp_path: Path) -> None:
    pytest.importorskip("google.oauth2.credentials")

    root = _project(tmp_path)
    token_path = root / "config/local/google-token.json"
    _token(
        token_path,
        access_token="old-access-token",
        refresh_token=None,
        expiry="2020-01-01T00:00:00Z",
    )
    config = _load(root)

    with pytest.raises(
        gw.GoogleWorkspaceConfigError,
        match="expired and no refresh token",
    ):
        gw.build_google_credentials(config, refresh=True)


def test_relative_token_path_resolves_from_project_root_not_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    config = _load(root)

    assert config.token_file == root / "config/local/google-token.json"
    assert config.redirect_uri == REDIRECT_URI
    assert config.oauth_client_type == CLIENT_TYPE
    assert config.client_id == CLIENT_ID
    assert config.client_secret == CLIENT_SECRET
    assert config.scopes == gw.GOOGLE_SCOPES
    assert not hasattr(config, "credentials_file")


def test_missing_required_env_names_every_missing_key(tmp_path: Path) -> None:
    root = _project(tmp_path)
    environment = _environment()
    for name in (
        "JOBQUEST_GOOGLE_CLIENT_ID",
        "JOBQUEST_GOOGLE_CLIENT_SECRET",
        "JOBQUEST_GOOGLE_REDIRECT_URI",
        "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE",
    ):
        environment.pop(name)

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.load_google_workspace_config(environ=environment, root=root)

    message = str(exc_info.value)
    for name in (
        "JOBQUEST_GOOGLE_CLIENT_ID",
        "JOBQUEST_GOOGLE_CLIENT_SECRET",
        "JOBQUEST_GOOGLE_REDIRECT_URI",
        "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE",
    ):
        assert name in message
    assert "JOBQUEST_GOOGLE_CREDENTIALS_FILE" not in message


def test_invalid_redirect_uri_is_rejected(tmp_path: Path) -> None:
    root = _project(tmp_path)

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        _load(root, redirect_uri="ftp://localhost:1/callback")

    assert "JOBQUEST_GOOGLE_REDIRECT_URI" in str(exc_info.value)
    assert "http or https" in str(exc_info.value)


def test_invalid_client_type_is_rejected(tmp_path: Path) -> None:
    root = _project(tmp_path)

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        _load(root, client_type="bogus")

    assert "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE" in str(exc_info.value)
    assert "web" in str(exc_info.value)
    assert "installed" in str(exc_info.value)


def test_malformed_token_is_clear(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / "config/local/google-token.json").write_text("{not-json", encoding="utf-8")

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.build_google_service(
            "sheets",
            "v4",
            config=_load(root),
            credentials_factory=lambda *args: "unused",
        )

    assert "not valid JSON" in str(exc_info.value)
    assert "google-token.json" in str(exc_info.value)


def test_incomplete_token_is_rejected(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / "config/local/google-token.json").write_text(
        json.dumps({"type": "authorized_user"}),
        encoding="utf-8",
    )

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.build_google_service(
            "sheets",
            "v4",
            config=_load(root),
            credentials_factory=lambda *args: "unused",
        )

    assert "incomplete" in str(exc_info.value)
    assert "refresh_token" in str(exc_info.value)


def test_token_client_id_mismatch_is_rejected(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _token(
        root / "config/local/google-token.json",
        client_id="other-client-id",
    )

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.build_google_service(
            "sheets",
            "v4",
            config=_load(root),
            credentials_factory=lambda *args: "unused",
        )

    assert "different client_id" in str(exc_info.value)


def test_token_client_secret_mismatch_is_rejected(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _token(
        root / "config/local/google-token.json",
        client_secret="other-client-secret",
    )

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.build_google_service(
            "sheets",
            "v4",
            config=_load(root),
            credentials_factory=lambda *args: "unused",
        )

    assert "different client_secret" in str(exc_info.value)


def test_service_account_key_is_not_an_oauth_token(tmp_path: Path) -> None:
    root = _project(tmp_path)
    service_account = {
        "type": "service_account",
        "project_id": "test",
        "private_key_id": "test",
        "private_key": "test-key",
        "client_email": "test@example.iam.gserviceaccount.com",
        "token_uri": TOKEN_URI,
    }
    (root / "config/local/google-token.json").write_text(
        json.dumps(service_account),
        encoding="utf-8",
    )

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.build_google_service(
            "sheets",
            "v4",
            config=_load(root),
            credentials_factory=lambda *args: "unused",
        )

    assert "service-account key" in str(exc_info.value)


def test_missing_token_is_clear_and_does_not_fall_back_to_global(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    global_home = tmp_path / "global-home"
    _token(global_home / ".hermes/google-token.json")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: global_home))

    config = _load(root, token_file="config/local/missing-token.json")

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.build_google_service("sheets", "v4", config=config)

    message = str(exc_info.value)
    assert "OAuth token not found" in message
    assert "no global Hermes fallback" in message
    assert "missing-token.json" in message


def test_build_google_service_uses_project_token_scopes_and_config(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    config = _load(root)
    captured: dict[str, Any] = {}

    def fake_credentials(
        loaded_config: gw.GoogleWorkspaceConfig,
        token_data: dict[str, Any],
        token_path: Path,
    ) -> dict[str, Any]:
        captured["config"] = loaded_config
        captured["token_data"] = token_data
        captured["token_path"] = token_path
        return {"credentials": True}

    def fake_builder(
        api: str,
        version: str,
        *,
        credentials: Any,
    ) -> str:
        captured["api"] = api
        captured["version"] = version
        captured["credentials"] = credentials
        return "service"

    service = gw.build_google_service(
        "sheets",
        "v4",
        config=config,
        credentials_factory=fake_credentials,
        service_builder=fake_builder,
    )

    assert service == "service"
    assert captured["api"] == "sheets"
    assert captured["version"] == "v4"
    assert captured["token_path"] == root / "config/local/google-token.json"
    assert captured["config"].redirect_uri == REDIRECT_URI
    assert captured["config"].oauth_client_type == CLIENT_TYPE
    assert captured["config"].scopes == gw.GOOGLE_SCOPES
    assert captured["token_data"]["refresh_token"] == "test-refresh-token"


def test_refresh_persists_private_token_without_client_secret(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    token_path = root / "config/local/google-token.json"
    _token(token_path, access_token="old-access-token")
    config = _load(root)

    class _ExpiredCredentials:
        expired = True
        refresh_token = "test-refresh-token"
        token = "old-access-token"
        token_uri = TOKEN_URI
        scopes = list(gw.GOOGLE_SCOPES)
        expiry = None

        def __init__(self) -> None:
            self.refresh_calls = 0

        def refresh(self, request: Any) -> None:
            self.refresh_calls += 1
            self.token = "new-access-token"
            self.expired = False
            self.expiry = datetime.now(timezone.utc)

    credentials = _ExpiredCredentials()

    def refresher(creds: _ExpiredCredentials) -> None:
        creds.refresh(None)

    built = gw.build_google_credentials(
        config,
        credentials_factory=lambda *args: credentials,
        refresher=refresher,
    )

    assert built is credentials
    assert credentials.refresh_calls == 1
    saved = json.loads(token_path.read_text(encoding="utf-8"))
    assert saved["access_token"] == "new-access-token"
    assert saved["refresh_token"] == "test-refresh-token"
    assert "client_secret" not in saved
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600


class _FakeCredentials:
    def __init__(
        self,
        *,
        token: str = "new-access-token",
        refresh_token: str = "test-refresh-token",
        expiry: datetime | None = None,
    ) -> None:
        self.token = token
        self.refresh_token = refresh_token
        self.expired = False
        self.expiry = expiry
        self.token_uri = TOKEN_URI
        self.scopes = list(gw.GOOGLE_SCOPES)


class _FakeFlow:
    def __init__(self, credentials: _FakeCredentials | None = None) -> None:
        self.authorization_kwargs: dict[str, Any] | None = None
        self.fetch_kwargs: dict[str, Any] | None = None
        self.credentials = credentials or _FakeCredentials()

    def authorization_url(self, **kwargs: Any) -> tuple[str, str]:
        self.authorization_kwargs = kwargs
        return "https://accounts.example/auth?state=kept", "returned-state"

    def fetch_token(self, **kwargs: Any) -> None:
        self.fetch_kwargs = kwargs


def test_manual_authorization_uses_web_client_and_localhost_redirect(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    config = _load(root)
    flow = _FakeFlow()
    seen: dict[str, Any] = {}

    def flow_factory(loaded_config: gw.GoogleWorkspaceConfig) -> _FakeFlow:
        seen["config"] = loaded_config
        return flow

    authorization_url, state = gw.prepare_manual_authorization(
        config,
        flow_factory=flow_factory,
    )

    assert authorization_url == "https://accounts.example/auth?state=kept"
    assert state == "returned-state"
    assert seen["config"] is config

    client_config = gw.oauth_client_config(config)
    assert client_config["web"]["client_id"] == CLIENT_ID
    assert client_config["web"]["client_secret"] == CLIENT_SECRET
    assert client_config["web"]["redirect_uris"] == [REDIRECT_URI]
    assert client_config["web"]["token_uri"] == TOKEN_URI
    assert flow.authorization_kwargs == {
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }


def test_manual_exchange_uses_code_redirect_and_saves_private_token(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    config = _load(root)
    flow = _FakeFlow(_FakeCredentials(token="new-access-token"))
    seen: dict[str, Any] = {}

    def flow_factory(loaded_config: gw.GoogleWorkspaceConfig) -> _FakeFlow:
        seen["config"] = loaded_config
        return flow

    credentials, token_data = gw.exchange_manual_authorization_code(
        config,
        "  manual-code  ",
        flow_factory=flow_factory,
    )

    assert credentials is flow.credentials
    assert flow.fetch_kwargs == {
        "code": "manual-code",
        "redirect_uri": REDIRECT_URI,
    }
    assert seen["config"] is config
    assert token_data["access_token"] == "new-access-token"
    assert token_data["refresh_token"] == "test-refresh-token"
    assert "client_secret" not in token_data

    saved = json.loads((root / "config/local/google-token.json").read_text())
    assert saved["access_token"] == "new-access-token"
    assert saved["refresh_token"] == "test-refresh-token"
    assert "client_secret" not in saved
    assert stat.S_IMODE(
        (root / "config/local/google-token.json").stat().st_mode
    ) == 0o600


def test_manual_flow_uses_configured_redirect_override(tmp_path: Path) -> None:
    root = _project(tmp_path)
    override = "http://localhost:2/callback"
    config = _load(root, redirect_uri=override)
    flow = _FakeFlow()
    seen: dict[str, Any] = {}

    def flow_factory(loaded_config: gw.GoogleWorkspaceConfig) -> _FakeFlow:
        seen["config"] = loaded_config
        return flow

    gw.prepare_manual_authorization(config, flow_factory=flow_factory)

    assert seen["config"] is config
    assert gw.oauth_client_config(config)["web"]["redirect_uris"] == [override]


def test_manual_flow_rejects_installed_client(tmp_path: Path) -> None:
    root = _project(tmp_path)
    config = _load(root, client_type="installed")

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.prepare_manual_authorization(config)

    assert "Web application OAuth client" in str(exc_info.value)
    assert "installed" in str(exc_info.value)

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        gw.exchange_manual_authorization_code(config, "code")

    assert "Web application OAuth client" in str(exc_info.value)


def test_jobquest_sheets_uses_project_google_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    def fake_build(api: str, version: str) -> str:
        calls.append((api, version))
        return "project-service"

    monkeypatch.setattr(jobquest_sheets, "build_google_service", fake_build)

    assert jobquest_sheets.get_service() == "project-service"
    assert calls == [("sheets", "v4")]


def test_jobquest_sheets_fails_closed_without_project_google_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "JOBQUEST_GOOGLE_CLIENT_ID",
        "JOBQUEST_GOOGLE_CLIENT_SECRET",
        "JOBQUEST_GOOGLE_REDIRECT_URI",
        "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE",
        "JOBQUEST_GOOGLE_TOKEN_FILE",
    ):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(gw.GoogleWorkspaceConfigError) as exc_info:
        jobquest_sheets.get_service()

    message = str(exc_info.value)
    assert "missing required Google Workspace configuration" in message
    assert "JOBQUEST_GOOGLE_REDIRECT_URI" in message
    assert "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE" in message


def test_jobquest_sheets_has_no_global_google_api_dependency() -> None:
    source = Path(jobquest_sheets.__file__).read_text(encoding="utf-8")
    assert "google_api" not in source
    assert "SKILL_SCRIPTS" not in source


def test_gitignore_protects_env_and_google_auth_artifacts() -> None:
    protected = [
        ".env",
        ".env.local",
        "google-token.json",
        "oauth-client-secret.json",
        "client_secret.json",
        "gcp-application-default-credentials.json",
        "config/local/google-token.json",
    ]
    for path in protected:
        result = subprocess.run(
            ["git", "check-ignore", "--quiet", path],
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, f"{path} is not ignored"

    result = subprocess.run(
        ["git", "check-ignore", "--quiet", ".env.example"],
        cwd=REPO_ROOT,
        check=False,
    )
    assert result.returncode != 0, ".env.example must remain trackable"


def test_google_workspace_module_has_no_global_path_fallback() -> None:
    source = Path(gw.__file__).read_text(encoding="utf-8")
    assert ".hermes" not in source
    assert "google_client_secret.json" not in source
    assert "google_token.json" not in source
