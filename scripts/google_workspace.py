"""Project-owned Google Workspace OAuth configuration and manual authorization.

JobQuest owns its Google OAuth client configuration here instead of reading a
downloaded client-secret JSON or a token/client secret from a globally modified
Hermes Google Workspace setup.

The OAuth client is configured from:

- JOBQUEST_GOOGLE_CLIENT_ID
- JOBQUEST_GOOGLE_CLIENT_SECRET
- JOBQUEST_GOOGLE_REDIRECT_URI
- JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE (web or installed)
- the Phase 4 Sheets-only scope

The OAuth token is stored separately in a project-local, owner-only JSON file.
Token refresh uses the Google client libraries where supported; refreshed tokens
are written back with mode 0600.

This module supports the documented manual authorization workflow: print the
authorization URL, complete consent in a browser, copy the ``code`` callback
parameter (for example from ``http://localhost:1``), and exchange that code for
a token.  It does not perform OAuth consent, token exchange, refresh, or live
Google API calls during offline use; those require explicit runtime invocation
and Google credentials.

There is intentionally no fallback to a globally modified Hermes Google
Workspace setup.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_TOKEN_FILE = REPO_ROOT / "config/local/google-token.json"
DEFAULT_REDIRECT_URI = "http://localhost:1"

ENV_CLIENT_ID = "JOBQUEST_GOOGLE_CLIENT_ID"
ENV_CLIENT_SECRET = "JOBQUEST_GOOGLE_CLIENT_SECRET"
ENV_REDIRECT_URI = "JOBQUEST_GOOGLE_REDIRECT_URI"
ENV_OAUTH_CLIENT_TYPE = "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE"
ENV_TOKEN_FILE = "JOBQUEST_GOOGLE_TOKEN_FILE"

OAUTH_CLIENT_TYPE_WEB = "web"
OAUTH_CLIENT_TYPE_INSTALLED = "installed"
OAUTH_CLIENT_TYPES = (OAUTH_CLIENT_TYPE_WEB, OAUTH_CLIENT_TYPE_INSTALLED)

GOOGLE_OAUTH_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URI = "https://oauth2.googleapis.com/token"

# Phase 4 Sheets-only scope. The Sheets API needs only this scope for direct
# spreadsheet read/write by spreadsheet ID. Gmail, Drive, and Documents are not
# requested or used by the current Sheets implementation.
GOOGLE_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/spreadsheets",
)


class GoogleWorkspaceConfigError(Exception):
    """Raised when project-owned Google OAuth configuration is invalid."""


@dataclass(frozen=True)
class GoogleWorkspaceConfig:
    """Validated project-owned Google OAuth configuration."""

    client_id: str
    client_secret: str
    redirect_uri: str
    oauth_client_type: str
    token_file: Path
    scopes: tuple[str, ...] = GOOGLE_SCOPES

    def to_dict(self) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "oauth_client_type": self.oauth_client_type,
            "token_file": str(self.token_file),
            "scopes": list(self.scopes),
        }


def resolve_project_path(
    value: str | Path,
    *,
    root: str | Path | None = None,
) -> Path:
    """Resolve a configured path against the JobQuest project root.

    Absolute paths are honored.  Relative paths and ``~`` expansions are
    resolved from ``root`` (the project root by default), never from the
    process working directory.
    """

    project_root = Path(root).expanduser().resolve() if root is not None else REPO_ROOT
    candidate = Path(str(value)).expanduser()
    if not candidate.is_absolute():
        candidate = project_root / candidate
    return candidate.resolve()


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise GoogleWorkspaceConfigError(
            f"cannot read {label} at {path}: {reason}"
        ) from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GoogleWorkspaceConfigError(
            f"{label} at {path} is not valid JSON: "
            f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise GoogleWorkspaceConfigError(
            f"{label} at {path} must contain a JSON object"
        )
    return data


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _missing_env(
    environ: Mapping[str, str],
    names: Sequence[str],
) -> list[str]:
    return [name for name in names if not str(environ.get(name, "")).strip()]


def _validate_redirect_uri(uri: str) -> str:
    parts = urlsplit(uri)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise GoogleWorkspaceConfigError(
            f"JOBQUEST_GOOGLE_REDIRECT_URI must be an http or https URL, got {uri!r}"
        )
    if parts.fragment:
        raise GoogleWorkspaceConfigError(
            "JOBQUEST_GOOGLE_REDIRECT_URI must not contain a fragment"
        )
    return uri


def _validate_client_type(client_type: str) -> str:
    normalized = client_type.strip().lower()
    if normalized not in OAUTH_CLIENT_TYPES:
        raise GoogleWorkspaceConfigError(
            "JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE must be one of "
            f"{', '.join(OAUTH_CLIENT_TYPES)}; got {client_type!r}"
        )
    return normalized


def load_google_workspace_config(
    *,
    environ: Mapping[str, str] | None = None,
    root: str | Path | None = None,
    token_file: str | Path | None = None,
) -> GoogleWorkspaceConfig:
    """Load and validate project-owned Google OAuth configuration.

    Required variables are the client ID, client secret, redirect URI, and OAuth
    client type.  The token file is optional and defaults to a project-local
    path.  Relative paths resolve from the JobQuest project root.  No separate
    downloaded client-credentials JSON is read.
    """

    env = os.environ if environ is None else environ
    project_root = Path(root).expanduser().resolve() if root is not None else REPO_ROOT

    missing = _missing_env(
        env,
        (
            ENV_CLIENT_ID,
            ENV_CLIENT_SECRET,
            ENV_REDIRECT_URI,
            ENV_OAUTH_CLIENT_TYPE,
        ),
    )
    if missing:
        raise GoogleWorkspaceConfigError(
            "missing required Google Workspace configuration: "
            + ", ".join(missing)
        )

    client_id = str(env[ENV_CLIENT_ID]).strip()
    client_secret = str(env[ENV_CLIENT_SECRET])
    redirect_uri = _validate_redirect_uri(str(env[ENV_REDIRECT_URI]).strip())
    oauth_client_type = _validate_client_type(str(env[ENV_OAUTH_CLIENT_TYPE]))

    token_path = (
        resolve_project_path(token_file, root=project_root)
        if token_file is not None
        else resolve_project_path(
            env.get(ENV_TOKEN_FILE) or DEFAULT_TOKEN_FILE,
            root=project_root,
        )
    )

    return GoogleWorkspaceConfig(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        oauth_client_type=oauth_client_type,
        token_file=token_path,
    )


def load_google_oauth_token(
    config: GoogleWorkspaceConfig,
    *,
    token_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load and validate the project-owned OAuth token file.

    The token file must contain an OAuth user token with a refresh token or
    access token.  A client ID in the token, when present, must match the
    configured client.  No global Hermes token is read or substituted.
    """

    path = (
        resolve_project_path(token_path)
        if token_path is not None
        else config.token_file
    )
    if not path.exists():
        raise GoogleWorkspaceConfigError(
            f"OAuth token not found at {path}; the project-owned token is "
            "required and there is no global Hermes fallback"
        )
    data = _read_json(path, "OAuth token")
    if data.get("type") == "service_account":
        raise GoogleWorkspaceConfigError(
            f"OAuth token at {path} is a service-account key, not an "
            "OAuth user token"
        )
    if isinstance(data.get("authorized_user"), dict):
        nested = data["authorized_user"]
        if not _nonempty_string(nested.get("refresh_token")) and not _nonempty_string(
            nested.get("access_token")
        ):
            raise GoogleWorkspaceConfigError(
                f"OAuth token at {path} is incomplete: missing refresh_token "
                "or access_token"
            )
        data = dict(nested)
    if not _nonempty_string(data.get("refresh_token")) and not _nonempty_string(
        data.get("access_token")
    ):
        raise GoogleWorkspaceConfigError(
            f"OAuth token at {path} is incomplete: missing refresh_token "
            "or access_token"
        )
    if "client_id" in data and str(data["client_id"]) != config.client_id:
        raise GoogleWorkspaceConfigError(
            f"OAuth token at {path} has a different client_id than the "
            "configured client"
        )
    if "client_secret" in data and str(data["client_secret"]) != config.client_secret:
        raise GoogleWorkspaceConfigError(
            f"OAuth token at {path} has a different client_secret than the "
            "configured client"
        )
    return data


