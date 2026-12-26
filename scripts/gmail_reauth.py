"""Gmail-specific OAuth reauthorization for the restricted JobQuest pilot.

The Gmail transport deliberately keeps its own OAuth client and token separate
from the Sheets token and from any global Hermes credential.  This module adds
an explicit, fail-closed manual reauthorization path for that Gmail token only.

The supported flow is:

1. ``begin_gmail_reauthorization`` builds a Google authorization URL with exactly
   ``gmail.send`` and ``gmail.readonly``, ``access_type=offline`` and
   ``prompt=consent``.  It does not open a browser or contact Google.
2. The operator completes consent in a browser and returns the authorization
   code (or full redirect response) to ``complete_gmail_reauthorization``.
3. The code is exchanged with the same project-owned client and redirect URI.
   The token response must grant exactly the two required scopes, include a
   refresh token, and use the Bearer token type.
4. The validated token is written atomically with mode 0600 and then re-read and
   re-validated.  A failure at any step leaves the existing token untouched.

This module never refreshes the production token automatically.  Refresh is a
separate, caller-invoked operation; expired access tokens with a valid refresh
token are handled by ``build_gmail_sender(config, refresh=True)`` or
``refresh_gmail_access_token``.  No Sheets, global Hermes, or environment token
fallback is used.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs, urlparse

from scripts.gmail_api import (
    DEFAULT_GMAIL_CLIENT_SECRETS,
    DEFAULT_GMAIL_TOKEN_FILE,
    ENV_CLIENT_SECRETS,
    ENV_TOKEN_FILE,
    GMAIL_READ_SCOPE,
    GMAIL_REQUIRED_SCOPES,
    GMAIL_SEND_SCOPE,
    GOOGLE_OAUTH_TOKEN_URI,
    GmailConfigError,
    GmailTokenConfig,
    _gmail_client_block,
    _read_json,
    _resolve_path,
    _validate_refreshed_credentials,
    _write_private_json,
    _normalize_credentials_expiry,
    build_gmail_credentials,
    load_gmail_token,
)

GMAIL_TOKEN_TYPE = "Bearer"
GMAIL_OAUTH_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH_CLIENT_TYPES = ("installed", "web")


class GmailReauthError(GmailConfigError):
    """Raised when Gmail reauthorization cannot be completed safely."""


class GmailReauthValidationError(GmailReauthError):
    """Raised when a Gmail OAuth response or token file fails validation."""


@dataclass(frozen=True)
class GmailAuthorizationRequest:
    """A pending Gmail authorization request bound to one client/verifier/state."""

    authorization_url: str
    state: str
    code_verifier: str
    client_id: str
    redirect_uri: str


FlowFactory = Callable[[GmailTokenConfig], Any]


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _require_nonempty(value: Any, label: str) -> str:
    if not _nonempty(value):
        raise GmailReauthValidationError(f"{label} must be a non-empty string")
    return str(value).strip()


def _validate_config(config: GmailTokenConfig) -> None:
    if not _nonempty(config.client_id):
        raise GmailReauthValidationError("Gmail client_id is required")
    if not _nonempty(config.client_secret):
        raise GmailReauthValidationError("Gmail client_secret is required")
    if config.oauth_client_type not in OAUTH_CLIENT_TYPES:
        raise GmailReauthValidationError(
            "Gmail OAuth client type must be one of "
            f"{', '.join(OAUTH_CLIENT_TYPES)}; got {config.oauth_client_type!r}"
        )
    if tuple(config.scopes) != GMAIL_REQUIRED_SCOPES:
        raise GmailReauthValidationError(
            "Gmail reauthorization scopes must be exactly gmail.send and "
            "gmail.readonly"
        )
    redirect = str(config.redirect_uri)
    parsed = urlparse(redirect)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise GmailReauthValidationError(
            "Gmail redirect URI must be an http or https URL"
        )
    if parsed.fragment:
        raise GmailReauthValidationError(
            "Gmail redirect URI must not contain a fragment"
        )


def _flow_client_config(config: GmailTokenConfig) -> dict[str, Any]:
    return {
        config.oauth_client_type: {
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "auth_uri": GMAIL_OAUTH_AUTH_URI,
            "token_uri": GOOGLE_OAUTH_TOKEN_URI,
            "redirect_uris": [config.redirect_uri],
        }
    }


def _build_flow(
    config: GmailTokenConfig,
    flow_factory: FlowFactory | None = None,
) -> Any:
    if flow_factory is not None:
        return flow_factory(config)
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError as exc:
        raise GmailReauthError(
            "google_auth_oauthlib is required for Gmail reauthorization; "
            "install the project Google OAuth runtime dependencies"
        ) from exc
    return Flow.from_client_config(
        _flow_client_config(config),
        scopes=list(GMAIL_REQUIRED_SCOPES),
        redirect_uri=config.redirect_uri,
    )


def _load_client_config(
    *,
    client_secrets_path: str | Path | None = None,
) -> tuple[Mapping[str, Any], str, str, str, list[str]]:
    path = _resolve_path(
        client_secrets_path
        or os.environ.get(ENV_CLIENT_SECRETS)
        or DEFAULT_GMAIL_CLIENT_SECRETS
    )
    data = _read_json(path, "Gmail OAuth client")
    block, client_type = _gmail_client_block(data)
    client_id = str(block.get("client_id") or "").strip()
    client_secret = str(block.get("client_secret") or "").strip()
    redirect_uris = block.get("redirect_uris") or []
    if not client_id or not client_secret:
        raise GmailReauthValidationError(
            "Gmail OAuth client JSON is missing client_id or client_secret"
        )
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise GmailReauthValidationError(
            "Gmail OAuth client JSON is missing redirect_uris"
        )
    redirects = [str(uri).strip() for uri in redirect_uris]
    if not redirects or not all(redirects):
        raise GmailReauthValidationError(
            "Gmail OAuth client JSON contains an invalid redirect URI"
        )
    redirect_uri = redirects[0]
    parsed = urlparse(redirect_uri)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise GmailReauthValidationError(
            "Gmail OAuth redirect URI must be an http or https URL"
        )
    if parsed.fragment:
        raise GmailReauthValidationError(
            "Gmail OAuth redirect URI must not contain a fragment"
        )
    if client_type not in OAUTH_CLIENT_TYPES:
        raise GmailReauthValidationError(
            "Gmail OAuth client type must be one of "
            f"{', '.join(OAUTH_CLIENT_TYPES)}; got {client_type!r}"
        )
    return block, client_type, client_id, client_secret, redirects


def load_gmail_reauth_config(
    *,
    client_secrets_path: str | Path | None = None,
    token_path: str | Path | None = None,
    expected_account: str | None = None,
) -> GmailTokenConfig:
    """Load the project-owned Gmail client and optional token for reauthorization.

    If the token file exists it must be bound to the same client and must carry
    exactly the two required scopes.  A missing token is allowed for first-time
    authorization; it is then created by the validated exchange.  No Sheets,
    global Hermes, or environment token is read as a fallback.
    """

    _, client_type, client_id, client_secret, redirects = _load_client_config(
        client_secrets_path=client_secrets_path
    )
    redirect_uri = redirects[0]
    token_file = _resolve_path(
        token_path or os.environ.get(ENV_TOKEN_FILE) or DEFAULT_GMAIL_TOKEN_FILE
    )
    config = GmailTokenConfig(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        oauth_client_type=client_type,
        token_file=token_file,
    )
    if token_file.exists():
        try:
            token_data = load_gmail_token(config)
        except GmailConfigError as exc:
            raise GmailReauthValidationError(str(exc)) from exc
        _validate_existing_reauth_token(config, token_data)
    # expected_account is accepted for symmetry with load_gmail_config; the
    # authorization endpoint does not need the mailbox address.
    _ = expected_account
    return config


def _validate_existing_reauth_token(
    config: GmailTokenConfig,
    token_data: Mapping[str, Any],
) -> None:
    """Validate an existing token before reauthorization may replace it."""

    if not isinstance(token_data, dict):
        raise GmailReauthValidationError("Gmail OAuth token must be a JSON object")
    if token_data.get("type") not in (None, "authorized_user"):
        raise GmailReauthValidationError(
            "Gmail OAuth token must be an authorized_user token, not a "
            "service-account or other credential type"
        )
    if token_data.get("client_id") != config.client_id:
        raise GmailReauthValidationError(
            "Gmail OAuth token has a different client_id than the configured "
            "project client; refusing to reauthorize or overwrite it"
        )
    token_uri = token_data.get("token_uri")
    if token_uri not in (None, GOOGLE_OAUTH_TOKEN_URI):
        raise GmailReauthValidationError(
            "Gmail OAuth token has an unexpected token_uri; refusing to use it"
        )
    token_type = token_data.get("token_type")
    if token_type is not None and (
        not isinstance(token_type, str)
        or token_type.casefold() != "bearer"
    ):
        raise GmailReauthValidationError(
            "Gmail OAuth token must use the Bearer token type"
        )
    scopes = token_data.get("scopes")
    if not isinstance(scopes, list):
        raise GmailReauthValidationError(
            "Gmail OAuth token must record scopes; reauthorize with gmail.send "
            "and gmail.readonly"
        )
    if len(scopes) != len(GMAIL_REQUIRED_SCOPES) or set(scopes) != set(
        GMAIL_REQUIRED_SCOPES
    ):
        missing = [
            scope for scope in GMAIL_REQUIRED_SCOPES if scope not in scopes
        ]
        extra = sorted(scope for scope in scopes if scope not in GMAIL_REQUIRED_SCOPES)
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("extra " + ", ".join(extra))
        raise GmailReauthValidationError(
            "Gmail OAuth token does not have the exact required scopes"
            + (": " + "; ".join(details) if details else "")
        )
    if not _nonempty(token_data.get("refresh_token")):
        raise GmailReauthValidationError(
            "Gmail OAuth token has no refresh_token; reauthorization must "
            "obtain one with offline access and explicit consent"
        )


def _response_mapping(response: Any) -> dict[str, Any]:
    if isinstance(response, Mapping):
        return dict(response)
    if hasattr(response, "token") or hasattr(response, "refresh_token"):
        data: dict[str, Any] = {
            "access_token": getattr(response, "token", None),
            "refresh_token": getattr(response, "refresh_token", None),
            "token_type": getattr(response, "token_type", None),
            "expires_in": getattr(response, "expires_in", None),
        }
        scopes = getattr(response, "granted_scopes", None)
        if scopes is None:
            scopes = getattr(response, "scopes", None)
        if scopes is not None:
            data["scope"] = " ".join(str(scope) for scope in scopes)
        return data
    raise GmailReauthValidationError(
        "Gmail OAuth token response must be a mapping or credential object"
    )


def _validate_token_response(
    config: GmailTokenConfig,
    response: Any,
    *,
    require_refresh_token: bool = True,
) -> dict[str, Any]:
    """Validate an OAuth token response and return a normalized token payload."""

    data = _response_mapping(response)
    token_type = data.get("token_type")
    if not isinstance(token_type, str) or token_type.casefold() != "bearer":
        raise GmailReauthValidationError(
            "Gmail OAuth token response has an invalid token_type; expected Bearer"
        )

    scope_value = data.get("scope")
    if scope_value is None:
        granted_scope_values = data.get("granted_scopes")
        if isinstance(granted_scope_values, (list, tuple, set, frozenset)):
            scope_value = " ".join(str(scope) for scope in granted_scope_values)
    if not isinstance(scope_value, str) or not scope_value.strip():
        if isinstance(scope_value, (list, tuple, set, frozenset)):
            scope_value = " ".join(str(scope) for scope in scope_value)
        else:
            raise GmailReauthValidationError(
                "Gmail OAuth token response is missing scope; reauthorize with "
                "gmail.send and gmail.readonly"
            )
    granted = tuple(scope_value.split())
    if len(granted) != len(set(granted)):
        raise GmailReauthValidationError(
            "Gmail OAuth token response contains duplicate scopes"
        )
    if set(granted) != set(GMAIL_REQUIRED_SCOPES) or len(granted) != len(
        GMAIL_REQUIRED_SCOPES
    ):
        missing = [
            scope for scope in GMAIL_REQUIRED_SCOPES if scope not in granted
        ]
        extra = sorted(scope for scope in granted if scope not in GMAIL_REQUIRED_SCOPES)
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("extra " + ", ".join(extra))
        raise GmailReauthValidationError(
            "Gmail OAuth token response does not have the exact required scopes"
            + (": " + "; ".join(details) if details else "")
        )

    if require_refresh_token and not _nonempty(data.get("refresh_token")):
        raise GmailReauthValidationError(
            "Gmail OAuth token response did not include a refresh_token; "
            "offline access and explicit consent are required"
        )
    if not _nonempty(data.get("access_token")):
        raise GmailReauthValidationError(
            "Gmail OAuth token response did not include an access_token"
        )

    expires_in = data.get("expires_in")
    if expires_in is None:
        expires_in = 3600
    try:
        expires_in_int = int(expires_in)
    except (TypeError, ValueError) as exc:
        raise GmailReauthValidationError(
            "Gmail OAuth token response has an invalid expires_in"
        ) from exc
    if expires_in_int <= 0:
        raise GmailReauthValidationError(
            "Gmail OAuth token response expires_in must be positive"
        )

    response_client_id = data.get("client_id")
    if response_client_id is not None and str(response_client_id) != config.client_id:
        raise GmailReauthValidationError(
            "Gmail OAuth token response has a different client_id than the "
            "configured project client"
        )
    response_token_uri = data.get("token_uri")
    if response_token_uri is not None and str(response_token_uri) != GOOGLE_OAUTH_TOKEN_URI:
        raise GmailReauthValidationError(
            "Gmail OAuth token response has an unexpected token_uri"
        )

    return {
        "access_token": str(data["access_token"]).strip(),
        "refresh_token": str(data["refresh_token"]).strip(),
        "token_type": GMAIL_TOKEN_TYPE,
        "scope": " ".join(GMAIL_REQUIRED_SCOPES),
        "expires_in": expires_in_int,
        "token_uri": GOOGLE_OAUTH_TOKEN_URI,
        "client_id": config.client_id,
    }


def _validate_stored_token(
    config: GmailTokenConfig,
    token_data: Mapping[str, Any],
    *,
    require_refresh_token: bool = True,
) -> None:
    if not isinstance(token_data, dict):
        raise GmailReauthValidationError("Gmail OAuth token must be a JSON object")
    if token_data.get("type") != "authorized_user":
        raise GmailReauthValidationError(
            "Gmail OAuth token must have type authorized_user"
        )
    if token_data.get("client_id") != config.client_id:
        raise GmailReauthValidationError(
            "Gmail OAuth token has a different client_id than the configured "
            "project client"
        )
    if token_data.get("token_uri") != GOOGLE_OAUTH_TOKEN_URI:
        raise GmailReauthValidationError(
            "Gmail OAuth token has an unexpected token_uri"
        )
    if token_data.get("token_type") != GMAIL_TOKEN_TYPE:
        raise GmailReauthValidationError(
            "Gmail OAuth token must use the Bearer token type"
        )
    scopes = token_data.get("scopes")
    if not isinstance(scopes, list) or len(scopes) != len(GMAIL_REQUIRED_SCOPES) or set(
        scopes
    ) != set(GMAIL_REQUIRED_SCOPES):
        raise GmailReauthValidationError(
            "Gmail OAuth token does not have the exact required scopes"
        )
    if require_refresh_token and not _nonempty(token_data.get("refresh_token")):
        raise GmailReauthValidationError(
            "Gmail OAuth token does not include a refresh_token"
        )
    if not _nonempty(token_data.get("access_token")):
        raise GmailReauthValidationError(
            "Gmail OAuth token does not include an access_token"
        )


def _save_reauth_token(
    config: GmailTokenConfig,
    response: Mapping[str, Any],
    path: Path,
) -> Path:
    """Atomically write and verify a reauthorized token with mode 0600."""

    expires_in = int(response["expires_in"])
    expiry = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    data = {
        "type": "authorized_user",
        "client_id": config.client_id,
        "refresh_token": response["refresh_token"],
        "access_token": response["access_token"],
        "token_uri": GOOGLE_OAUTH_TOKEN_URI,
        "scopes": list(GMAIL_REQUIRED_SCOPES),
        "token_type": GMAIL_TOKEN_TYPE,
        "expiry": expiry.astimezone(timezone.utc).replace(tzinfo=None).isoformat(),
        "expires_in": expires_in,
    }
    _write_private_json(path, data)
    if stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise GmailReauthValidationError(
            "Gmail OAuth token was not saved with mode 0600"
        )
    saved = _read_json(path, "Gmail OAuth token")
    _validate_stored_token(config, saved, require_refresh_token=True)
    return path


def _validate_authorization_url(config: GmailTokenConfig, url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise GmailReauthValidationError(
            "Gmail authorization URL must be an http or https URL"
        )
    params = parse_qs(parsed.query, keep_blank_values=True)
    scopes = tuple(params.get("scope", [""])[0].split())
    if set(scopes) != set(GMAIL_REQUIRED_SCOPES) or len(scopes) != len(
        GMAIL_REQUIRED_SCOPES
    ):
        raise GmailReauthValidationError(
            "Gmail authorization URL does not request exactly gmail.send and "
            "gmail.readonly"
        )
    if params.get("access_type") != ["offline"]:
        raise GmailReauthValidationError(
            "Gmail authorization URL must request offline access"
        )
    if params.get("prompt") != ["consent"]:
        raise GmailReauthValidationError(
            "Gmail authorization URL must request explicit consent"
        )
    if params.get("client_id") != [config.client_id]:
        raise GmailReauthValidationError(
            "Gmail authorization URL client_id does not match the project client"
        )
    if params.get("redirect_uri") != [config.redirect_uri]:
        raise GmailReauthValidationError(
            "Gmail authorization URL redirect_uri does not match the project client"
        )


def begin_gmail_reauthorization(
    config: GmailTokenConfig,
    *,
    flow_factory: FlowFactory | None = None,
    state: str | None = None,
) -> GmailAuthorizationRequest:
    """Build the Gmail authorization URL without opening a browser or contacting Google.

    The URL requests exactly ``gmail.send`` and ``gmail.readonly`` with offline
    access and explicit consent.  The returned request binds the URL, state and
    PKCE verifier used by the code exchange.
    """

    _validate_config(config)
    flow = _build_flow(config, flow_factory)
    kwargs: dict[str, Any] = {
        "access_type": "offline",
        "prompt": "consent",
    }
    if state is not None:
        if not _nonempty(state):
            raise GmailReauthValidationError("state must be a non-empty string")
        kwargs["state"] = str(state).strip()
    authorization_url, returned_state = flow.authorization_url(**kwargs)
    verifier = getattr(flow, "code_verifier", None)
    if not _nonempty(verifier):
        raise GmailReauthValidationError(
            "Gmail authorization flow did not produce a PKCE code verifier"
        )
    _validate_authorization_url(config, str(authorization_url))
    if not _nonempty(returned_state):
        raise GmailReauthValidationError(
            "Gmail authorization flow did not produce a state value"
        )
    if state is not None and str(returned_state) != str(state).strip():
        raise GmailReauthValidationError(
            "Gmail authorization flow returned a different state"
        )
    return GmailAuthorizationRequest(
        authorization_url=str(authorization_url),
        state=str(returned_state),
        code_verifier=str(verifier),
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
    )


def complete_gmail_reauthorization(
    config: GmailTokenConfig,
    request: GmailAuthorizationRequest,
    *,
    authorization_code: str,
    state: str,
    token_path: str | Path | None = None,
    flow_factory: FlowFactory | None = None,
) -> Path:
    """Exchange an authorization code and atomically store the validated token.

    The state and PKCE verifier must match the request produced by
    ``begin_gmail_reauthorization``.  Any validation or exchange failure raises
    and leaves the existing token file unchanged.
    """

    _validate_config(config)
    if not isinstance(request, GmailAuthorizationRequest):
        raise GmailReauthValidationError(
            "authorization request must be a GmailAuthorizationRequest"
        )
    if (
        request.client_id != config.client_id
        or request.redirect_uri != config.redirect_uri
    ):
        raise GmailReauthValidationError(
            "authorization request client/redirect binding does not match the "
            "configured project client"
        )
    if not _nonempty(state) or str(state) != request.state:
        raise GmailReauthValidationError(
            "Gmail authorization state does not match the pending request"
        )
    if not _nonempty(authorization_code):
        raise GmailReauthValidationError(
            "authorization code must be a non-empty string"
        )
    path = _resolve_path(token_path) if token_path is not None else config.token_file
    if path.exists():
        try:
            existing = load_gmail_token(config, token_path=path)
        except GmailConfigError as exc:
            raise GmailReauthValidationError(str(exc)) from exc
        _validate_existing_reauth_token(config, existing)
    flow = _build_flow(config, flow_factory)
    try:
        response = flow.fetch_token(
            code=str(authorization_code).strip(),
            code_verifier=request.code_verifier,
        )
    except Exception as exc:  # noqa: BLE001 - do not leak token/endpoint details
        raise GmailReauthError(
            "Gmail authorization code exchange failed; no token was written"
        ) from exc
    validated = _validate_token_response(config, response)
    return _save_reauth_token(config, validated, path)


def exchange_gmail_authorization_code(
    config: GmailTokenConfig,
    authorization_code: str,
    *,
    state: str,
    code_verifier: str,
    token_path: str | Path | None = None,
    flow_factory: FlowFactory | None = None,
) -> Path:
    """Convenience wrapper around ``complete_gmail_reauthorization``.

    Use this when the authorization URL/state/verifier were supplied by another
    caller.  The code verifier must be the one bound to the authorization URL.
    """

    request = GmailAuthorizationRequest(
        authorization_url="",
        state=str(state),
        code_verifier=str(code_verifier),
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
    )
    return complete_gmail_reauthorization(
        config,
        request,
        authorization_code=authorization_code,
        state=state,
        token_path=token_path,
        flow_factory=flow_factory,
    )


def refresh_gmail_access_token(
    config: GmailTokenConfig,
    *,
    token_path: str | Path | None = None,
    refresher: Callable[[Any], None] | None = None,
) -> Path:
    """Refresh an expired Gmail access token and atomically persist the result.

    The existing token must be project-owned, client-bound, and scoped exactly
    to the two pilot scopes.  If it is not expired, the path is returned without
    rewriting it.  Refresh failures and scope/token failures leave the original
    token untouched.  No credential fallback is performed.
    """

    path = _resolve_path(token_path) if token_path is not None else config.token_file
    token_data = load_gmail_token(config, token_path=path)
    _validate_existing_reauth_token(config, token_data)
    credentials = build_gmail_credentials(config, token_data, refresh=False)
    if not getattr(credentials, "expired", False):
        return path
    try:
        if refresher is None:
            from google.auth.transport.requests import Request

            credentials.refresh(Request())
        else:
            refresher(credentials)
    except GmailReauthError:
        raise
    except Exception as exc:  # noqa: BLE001 - fail closed without token writes
        raise GmailReauthError(
            "Gmail refresh token is invalid, revoked, or refresh failed; "
            "no token was written"
        ) from exc
    _normalize_credentials_expiry(credentials)
    _validate_refreshed_credentials(credentials, token_data)
    if getattr(credentials, "expired", False):
        raise GmailReauthError("Gmail credentials remain expired after refresh")

    expiry = getattr(credentials, "expiry", None)
    if isinstance(expiry, str):
        try:
            expiry_dt = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GmailReauthError(
                "Gmail refresh response expiry is not a valid ISO timestamp"
            ) from exc
        if expiry_dt.tzinfo is None:
            expiry_dt = expiry_dt.replace(tzinfo=timezone.utc)
        expiry_dt = expiry_dt.astimezone(timezone.utc).replace(tzinfo=None)
    elif isinstance(expiry, datetime):
        expiry_dt = (
            expiry.replace(tzinfo=None)
            if expiry.tzinfo is None
            else expiry.astimezone(timezone.utc).replace(tzinfo=None)
        )
    else:
        raise GmailReauthError("Gmail refresh response has no valid expiry")
    if expiry_dt <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise GmailReauthError("Gmail refresh response returned an expired token")

    expires_in = max(1, int((expiry_dt - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()))
    data = {
        "type": "authorized_user",
        "client_id": config.client_id,
        "refresh_token": getattr(credentials, "refresh_token"),
        "access_token": getattr(credentials, "token"),
        "token_uri": getattr(credentials, "token_uri", None) or GOOGLE_OAUTH_TOKEN_URI,
        "scopes": list(GMAIL_REQUIRED_SCOPES),
        "token_type": GMAIL_TOKEN_TYPE,
        "expiry": expiry_dt.isoformat(),
        "expires_in": expires_in,
    }
    _write_private_json(path, data)
    if stat.S_IMODE(path.stat().st_mode) != 0o600:
        raise GmailReauthError("Gmail refresh token was not saved with mode 0600")
    saved = _read_json(path, "Gmail OAuth token")
    _validate_stored_token(config, saved, require_refresh_token=True)
    return path