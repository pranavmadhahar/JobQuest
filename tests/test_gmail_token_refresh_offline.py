"""Offline tests for Gmail token expiry normalization and safe persistence."""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from pathlib import Path

from scripts.gmail_api import (
    GMAIL_READ_SCOPE,
    GMAIL_SEND_SCOPE,
    GmailApiSender,
    GmailConfig,
    GmailTokenConfig,
    _gmail_token_expiry,
    load_gmail_token,
    save_gmail_token,
)


def _token_config(path: Path) -> GmailTokenConfig:
    return GmailTokenConfig(
        client_id="test-client",
        client_secret="test-secret",
        redirect_uri="http://localhost",
        oauth_client_type="installed",
        token_file=path,
        scopes=(GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE),
    )


def test_gmail_token_expiry_supports_expires_in() -> None:
    before = datetime.now(timezone.utc).replace(tzinfo=None)
    expiry = _gmail_token_expiry({"expires_in": 3600})
    after = datetime.now(timezone.utc).replace(tzinfo=None)

    assert expiry is not None
    assert before + timedelta(seconds=3500) <= expiry <= after + timedelta(seconds=3600)


def test_gmail_token_expiry_prefers_absolute_expiry() -> None:
    absolute = datetime(2030, 1, 1, 12, 0, 0)
    assert _gmail_token_expiry({"expiry": absolute.isoformat()}) == absolute
    assert _gmail_token_expiry({"expiry": absolute.replace(tzinfo=timezone.utc).isoformat()}) == absolute


def test_load_gmail_token_anchors_expires_in_to_file_mtime(tmp_path: Path) -> None:
    token_path = tmp_path / "gmail-token.json"
    token_path.write_text(
        json.dumps(
            {
                "access_token": "expired-access-token",
                "client_id": "test-client",
                "expires_in": 3600,
                "refresh_token": "refresh-token",
                "scopes": [GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE],
            }
        ),
        encoding="utf-8",
    )
    old_time = (datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()
    os.utime(token_path, (old_time, old_time))

    loaded = load_gmail_token(_token_config(token_path))
    expiry = _gmail_token_expiry(loaded)

    assert expiry is not None
    assert expiry < datetime.now(timezone.utc).replace(tzinfo=None)


def test_save_gmail_token_is_private_and_omits_client_secret(tmp_path: Path) -> None:
    token_path = tmp_path / "gmail-token.json"
    config = _token_config(token_path)
    credentials = SimpleNamespace(
        token="new-access-token",
        refresh_token="refresh-token",
        expiry=datetime.now(timezone.utc) + timedelta(hours=1),
        scopes=[GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE],
        granted_scopes=[
            GMAIL_SEND_SCOPE,
            GMAIL_READ_SCOPE,
            "https://www.googleapis.com/auth/drive.readonly",
        ],
        token_uri="https://oauth2.googleapis.com/token",
    )

    saved = save_gmail_token(config, credentials, token_path=token_path)

    assert saved == token_path
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    data = json.loads(token_path.read_text())
    assert "client_secret" not in data
    assert data["client_id"] == "test-client"
    assert data["refresh_token"] == "refresh-token"
    assert data["access_token"] == "new-access-token"
    assert GMAIL_SEND_SCOPE in data["scopes"]
    assert GMAIL_READ_SCOPE in data["scopes"]
    assert "https://www.googleapis.com/auth/drive.readonly" in data["scopes"]
    assert isinstance(data["expires_in"], int)
    assert data["expires_in"] > 0


def test_from_token_config_refreshes_and_saves_expired_token(
    monkeypatch, tmp_path: Path
) -> None:
    token_path = tmp_path / "gmail-token.json"
    token_path.write_text(
        json.dumps(
            {
                "access_token": "old-access-token",
                "client_id": "test-client",
                "expires_in": 60,
                "refresh_token": "refresh-token",
                "scopes": [GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE],
                "token_type": "Bearer",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    token_config = _token_config(token_path)
    config = GmailConfig(token=token_config, expected_account="me@example.com")

    def fake_build(
        token_config_arg: GmailTokenConfig,
        token_data: dict,
        *,
        refresh: bool,
        refresher,
    ):
        assert refresh is True
        assert callable(refresher)
        credentials = SimpleNamespace(
            token="old-access-token",
            refresh_token="refresh-token",
            expiry=datetime.now(timezone.utc) - timedelta(seconds=1),
            scopes=[GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE],
            token_uri="https://oauth2.googleapis.com/token",
        )

        def refresh_credentials(_request):
            credentials.token = "new-access-token"
            credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)

        credentials.refresh = refresh_credentials
        refresher(credentials)
        return credentials

    import scripts.gmail_api as gmail_api

    monkeypatch.setattr(gmail_api, "build_gmail_credentials", fake_build)

    GmailApiSender.from_token_config(
        token_config,
        expected_account="me@example.com",
        token_path=token_path,
        refresh=True,
        service_factory=lambda: None,
    )

    saved = json.loads(token_path.read_text())
    assert saved["access_token"] == "new-access-token"
    assert saved["refresh_token"] == "refresh-token"
    assert saved["expires_in"] > 0
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600