CredentialFactory = Callable[
    [GoogleWorkspaceConfig, dict[str, Any], Path],
    Any,
]
Refresher = Callable[[Any], None]
ServiceBuilder = Callable[..., Any]


def _parse_expiry(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _naive_utc_expiry(value: Any) -> datetime | None:
    """Return expiry as naive UTC for google-auth's utcnow() comparison.

    The installed google-auth version compares a naive UTC "now" against
    ``credentials.expiry``.  Passing an aware datetime raises TypeError.  The
    instant is preserved by converting to UTC before removing tzinfo.
    """

    expiry = _parse_expiry(value)
    if expiry is None:
        return None
    if expiry.tzinfo is None:
        return expiry
    return expiry.astimezone(timezone.utc).replace(tzinfo=None)


def _token_from_credentials(
    config: GoogleWorkspaceConfig,
    credentials: Any,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "type": "authorized_user",
        "client_id": config.client_id,
    }
    refresh_token = getattr(credentials, "refresh_token", None)
    access_token = getattr(credentials, "token", None)
    token_uri = getattr(credentials, "token_uri", None)
    scopes = getattr(credentials, "scopes", None) or config.scopes
    expiry = getattr(credentials, "expiry", None)

    if refresh_token:
        data["refresh_token"] = refresh_token
    if access_token:
        data["access_token"] = access_token
    if token_uri:
        data["token_uri"] = token_uri
    data["scopes"] = list(scopes)
    if expiry is not None:
        data["expiry"] = (
            expiry.isoformat() if hasattr(expiry, "isoformat") else str(expiry)
        )
    return data


def _write_private_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=".google-token-",
        dir=str(path.parent),
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass


def save_google_token(
    config: GoogleWorkspaceConfig,
    token_data: Mapping[str, Any],
    token_path: str | Path | None = None,
) -> Path:
    """Persist an OAuth token privately (mode 0600) under the project root."""

    path = (
        resolve_project_path(token_path)
        if token_path is not None
        else config.token_file
    )
    sanitized = {
        key: value
        for key, value in token_data.items()
        if key != "client_secret"
    }
    _write_private_json(path, sanitized)
    return path


def _refresh_and_save(
    config: GoogleWorkspaceConfig,
    credentials: Any,
    token_path: Path,
    refresher: Refresher | None,
) -> None:
    if refresher is not None:
        refresher(credentials)
    else:
        try:
            from google.auth.transport.requests import Request
        except ImportError as exc:
            raise GoogleWorkspaceConfigError(
                "Google auth libraries are not available; cannot refresh the "
                "OAuth token"
            ) from exc
        credentials.refresh(Request())
    save_google_token(
        config,
        _token_from_credentials(config, credentials),
        token_path=token_path,
    )


def build_google_credentials(
    config: GoogleWorkspaceConfig,
    *,
    token_path: str | Path | None = None,
    credentials_factory: CredentialFactory | None = None,
    refresher: Refresher | None = None,
    refresh: bool = True,
) -> Any:
    """Build Google OAuth credentials from the project-owned token file.

    When the token is expired and a refresh token exists, this refreshes through
    the Google client libraries (or an injected refresher in tests) and writes
    the refreshed token back to the project-owned token file.
    """

    path = (
        resolve_project_path(token_path)
        if token_path is not None
        else config.token_file
    )
    token_data = load_google_oauth_token(config, token_path=path)

    if credentials_factory is not None:
        credentials = credentials_factory(config, token_data, path)
        if refresh and getattr(credentials, "expired", False):
            if not getattr(credentials, "refresh_token", None):
                raise GoogleWorkspaceConfigError(
                    "OAuth credentials are expired and no refresh token is "
                    "available; re-run the manual authorization workflow"
                )
            if refresher is None:
                raise GoogleWorkspaceConfigError(
                    "OAuth credentials are expired and no refresh function was supplied"
                )
            _refresh_and_save(config, credentials, path, refresher)
        return credentials

    try:
        from google.oauth2.credentials import Credentials
    except ImportError as exc:
        raise GoogleWorkspaceConfigError(
            "Google auth libraries are not available in this environment; "
            "install the project Google runtime dependencies or run in the "
            "environment that provides them"
        ) from exc

    credentials = Credentials(
        token=token_data.get("access_token"),
        refresh_token=token_data.get("refresh_token"),
        token_uri=token_data.get("token_uri") or GOOGLE_OAUTH_TOKEN_URI,
        client_id=config.client_id,
        client_secret=config.client_secret,
        scopes=list(config.scopes),
        expiry=_naive_utc_expiry(token_data.get("expiry")),
    )

    if refresh and credentials.expired:
        if not credentials.refresh_token:
            raise GoogleWorkspaceConfigError(
                "OAuth credentials are expired and no refresh token is "
                "available; re-run the manual authorization workflow"
            )
        _refresh_and_save(config, credentials, path, refresher)
    return credentials


def oauth_client_config(config: GoogleWorkspaceConfig) -> dict[str, Any]:
    block = (
        OAUTH_CLIENT_TYPE_WEB
        if config.oauth_client_type == OAUTH_CLIENT_TYPE_WEB
        else OAUTH_CLIENT_TYPE_INSTALLED
    )
    return {
        block: {
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "auth_uri": GOOGLE_OAUTH_AUTH_URI,
            "token_uri": GOOGLE_OAUTH_TOKEN_URI,
            "redirect_uris": [config.redirect_uri],
        }
    }


def _flow_for_config(
    config: GoogleWorkspaceConfig,
    flow_factory: Callable[[GoogleWorkspaceConfig], Any] | None,
) -> Any:
    if flow_factory is not None:
        return flow_factory(config)
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError as exc:
        raise GoogleWorkspaceConfigError(
            "google_auth_oauthlib is not available in this environment; "
            "install the project Google OAuth runtime dependencies"
        ) from exc
    return Flow.from_client_config(
        oauth_client_config(config),
        scopes=list(config.scopes),
    )


def _require_web_client_for_manual_flow(config: GoogleWorkspaceConfig) -> None:
    if config.oauth_client_type != OAUTH_CLIENT_TYPE_WEB:
        raise GoogleWorkspaceConfigError(
            "the manual callback-code workflow requires a Web application OAuth "
            "client (JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE=web); "
            f"got {config.oauth_client_type!r}"
        )


def prepare_manual_authorization(
    config: GoogleWorkspaceConfig,
    *,
    flow_factory: Callable[[GoogleWorkspaceConfig], Any] | None = None,
    state: str | None = None,
) -> tuple[str, str]:
    """Build the authorization URL for the manual callback-code workflow.

    Returns the authorization URL and the generated state.  The configured
    redirect URI (by default http://localhost:1) is used by the OAuth client
    configuration and must be registered in Google Cloud for a Web application
    client.  Live consent/redirect behavior is not performed here.
    """

    _require_web_client_for_manual_flow(config)
    flow = _flow_for_config(config, flow_factory)
    kwargs: dict[str, Any] = {
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }
    if state is not None:
        kwargs["state"] = state
    authorization_url, returned_state = flow.authorization_url(**kwargs)
    return authorization_url, returned_state


def exchange_manual_authorization_code(
    config: GoogleWorkspaceConfig,
    code: str,
    *,
    flow_factory: Callable[[GoogleWorkspaceConfig], Any] | None = None,
    token_path: str | Path | None = None,
    token_saver: Callable[
        [GoogleWorkspaceConfig, Mapping[str, Any], Path],
        Path,
    ] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Exchange a manually copied authorization code and persist the token.

    The code must be the ``code`` value from the redirect configured for this
    client.  The redirect URI is passed explicitly to the OAuth flow.  The
    resulting token is stored privately (mode 0600) and omits the client
    secret.
    """

    _require_web_client_for_manual_flow(config)
    if not _nonempty_string(code):
        raise GoogleWorkspaceConfigError(
            "authorization code must be a non-empty string"
        )

    path = (
        resolve_project_path(token_path)
        if token_path is not None
        else config.token_file
    )
    flow = _flow_for_config(config, flow_factory)
    flow.fetch_token(code=str(code).strip(), redirect_uri=config.redirect_uri)
    credentials = flow.credentials
    token_data = _token_from_credentials(config, credentials)
    saver = token_saver or save_google_token
    saved_path = saver(config, token_data, path)
    return credentials, token_data


def build_google_service(
    api: str,
    version: str,
    *,
    config: GoogleWorkspaceConfig | None = None,
    token_path: str | Path | None = None,
    credentials_factory: CredentialFactory | None = None,
    refresher: Refresher | None = None,
    service_builder: ServiceBuilder | None = None,
) -> Any:
    """Build a Google API service using project-owned credentials and token."""

    resolved_config = config or load_google_workspace_config()
    credentials = build_google_credentials(
        resolved_config,
        token_path=token_path,
        credentials_factory=credentials_factory,
        refresher=refresher,
    )

    if service_builder is None:
        try:
            from googleapiclient.discovery import build as imported_builder
        except ImportError as exc:
            raise GoogleWorkspaceConfigError(
                "Google API client libraries are not available in this "
                "environment; install the project Google runtime dependencies "
                "or run in the environment that provides them"
            ) from exc
        service_builder = imported_builder

    try:
        return service_builder(api, version, credentials=credentials)
    except Exception as exc:
        raise GoogleWorkspaceConfigError(
            f"cannot build Google {api} {version} service: {exc}"
        ) from exc
