"""Project-owned Gmail API transport for the restricted JobQuest pilot.

This module deliberately uses ``users.messages.send`` (POST
``/gmail/v1/users/{userId}/messages/send``), not ``users.messages.insert``.
``messages.insert`` only imports a message into a mailbox; it does not deliver it.
The sending operation returns the created ``Message``, whose ``id`` is used for
read-back reconciliation.

The Gmail authorization is separate from the Phase 4 Sheets-only token.  This
module never reads the global Hermes token or the Sheets token as a fallback.
OAuth is not initiated by import or by offline tests; a caller must explicitly
run the documented manual authorization flow first.

Required scopes for this pilot:
  * ``gmail.send`` for sending
  * ``gmail.readonly`` for read-back/reconciliation

A token must record both scopes.  A token with only one, or with no recorded
scopes, fails closed before any API call.  The adapter accepts an injected
``service_factory`` so offline tests can exercise the real request shapes
without network access.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import default as email_policy
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from scripts.gmail import (
    ENV_APPROVED_RECIPIENT,
    GmailValidationError,
    get_configured_recipient,
)
from scripts.gmail_workbook import XLSX_MIME_TYPE


GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_REQUIRED_SCOPES: tuple[str, ...] = (GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GMAIL_TOKEN_FILE = REPO_ROOT / "config/local/gmail-token.json"
DEFAULT_GMAIL_CLIENT_SECRETS = REPO_ROOT / "config/local/gmail-client-secret.json"

ENV_CLIENT_ID = "JOBQUEST_GMAIL_CLIENT_ID"
ENV_CLIENT_SECRET = "JOBQUEST_GMAIL_CLIENT_SECRET"
ENV_REDIRECT_URI = "JOBQUEST_GMAIL_REDIRECT_URI"
ENV_OAUTH_CLIENT_TYPE = "JOBQUEST_GMAIL_OAUTH_CLIENT_TYPE"
ENV_TOKEN_FILE = "JOBQUEST_GMAIL_TOKEN_FILE"
ENV_EXPECTED_ACCOUNT = "JOBQUEST_GMAIL_EXPECTED_ACCOUNT"
ENV_CLIENT_SECRETS = "JOBQUEST_GMAIL_CLIENT_SECRETS"

GOOGLE_OAUTH_TOKEN_URI = "https://oauth2.googleapis.com/token"


class GmailConfigError(Exception):
    """Raised when project-owned Gmail OAuth configuration is invalid."""


class GmailScopeError(GmailConfigError):
    """Raised when a token lacks a required Gmail scope."""


class GmailTransportError(RuntimeError):
    """Raised when a Gmail API call returns an unusable response."""


@dataclass(frozen=True)
class GmailTokenConfig:
    """Project-owned Gmail OAuth configuration.

    The token file is separate from the Sheets token.  Relative paths resolve
    against the JobQuest repository root, never a global or environment token.
    """

    client_id: str
    client_secret: str
    redirect_uri: str
    oauth_client_type: str
    token_file: Path
    scopes: tuple[str, ...] = GMAIL_REQUIRED_SCOPES

    def to_dict(self) -> dict[str, Any]:
        return {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "oauth_client_type": self.oauth_client_type,
            "token_file": str(self.token_file),
            "scopes": list(self.scopes),
        }


@dataclass(frozen=True)
class GmailConfig:
    """Project-owned Gmail OAuth/token config plus the pinned sender account."""

    token: GmailTokenConfig
    expected_account: str

    def __post_init__(self) -> None:
        if not self.expected_account or not self.expected_account.strip():
            raise GmailConfigError("Gmail expected account is required")
        if self.token.scopes != GMAIL_REQUIRED_SCOPES:
            raise GmailConfigError("Gmail token scopes must be exactly gmail.send and gmail.readonly")

    def to_dict(self) -> dict[str, Any]:
        return {
            "expected_account": self.expected_account,
            "token": self.token.to_dict(),
        }


def _gmail_client_block(
    data: Mapping[str, Any],
) -> tuple[Mapping[str, Any], str]:
    installed = data.get("installed")
    web = data.get("web")
    if isinstance(installed, dict):
        return installed, "installed"
    if isinstance(web, dict):
        return web, "web"
    if "client_id" in data and "client_secret" in data:
        return data, "installed"
    raise GmailConfigError("Gmail OAuth client JSON must contain an installed or web client block")


def load_gmail_config(
    *,
    client_secrets_path: str | Path | None = None,
    token_path: str | Path | None = None,
    expected_account: str | None = None,
) -> GmailConfig:
    """Load the separate Gmail client-secret and token files without fallback.

    The client JSON supplies the OAuth client ID/secret and redirect URI. The
    token file is validated separately for matching client ID and both scopes.
    No Sheets, global Hermes, or environment token fallback is used.
    """

    client_path = Path(
        client_secrets_path
        or os.environ.get(ENV_CLIENT_SECRETS)
        or DEFAULT_GMAIL_CLIENT_SECRETS
    )
    token_file = Path(
        token_path or os.environ.get(ENV_TOKEN_FILE) or DEFAULT_GMAIL_TOKEN_FILE
    )
    expected = (
        expected_account
        or os.environ.get(ENV_EXPECTED_ACCOUNT)
        or ""
    ).strip()
    if not expected:
        raise GmailConfigError(
            "Gmail expected account is required; set "
            f"{ENV_EXPECTED_ACCOUNT} or pass expected_account"
        )

    data = _read_json(client_path, "Gmail OAuth client")
    block, client_type = _gmail_client_block(data)
    client_id = str(block.get("client_id") or "").strip()
    client_secret = str(block.get("client_secret") or "").strip()
    redirect_uris = block.get("redirect_uris") or []
    if not client_id or not client_secret:
        raise GmailConfigError("Gmail OAuth client JSON is missing client_id or client_secret")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        raise GmailConfigError("Gmail OAuth client JSON is missing redirect_uris")
    redirect_uri = str(redirect_uris[0]).strip()
    if not redirect_uri.startswith(("https://", "http://")):
        raise GmailConfigError("Gmail OAuth redirect URI must be http or https")

    token_config = GmailTokenConfig(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        oauth_client_type=client_type,
        token_file=token_file,
    )
    # Fail before constructing a sender if the token is missing, scoped wrong,
    # or bound to a different client.
    load_gmail_token(token_config)
    return GmailConfig(token=token_config, expected_account=expected)


def build_gmail_sender(
    config: GmailConfig,
    *,
    service_factory: Callable[[], Any] | None = None,
    refresh: bool = False,
    refresher: Callable[[Any], None] | None = None,
) -> GmailApiSender:
    """Construct the real Gmail transport from a validated project config."""

    return GmailApiSender.from_token_config(
        config.token,
        expected_account=config.expected_account,
        service_factory=service_factory,
        refresh=refresh,
        refresher=refresher,
    )


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GmailConfigError(
            f"cannot read {label} at {path}: {exc.strerror or exc}"
        ) from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GmailConfigError(
            f"{label} at {path} is not valid JSON: "
            f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise GmailConfigError(f"{label} at {path} must contain a JSON object")
    return data


def _resolve_path(value: str | Path) -> Path:
    candidate = Path(str(value)).expanduser()
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    return candidate.resolve()


def load_gmail_token(
    config: GmailTokenConfig,
    *,
    token_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load and validate the project-owned Gmail token.

    The token must be an OAuth user token with a refresh token or access token,
    a matching client ID, and both required scopes recorded.  Missing scopes are
    a hard error; the adapter will not fall back to a broader or different token.
    """

    path = _resolve_path(token_path) if token_path is not None else config.token_file
    data = _read_json(path, "Gmail OAuth token")
    nested = data.get("token") if isinstance(data.get("token"), dict) else data
    if not isinstance(nested, dict):
        raise GmailConfigError(f"Gmail OAuth token at {path} is incomplete")
    if not nested.get("refresh_token") and not nested.get("access_token"):
        raise GmailConfigError(
            f"Gmail OAuth token at {path} is incomplete: missing refresh_token "
            "or access_token"
        )
    token_client_id = nested.get("client_id")
    if token_client_id and str(token_client_id) != config.client_id:
        raise GmailConfigError(
            f"Gmail OAuth token at {path} has a different client_id than the "
            "configured project client"
        )
    scopes = nested.get("scopes")
    if not isinstance(scopes, list) or not scopes:
        raise GmailScopeError(
            f"Gmail OAuth token at {path} does not record scopes; reauthorize "
            "with gmail.send and gmail.readonly"
        )
    missing = [scope for scope in config.scopes if scope not in scopes]
    if missing:
        raise GmailScopeError(
            "Gmail OAuth token at "
            f"{path} is missing required scope(s): {', '.join(missing)}"
        )
    if not nested.get("expiry") and nested.get("expires_in") is not None:
        try:
            lifetime = int(nested["expires_in"])
        except (TypeError, ValueError) as exc:
            raise GmailConfigError(
                "Gmail token expires_in is not a valid integer"
            ) from exc
        if lifetime <= 0:
            raise GmailConfigError("Gmail token expires_in must be positive")
        issued_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        nested["expiry"] = (issued_at + timedelta(seconds=lifetime)).isoformat()
    return nested


