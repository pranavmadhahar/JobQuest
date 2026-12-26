# Project-owned Google Workspace OAuth configuration

## Purpose

JobQuest uses project-owned Google OAuth client settings and a separate
project-owned OAuth token instead of a downloaded client-secret JSON or a
manually modified global Hermes Google Workspace configuration. This applies to
Google Sheets integration; any future Google Workspace call should request only
the scopes it requires.

This document describes configuration, the manual authorization workflow, and
offline validation. It does not claim that live OAuth consent, token exchange,
refresh, or Google API access has been verified.

## Configuration

Add the following to the project's private `.env` file (never to a committed
file):

```dotenv
JOBQUEST_GOOGLE_CLIENT_ID=your-google-oauth-client-id
JOBQUEST_GOOGLE_CLIENT_SECRET=your-google-oauth-client-secret
JOBQUEST_GOOGLE_REDIRECT_URI=http://localhost:1
JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE=web
```

There is no `JOBQUEST_GOOGLE_CREDENTIALS_FILE` and no separate downloaded OAuth
client JSON. The OAuth client is constructed from the client ID, client secret,
redirect URI, OAuth client type, and the Phase 4 Sheets-only scope.

`JOBQUEST_GOOGLE_REDIRECT_URI` is the URI Google must call after consent. The
documented manual workflow uses `http://localhost:1`. For that workflow the
OAuth client must be a Web application client
(`JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE=web`) and the redirect URI must be
registered for that client in Google Cloud. An installed/desktop client type is
accepted for service construction, but the manual callback-code helper rejects
it because that flow requires a Web application client.

The OAuth token is kept in a separate project-local file:

```text
config/local/google-token.json
```

An optional `JOBQUEST_GOOGLE_TOKEN_FILE` override is supported. Relative paths
resolve from the JobQuest project root, not from the process working directory.
Absolute paths are honored.

`config/local/` is private and ignored by Git. New token files are written with
mode `0600`, atomically, and do not contain the client secret. Existing tokens
may contain a client secret from an older format; the loader validates it when
present but does not require it.

## Approved scopes

The Phase 4 minimum scope for Google Sheets operations is:

```text
https://www.googleapis.com/auth/spreadsheets
```

This is the Google Sheets API scope and grants read/write access to the configured spreadsheet by ID. `spreadsheets.readonly` would be enough for a read-only verification, but `cmd_sync` writes, so `spreadsheets` is the minimum single scope that supports both read-only validation and Phase 4 sync writes.

Gmail send, Drive readonly, and Documents are not requested by the project-owned Sheets integration. `jobquest_sheets.py` uses only the Sheets API (`spreadsheets().values`, `batchUpdate`, and `create`); it does not call the Gmail, Drive, or Docs APIs. `drive.readonly` would be needed only for Drive file listing/metadata/search, not direct spreadsheet access; `documents` is for the Google Docs API; `gmail.send` is for Gmail. The shared Hermes Google Workspace skill still includes `drive.readonly` for its general Drive/Docs commands, and `scripts/resume_access.py` retains an opt-in Google Drive/Docs legacy branch for existing configurations; the canonical JobQuest Resume Intelligence source is local and requires no Drive scope. Retain that shared scope only while those general/legacy uses remain; remove it only after disabling them and re-consenting. Add any of them only for a separate feature with separate design/implementation approval.

Do not broaden the requested/configured scope for new Phase 4 authorization.

Project token scope: the project-owned Google Workspace configuration requests only the Google Sheets scope for credential construction and refresh. If an inherited token carries broader scopes, the project configuration still requests only the Google Sheets scope; the project token record is authoritative for this configuration. This document does not reproduce inherited token details.

## Manual callback-code workflow

The supported manual workflow uses an authorization code copied from the OAuth
callback, not a background local server:

1. Reuse the existing OAuth client if it is active and matches the project token. Do not create a replacement client or change the redirect URI as the first response. Only for first-time setup or a disabled/incompatible client, configure a Web application client with redirect URI `http://localhost:1` and the Sheets scope in Google Cloud.
2. Prepare the authorization URL with the project config using
   `access_type=offline` and `prompt=consent`; do not set
   `include_granted_scopes=true`, so only the project's explicitly configured
   Sheets scope is requested and earlier broader grants are not re-added.