def _gmail_token_expiry(token_data: Mapping[str, Any]) -> datetime | None:
    """Return token expiry as naive UTC, supporting expiry and expires_in.

    The project token format uses ``expires_in`` (relative seconds) in some
    installations and ``expiry`` (absolute timestamp) in others.  Treating a
    missing absolute expiry as non-expired caused stale access tokens to be
    used without refresh.
    """

    expiry = token_data.get("expiry")
    if expiry:
        if isinstance(expiry, str):
            try:
                parsed = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            except ValueError as exc:
                raise GmailConfigError(
                    f"Gmail token expiry is not a valid ISO timestamp: {expiry}"
                ) from exc
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        if isinstance(expiry, datetime):
            if expiry.tzinfo is None:
                return expiry
            return expiry.astimezone(timezone.utc).replace(tzinfo=None)
        raise GmailConfigError("Gmail token expiry is not a valid ISO timestamp")

    expires_in = token_data.get("expires_in")
    if expires_in is not None:
        try:
            seconds = int(expires_in)
        except (TypeError, ValueError) as exc:
            raise GmailConfigError(
                f"Gmail token expires_in is not a valid integer: {expires_in!r}"
            ) from exc
        if seconds <= 0:
            raise GmailConfigError("Gmail token expires_in must be positive")
        return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=seconds)

    return None