3. Open the URL and complete consent. Google redirects to
   `http://localhost:1/?code=...` (the browser may show a connection error if
   nothing is listening; that is expected for manual copy). Copy the `code`
   parameter. If a state parameter was generated, verify it matches.
4. Exchange the copied code with the project config. The helper passes the
   configured redirect URI explicitly, writes the token to
   `config/local/google-token.json` with mode `0600`, and omits the client
   secret from the stored token.

Port 1 is privileged on many systems. Manual code copy does not require
binding that port; if a local callback listener is used instead, account for
the privilege requirement and use only the authorized localhost redirect.

The helper functions are in `scripts/google_workspace.py`:

- `load_google_workspace_config()`
- `prepare_manual_authorization(config, ...) -> (authorization_url, state)`
- `exchange_manual_authorization_code(config, code, ...) -> (credentials, token_data)`
- `save_google_token(config, token_data, ...)`

Generate the authorization URL with the project-owned `.env` loaded:

```bash
cd <jobquest-repo>
/path/to/runtime-python - <<'PY'
from scripts.jobquest_cli import _load_project_env
_load_project_env()
from scripts.google_workspace import (
    load_google_workspace_config,
    prepare_manual_authorization,
)
config = load_google_workspace_config()
authorization_url, state = prepare_manual_authorization(config)
print("STATE:", state)
print("AUTHORIZATION_URL:")
print(authorization_url)
PY
```

Open the printed URL, complete consent, and copy the `code` from the `http://localhost:1/?code=...` redirect. If a state was printed, verify it matches the OAuth callback/state before exchanging.

Exchange the copied code and persist the private token:

```bash
cd <jobquest-repo>
/path/to/runtime-python - <<'PY'
from scripts.jobquest_cli import _load_project_env
_load_project_env()
from scripts.google_workspace import (
    load_google_workspace_config,
    exchange_manual_authorization_code,
)
config = load_google_workspace_config()
code = input("Paste the authorization code: ").strip()
credentials, token_data = exchange_manual_authorization_code(config, code)
print("Token saved:", config.token_file)
PY
```

The token is written to `config/local/google-token.json` with mode `0600` and without the client secret. Do not print or commit the token or client secret.

Runtime use requires `google_auth_oauthlib` for the authorization flow and the
Google auth/API libraries (`google-auth`, `google-api-python-client`) for
credentials/services. Those dependencies are not installed in the current
offline test environment. Install them in the runtime environment before
running the manual flow; keep the offline test environment dependency-free.

## Validation behavior

`scripts/google_workspace.py` loads and validates the project-owned
configuration. Missing client ID, client secret, redirect URI, or OAuth client
type; malformed or incomplete tokens; token client ID/secret mismatches;
service-account keys used as OAuth tokens; and missing tokens all fail closed
with a clear error. Redirect URIs must be http/https without fragments, and the
client type must be `web` or `installed`.

The loader never falls back to `~/.hermes/google_token.json` or a global client
secret. If the project token is missing, Google service construction fails with
an error that states that the project-owned token is required and that there is
no global Hermes fallback.

The manual callback helper requires a Web application client. An installed or
desktop client is rejected for that helper with a clear error.

Google API/OAuth client libraries are imported lazily. If they are unavailable
in the runtime environment, construction fails closed rather than using global
credentials.

## Offline verification

`tests/test_google_workspace_credentials_offline.py` covers:

- `.env.example` placeholders and the absence of the credentials-file variable;
- project-relative token path resolution;
- missing required environment variables, invalid redirect URIs, and invalid
  client types;
- malformed, incomplete, mismatched, and service-account tokens;
- missing-token fail-closed behavior with no global fallback;
- service construction using the project token path, scopes, redirect URI, and
  client type with injected builders;
- expired-token refresh persistence with mode `0600` and no client secret in
  the stored token;
- manual authorization URL construction using the Web client block,
  `http://localhost:1`, offline access, consent, and granted scopes;
- manual code exchange using the configured redirect URI and private token
  persistence;
- rejection of installed clients for the manual callback workflow;
- `.gitignore` protection for `.env` and OAuth artifacts;
- the absence of a global path fallback.

These tests use injected flows/credentials and temporary token files. No OAuth
consent, token exchange, refresh, or live Google API call is made.

### What is and is not verified

Verified offline:

- the configured client type and redirect URI are carried into the OAuth client
  configuration;
- the authorization request requests offline access and consent;
- code exchange passes the configured redirect URI and persists a private token
  without the client secret;
- refresh persistence and token-file permissions with injected credentials.

Not verified live:

- that the Google Cloud OAuth client is actually a Web application client;
- that `http://localhost:1` is registered and accepted for that client;
- consent screen, test-user, scope-enablement, or API-enablement state;
- an actual browser redirect and authorization-code exchange;
- a real refresh token refresh;
- live Sheets reads/writes.

Do not treat the offline tests or this document as proof that the live manual
flow works. Those Google Cloud and browser-side items require separate live
verification.

## Google Cloud setup for Phase 4 (minimum)

1. Project: create or select a dedicated Google Cloud project for JobQuest.
2. Enable only the Sheets API: APIs & Services -> Library -> search `Google Sheets API` -> Enable. Do not enable the Gmail, Drive, or Docs APIs for Phase 4.
3. Configure the OAuth consent screen (in newer consoles, Google Auth Platform -> Branding/Audience/Data Access). Choose User type `External` for a personal Gmail account or `Internal` for a Workspace account. For External, set the app name, user support email, and developer contact; keep Publishing status `Testing`; add the Google account that will use JobQuest under Test users. For Internal, ensure the user is in the Workspace org. Do not request extra scopes.
4. Add only this scope under Data Access/Scopes: `https://www.googleapis.com/auth/spreadsheets`. If Google labels it sensitive/restricted, use the Testing/test-user path for Phase 4; production verification is only needed if non-test users must authorize. Do not add Gmail, Drive, or Docs scopes.
5. Create the OAuth client: APIs & Services -> Credentials -> Create Credentials -> OAuth client ID -> Application type `Web application`. Name it. Add Authorized redirect URI exactly `http://localhost:1` (http, localhost, port 1, no path or trailing slash). Create the client and copy the client ID and client secret into the project-local `.env` only. Do not download or commit a client-secret JSON.
6. Local credential setup: add `JOBQUEST_GOOGLE_CLIENT_ID`, `JOBQUEST_GOOGLE_CLIENT_SECRET`, `JOBQUEST_GOOGLE_REDIRECT_URI=http://localhost:1`, and `JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE=web` to the project-private `.env` (ignored by Git). Keep the default token path `config/local/google-token.json`; never commit it. Ensure the runtime environment has `google-auth`, `google-auth-oauthlib`, and `google-api-python-client`.
7. Manual authorization: generate the authorization URL with the project config, open it, complete consent, copy the `code` from the `http://localhost:1/?code=...` redirect, and exchange it with the project config. The helper writes `config/local/google-token.json` with mode `0600` and omits the client secret. Keep both client secret and token local; do not paste them into chat or a commit.
8. Read-only validation: load the project `.env` into the environment, run the structure verification below, then use a dry-run sync only with the required input files. No writes until a separate controlled authorization is given.

## Read-only validation commands (after credentials are available)

Use the runtime Python that has the Google OAuth/API dependencies installed. From the project root:

```bash
cd <jobquest-repo>
set -a
. ./.env
set +a
python scripts/jobquest_sheets.py verify
```

Expected output includes the spreadsheet ID/title, the two worksheet names, `Tracker schema: 22 columns (base)`, `Run History schema: 20 columns (base)`, and `verify: OK`. This is read-only; it does not write or append.

Do not add `--expect-empty` for the production workbook; that flag is only for an intentionally empty test workbook.

Optional dry-run sync, only if the required `opportunities` and `run_record` JSON files already exist:

```bash
python scripts/jobquest_sheets.py sync --dry-run <opportunities.json> <run_record.json>
```

A dry run prints the planned counts and Run History record without writing. It still requires valid input JSON; it is not a substitute for a controlled live sync. No spreadsheet write should occur at this stage.

## Remaining live-validation requirements

1. Create/configure the OAuth client in the intended Google Cloud project as a
   Web application client, or confirm the existing client type.
2. Register exactly `http://localhost:1` as an authorized redirect URI (or use
   another explicitly configured and registered URI).
3. Configure the OAuth consent screen, scopes, test users/Workspace restrictions,
   and required API enablement.
4. Run the manual authorization flow against Google and verify the redirect,
   code exchange, token storage, and refresh behavior.
5. Run a non-destructive Sheets read/verification with the resulting token.
6. Only then claim live Google authentication or Sheets integration.