def _write_private_json(path: Path, data: Mapping[str, Any]) -> None:
    """Atomically replace a private token file with mode 0600."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=".gmail-token-",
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


def save_gmail_token(
    config: GmailTokenConfig,
    credentials: Any,
    token_path: str | Path | None = None,
) -> Path:
    """Persist refreshed Gmail credentials privately without a client secret."""

    path = _resolve_path(token_path) if token_path is not None else config.token_file
    expiry = getattr(credentials, "expiry", None)
    data: dict[str, Any] = {
        "type": "authorized_user",
        "client_id": config.client_id,
        "refresh_token": getattr(credentials, "refresh_token", None),
        "access_token": getattr(credentials, "token", None),
        "token_uri": getattr(credentials, "token_uri", None)
        or GOOGLE_OAUTH_TOKEN_URI,
        "scopes": list(
            getattr(credentials, "granted_scopes", None)
            or getattr(credentials, "scopes", None)
            or config.scopes
        ),
        "token_type": "Bearer",
    }
    if expiry is not None:
        if isinstance(expiry, str):
            expiry_dt = _gmail_token_expiry({"expiry": expiry})
            if expiry_dt is None:
                raise GmailConfigError("Gmail token expiry is not a valid ISO timestamp")
        else:
            expiry_dt = (
                expiry.replace(tzinfo=None)
                if expiry.tzinfo is None
                else expiry.astimezone(timezone.utc).replace(tzinfo=None)
            )
        data["expiry"] = expiry_dt.replace(tzinfo=timezone.utc).isoformat()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        data["expires_in"] = max(0, int((expiry_dt - now).total_seconds()))
    else:
        data["expiry"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        data["expires_in"] = 3600
    _write_private_json(path, data)
    return path


def _normalize_credentials_expiry(credentials: Any) -> None:
    """Make google-auth credentials use naive UTC expiry, as it expects."""

    expiry = getattr(credentials, "expiry", None)
    if isinstance(expiry, datetime) and expiry.tzinfo is not None:
        try:
            credentials.expiry = expiry.astimezone(timezone.utc).replace(tzinfo=None)
        except Exception:  # noqa: BLE001 - leave the original value for validation
            pass


def _scope_set(value: Any) -> frozenset[str] | None:
    if isinstance(value, str):
        return frozenset(value.split())
    if isinstance(value, (list, tuple, set, frozenset)):
        return frozenset(str(item) for item in value)
    return None


def _granted_scopes_for_validation(
    credentials: Any,
    token_data: Mapping[str, Any],
) -> Any:
    granted = getattr(credentials, "granted_scopes", None)
    if granted is not None:
        return granted
    token_scopes = token_data.get("scopes")
    # If the original token itself has extra scopes, a refreshed object that
    # only exposes requested scopes must not silently downgrade or hide them.
    if _scope_set(token_scopes) != frozenset(GMAIL_REQUIRED_SCOPES):
        return token_scopes
    scopes = getattr(credentials, "scopes", None)
    if scopes is not None and _scope_set(scopes) != _scope_set(token_scopes):
        return scopes
    return token_scopes


def _validate_refreshed_credentials(
    credentials: Any,
    token_data: Mapping[str, Any],
) -> None:
    """Validate a completed refresh before persisting it.

    A refresh response must grant exactly the two pilot scopes and must include
    a usable access and refresh token.  The original token file is not touched
    unless every check passes.
    """

    granted = _granted_scopes_for_validation(credentials, token_data)
    if granted is None:
        # google-auth leaves granted_scopes unset when the token response omits
        # the scope field.  In that case the original scopes are unchanged.
        granted = token_data.get("scopes")
    # An explicitly empty granted_scopes list is not a fallback case: the
    # authorization server granted no scopes, so the refresh must be rejected.
    granted_scopes = _scope_set(granted)
    if granted_scopes is None or granted_scopes != frozenset(GMAIL_REQUIRED_SCOPES):
        missing = [
            scope
            for scope in GMAIL_REQUIRED_SCOPES
            if scope not in (granted_scopes or frozenset())
        ]
        extra = sorted(
            scope
            for scope in (granted_scopes or frozenset())
            if scope not in GMAIL_REQUIRED_SCOPES
        )
        details: list[str] = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("extra " + ", ".join(extra))
        raise GmailScopeError(
            "Gmail refresh response does not have the exact required scopes"
            + (": " + "; ".join(details) if details else "")
        )

    access_token = getattr(credentials, "token", None)
    if not isinstance(access_token, str) or not access_token.strip():
        raise GmailConfigError(
            "Gmail refresh response did not include an access token"
        )
    refresh_token = getattr(credentials, "refresh_token", None)
    if not isinstance(refresh_token, str) or not refresh_token.strip():
        raise GmailConfigError(
            "Gmail refresh response did not include a refresh token"
        )

    expiry = getattr(credentials, "expiry", None)
    if isinstance(expiry, str):
        try:
            parsed_expiry = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GmailConfigError(
                "Gmail refresh response expiry is not a valid ISO timestamp"
            ) from exc
        if parsed_expiry.tzinfo is None:
            parsed_expiry = parsed_expiry.replace(tzinfo=timezone.utc)
        expiry = parsed_expiry.astimezone(timezone.utc).replace(tzinfo=None)
    elif isinstance(expiry, datetime):
        expiry = (
            expiry.replace(tzinfo=None)
            if expiry.tzinfo is None
            else expiry.astimezone(timezone.utc).replace(tzinfo=None)
        )
    if expiry is not None and expiry <= datetime.now(timezone.utc).replace(
        tzinfo=None
    ):
        raise GmailConfigError("Gmail credentials remain expired after refresh")


def build_gmail_credentials(
    config: GmailTokenConfig,
    token_data: Mapping[str, Any],
    *,
    refresh: bool = False,
    refresher: Callable[[Any], None] | None = None,
) -> Any:
    """Build Google OAuth credentials from the project-owned Gmail token.

    This is the only place Gmail credentials are constructed.  The Google client
    libraries are imported lazily so the offline suite remains dependency-free.
    """

    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
    except ImportError as exc:
        raise GmailConfigError(
            "Google Auth libraries are required for Gmail; install the optional "
            "Gmail extra (google-auth, google-api-python-client)"
        ) from exc

    expiry = _gmail_token_expiry(token_data)

    if refresh:
        recorded_scopes = token_data.get("scopes")
        if recorded_scopes is not None:
            granted_scopes = _scope_set(recorded_scopes)
            if granted_scopes != frozenset(GMAIL_REQUIRED_SCOPES):
                missing = [
                    scope
                    for scope in GMAIL_REQUIRED_SCOPES
                    if scope not in (granted_scopes or frozenset())
                ]
                extra = sorted(
                    scope
                    for scope in (granted_scopes or frozenset())
                    if scope not in GMAIL_REQUIRED_SCOPES
                )
                details = []
                if missing:
                    details.append("missing " + ", ".join(missing))
                if extra:
                    details.append("extra " + ", ".join(extra))
                raise GmailScopeError(
                    "Gmail token scopes must be exactly gmail.send and "
                    "gmail.readonly before refresh"
                    + (": " + "; ".join(details) if details else "")
                )

    credentials = Credentials(
        token=token_data.get("access_token"),
        refresh_token=token_data.get("refresh_token"),
        token_uri=token_data.get("token_uri") or GOOGLE_OAUTH_TOKEN_URI,
        client_id=config.client_id,
        client_secret=config.client_secret,
        scopes=list(config.scopes),
        expiry=expiry,
    )
    if refresh and credentials.expired:
        if not getattr(credentials, "refresh_token", None):
            raise GmailConfigError(
                "Gmail credentials are expired and no refresh token is available"
            )
        if refresher is None:
            raise GmailConfigError(
                "Gmail credentials are expired and no refresh function was supplied"
            )
        refresher(credentials)
        _normalize_credentials_expiry(credentials)
        _validate_refreshed_credentials(credentials, token_data)
        if getattr(credentials, "expired", False):
            raise GmailConfigError("Gmail credentials remain expired after refresh")
    return credentials


def _validate_scopes(credentials: Any, scopes: Sequence[str] | None = None) -> None:
    actual = getattr(credentials, "scopes", None)
    if actual is None:
        if scopes is None:
            raise GmailScopeError(
                "Gmail credentials do not record scopes; reauthorize with "
                "gmail.send and gmail.readonly"
            )
        actual = list(scopes)
    missing = [scope for scope in GMAIL_REQUIRED_SCOPES if scope not in actual]
    if missing:
        raise GmailScopeError(
            "Gmail credentials are missing required scope(s): "
            + ", ".join(missing)
        )


def _decode_base64_url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _attachment_metadata(part: Mapping[str, Any]) -> dict[str, Any] | None:
    filename = str(part.get("filename") or "")
    if not filename:
        return None
    body = part.get("body")
    body = body if isinstance(body, Mapping) else {}
    data = body.get("data")
    raw: bytes | None = None
    if isinstance(data, str) and data:
        try:
            raw = _decode_base64_url(data)
        except Exception:
            raw = None
    return {
        "filename": filename,
        "content_type": str(part.get("mimeType") or "application/octet-stream"),
        "byte_length": len(raw) if raw is not None else body.get("size"),
        "sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
        "part_id": str(part.get("partId") or ""),
    }


def _collect_attachments(payload: Any) -> list[dict[str, Any]]:
    attachments: list[dict[str, Any]] = []

    def walk(part: Any) -> None:
        if not isinstance(part, Mapping):
            return
        metadata = _attachment_metadata(part)
        if metadata is not None:
            attachments.append(metadata)
        for child in part.get("parts") or []:
            walk(child)

    walk(payload)
    return attachments


class GmailApiSender:
    """Gmail API sender and read-back using ``messages.send``.

    ``send`` serializes the approved report to a MIME message with only the
    approved recipient, subject, and JobQuest correlation headers.  It calls
    ``users().messages().send`` and returns the provider message ID.
    ``read_back`` calls ``users().messages().get`` (or a subject-scoped ``list``
    when no message ID is available) and returns the correlation headers so the
    policy can reconcile by send ID/run ID/report hash.
    """

    def __init__(
        self,
        credentials: Any,
        *,
        expected_account: str,
        service_factory: Callable[[], Any] | None = None,
        scopes: Sequence[str] | None = None,
    ) -> None:
        self._credentials = credentials
        self._expected_account = expected_account.strip()
        if not self._expected_account:
            raise GmailConfigError("Gmail expected account is required")
        self._service_factory = service_factory
        _validate_scopes(credentials, scopes)

    def _fetch_profile(self) -> str:
        try:
            profile = (
                self._service()
                .users()
                .getProfile(userId="me")
                .execute()
            )
        except Exception as exc:
            raise GmailTransportError(
                "Unable to verify the authenticated Gmail sender identity"
            ) from exc
        sender_email = profile.get("emailAddress") if isinstance(profile, Mapping) else None
        if not sender_email:
            raise GmailTransportError(
                "Gmail profile did not return an authenticated email address"
            )
        sender_email = str(sender_email)
        if sender_email != self._expected_account:
            raise GmailTransportError(
                "Gmail authenticated account does not match the configured expected account"
            )
        return sender_email

    def assert_sender_ready(self) -> str:
        """Verify the profile account before any send attempt."""

        return self._fetch_profile()

    @classmethod
    def from_token_config(
        cls,
        config: GmailTokenConfig,
        *,
        expected_account: str,
        token_path: str | Path | None = None,
        service_factory: Callable[[], Any] | None = None,
        refresh: bool = False,
        refresher: Callable[[Any], None] | None = None,
    ) -> "GmailApiSender":
        token_data = load_gmail_token(config, token_path=token_path)
        if refresh and refresher is None:
            resolved_path = (
                _resolve_path(token_path)
                if token_path is not None
                else config.token_file
            )

            def auto_refresher(credentials: Any) -> None:
                from google.auth.transport.requests import Request

                credentials.refresh(Request())
                _normalize_credentials_expiry(credentials)
                _validate_refreshed_credentials(credentials, token_data)
                save_gmail_token(config, credentials, token_path=resolved_path)

            refresher = auto_refresher
        credentials = build_gmail_credentials(
            config,
            token_data,
            refresh=refresh,
            refresher=refresher,
        )
        return cls(
            credentials,
            expected_account=expected_account,
            service_factory=service_factory,
        )

    def _service(self) -> Any:
        if self._service_factory is None:
            try:
                from googleapiclient.discovery import build
            except ImportError as exc:
                raise GmailTransportError(
                    "google-api-python-client is required for the Gmail API; "
                    "install the optional Gmail extra"
                ) from exc
            return build("gmail", "v1", credentials=self._credentials, cache_discovery=False)
        return self._service_factory()

    def _encode_message(self, message: Mapping[str, Any]) -> str:
        report = message.get("report")
        if not isinstance(report, Mapping):
            raise GmailTransportError("Gmail message report must be an object")
        attachment = message.get("attachment")
        if not isinstance(attachment, Mapping):
            raise GmailTransportError(
                "Gmail report requires an Excel workbook attachment"
            )
        filename = str(attachment.get("filename") or "")
        content_type = str(attachment.get("content_type") or "")
        data = attachment.get("data")
        if not filename.lower().endswith(".xlsx"):
            raise GmailTransportError("Gmail attachment filename must end in .xlsx")
        if content_type != XLSX_MIME_TYPE:
            raise GmailTransportError("Gmail attachment MIME type is not xlsx")
        if not isinstance(data, (bytes, bytearray)):
            raise GmailTransportError("Gmail attachment data must be bytes")
        data = bytes(data)
        try:
            configured_recipient = get_configured_recipient()
        except GmailValidationError as exc:
            raise GmailTransportError(
                f"Gmail approved recipient is not configured or valid: {exc}"
            ) from exc
        if not configured_recipient:
            raise GmailTransportError(
                f"Gmail approved recipient is required; set {ENV_APPROVED_RECIPIENT}"
            )
        if message.get("to") != configured_recipient:
            raise GmailTransportError(
                "Gmail transport is restricted to the configured approved recipient"
            )
        if message.get("cc") or message.get("bcc"):
            raise GmailTransportError(
                "Gmail transport rejects Cc/Bcc recipients"
            )
        send_id = str(message.get("send_id") or "")
        run_id = str(message.get("run_id") or "")
        report_hash = str(message.get("report_hash") or "")
        subject = f"JobQuest report {send_id} {run_id}".strip()
        recommendations = report.get("recommendations")
        recommendation_count = len(recommendations) if isinstance(recommendations, list) else 0
        body = (
            f"JobQuest live pilot report for run {run_id or 'unknown'} "
            "is attached as an Excel workbook.\n\n"
            f"Run number: {report.get('run_number', '')}\n"
            f"Recommended jobs: {recommendation_count}\n"
            "The workbook uses the JobQuest Tracker columns and includes the "
            "recommended job rows.\n"
        )
        msg = EmailMessage()
        msg["To"] = configured_recipient
        msg["Subject"] = subject
        sender_email = self._fetch_profile()
        msg["From"] = sender_email
        msg["MIME-Version"] = "1.0"
        msg.set_content(body)
        msg.add_attachment(
            data,
            maintype="application",
            subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=filename,
        )
        if send_id:
            msg["X-JobQuest-Send-Id"] = send_id
        if run_id:
            msg["X-JobQuest-Run-Id"] = run_id
        if report_hash:
            msg["X-JobQuest-Report-Hash"] = report_hash
        raw = msg.as_bytes(policy=email_policy)
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    def send(self, message: Mapping[str, Any]) -> dict[str, Any]:
        # Transport-level defense in depth. Full policy (feature, recipient,
        # pilot authorization, limits, idempotency) is enforced by
        # send_gmail_report; this guard prevents an accidental direct send
        # when the feature is switched off.
        from scripts.gmail import gmail_enabled_setting

        if not gmail_enabled_setting():
            return {"status": "denied", "reason": "Gmail is not enabled"}
        raw = self._encode_message(message)
        response = (
            self._service()
            .users()
            .messages()
            .send(userId="me", body={"raw": raw})
            .execute()
        )
        message_id = response.get("id") if isinstance(response, dict) else None
        if not message_id:
            raise GmailTransportError("Gmail send response did not include a message id")
        return {
            "status": "sent",
            "message_id": str(message_id),
            "thread_id": str(response.get("threadId") or ""),
        }

    def read_back(self, context: Mapping[str, Any] | str) -> dict[str, Any] | None:
        if isinstance(context, str):
            # A bare message ID cannot prove send/run/report correlation.
            return None
        message_id = str(context.get("message_id") or "")
        if not message_id:
            send_id = str(context.get("send_id") or "")
            run_id = str(context.get("run_id") or "")
            subject = f"JobQuest report {send_id} {run_id}".strip()
            listed = (
                self._service()
                .users()
                .messages()
                .list(userId="me", q=f'subject:"{subject}"', maxResults=5)
                .execute()
            )
            messages = listed.get("messages") or []
            if not messages:
                return None
            message_id = str(messages[0].get("id") or "")
        if not message_id:
            return None
        message = (
            self._service()
            .users()
            .messages()
            .get(userId="me", id=message_id, format="full")
            .execute()
        )
        headers = {
            str(item.get("name", "")).lower(): str(item.get("value", ""))
            for item in (message.get("payload") or {}).get("headers") or []
        }
        send_id = headers.get("x-jobquest-send-id", "")
        run_id = headers.get("x-jobquest-run-id", "")
        report_hash = headers.get("x-jobquest-report-hash", "")
        if not (send_id and run_id and report_hash):
            return None
        attachments = _collect_attachments(message.get("payload"))
        xlsx_attachments = [
            attachment
            for attachment in attachments
            if str(attachment.get("filename") or "").lower().endswith(".xlsx")
        ]
        attachment = (
            xlsx_attachments[0]
            if xlsx_attachments
            else (attachments[0] if attachments else None)
        )
        result = {
            "status": "sent",
            "message_id": str(message.get("id") or message_id),
            "send_id": send_id,
            "run_id": run_id,
            "report_hash": report_hash,
            "attachment": attachment,
        }
        return result
