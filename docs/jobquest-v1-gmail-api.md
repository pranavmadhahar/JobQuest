# Gmail API transport and pilot controls

This note records the offline Gmail transport design. It does not authorize OAuth,
refresh a token, send mail, or modify the Sheets token.

## Sending operation

Gmail sending uses:

```
POST /gmail/v1/users/{userId}/messages/send
```

implemented by `users.messages.send` in `scripts/gmail_api.py`. The request body
contains a base64url-encoded MIME message. The response is the created `Message`;
its `id` is used for read-back.

`users.messages.insert` only imports a message into a mailbox. It does not deliver
it and is not used by this adapter.

## Scopes and token separation

Required scopes for this pilot:

- `https://www.googleapis.com/auth/gmail.send`
- `https://www.googleapis.com/auth/gmail.readonly`

Both must be present in the project-owned Gmail token. A token missing either,
or missing recorded scopes, fails closed with `GmailScopeError`. The adapter also
validates the credentials object before any API call.

Gmail uses a separate project-owned token, default:

```
config/local/gmail-token.json
```

It is not the Sheets-only token (`config/local/google-token.json`) and never the
global Hermes token. There is no fallback to either. OAuth is not initiated by
import, tests, or this review. Manual authorization remains a separate,
explicitly authorized step.

## Activation, per-run authorization and dry-run behaviour

Gmail is inactive by default. `JOBQUEST_GMAIL_ENABLED` is the global kill
switch; it must remain false by default and is never implied by a saved state
file, a previous send, a ledger entry or a report. The value is read as an
explicit boolean: unset, empty, `0`, `false`, `no` or `off` disables Gmail;
`1`, `true`, `yes` or `on` enables it. A local installation may have an enabled
state file, but that state alone does not activate Gmail for a request.

A live send additionally requires explicit per-run authorization. In the runner
request this is `reporting.gmail_send_authorized` (library callers pass the
corresponding `send_authorized` flag). It must be supplied as an explicit
boolean `true`; omission and `false` are denials. The approved run prompt must
make that decision explicitly for the run; authorization is per run and is not
inferred from a prior send, a pilot state, a ledger entry or the report content.
A request that enables Gmail must also set `reporting.gmail_enabled` to `true`
with `reporting.gmail_state_path` and a positive `reporting.gmail_run_number`;
the state file itself must be enabled. Request-level enablement, the global
kill switch, the persisted pilot state and per-run authorization are four
separate gates.

The combined behaviour is:

| Global `JOBQUEST_GMAIL_ENABLED` | Request/state Gmail enabled | Per-run authorization | Live result |
|---|---|---|---|
| false (or unset) | any | any | Denied: Gmail not enabled; no ledger intent and no pilot attempt |
| true | false or state disabled | any | Denied: Gmail not enabled or state disabled; no ledger intent and no pilot attempt |
| true | true | false or omitted | Denied: per-run authorization required; no ledger intent and no pilot attempt |
| true | true | true | Live path allowed, subject to all other policies (recipient, sender, caps, duplicate, content, artifact, read-back) |

Unauthorized requests create no ledger intent and consume no pilot attempt.
Denials for caps, duplicates, invalid recipients, content or artifact validation
are governed by their own policies; a denied live attempt that reaches the
sender/consumption policy can still consume an attempt. A dry run is not a live
attempt.

Dry runs are non-mutating previews. They require the global kill switch to be
enabled, but do not require per-run authorization. They build and validate the
report (or validate an approved artifact) without sending, without creating a
ledger intent, without incrementing authorization or pilot counts, and without
changing state. They expose whether a send would be allowed and the reasons
for review. A dry run with no final recommendations returns `NotRequired`; a
blocked dry run returns `Denied`. A dry run must not create a send intent,
increment an attempt/report, disable or enable the pilot, or write the ledger.

## Standard reports versus approved exact-artifact delivery

A standard report is built by `build_gmail_report` from the pipeline result and
projected to the base 22-column Tracker schema. It is the default report path.
An approved artifact is an explicit prebuilt `.xlsx` supplied with exactly
`path`, `sha256` and `run_id`. The two alternatives are mutually exclusive:
passing both is denied before any intent.

An artifact is not a separate email schema and is not a substitute for URL
verification or recommendation eligibility. `scripts/gmail_artifact.py` resolves
the path against the trusted reports root (default `reports/`), rejects `..`,
absolute paths outside the root, symlinks or symlinked directory components,
non-regular files, invalid filenames, empty files and files over 25 MiB. It
hashes the exact bytes before opening the workbook and compares them with the
approved SHA256. It requires the `Tracker` and `Run Summary` sheets, the exact
32-column v2 Tracker header, a non-empty data set, a Run Summary whose
`Run ID` matches the approved run, and a generation timestamp. Every row must
have the full 32 columns; rows missing the 32-column v2 fields are rejected.
Final `Recommended` rows must have a final evaluation status and
`URL Verification Status == verified`; a non-final or non-URL-verified final
recommendation fails closed. The artifact is then passed through the standard
report builder, must contain at least one final `Recommended` opportunity, and
its exact bytes and metadata are attached unchanged.

The ledger records the artifact SHA256/size/run ID separately from the report
envelope hash. The report hash is the hash of the envelope built from the
artifact; it is not the artifact hash. Attachment metadata includes filename,
content type, SHA256 and byte length. Read-back must return the same send ID,
run ID, report hash, message ID and full attachment metadata before the run is
reported `Sent`. Missing or mismatched attachment metadata remains `Uncertain`,
never falsely `Sent`. A dry run with an artifact performs the same artifact
validation and reports whether a send would proceed, but writes nothing.

## Ledger, caps, and reconciliation

`scripts/gmail_ledger.py` is a local append-only, hash-chained JSONL ledger with a
sibling `fcntl.flock` lock. It is authoritative for:

- confirmed send count and live pilot-run count,
- duplicate run IDs, including retries with different report content,
- send IDs and message IDs,
- uncertain intents and read-back reconciliation.

`scripts/gmail.py` keeps the enabled/recipient/disabled metadata in the state
file, but caps are not trusted from editable state values. A temporary denial
does not disable Gmail; only the third confirmed report, the third live pilot run,
or explicit deactivation disables it.

The hard pilot policy is:

- At most **3 live pilot attempts** and **3 confirmed/reconciled reports**.
- A live attempt consumes an attempt even when the provider denies it, the
  request is rejected, or the outcome is uncertain.
- A confirmed or reconciled report consumes the report count. A `NotRequired`
  run consumes an attempt but no report.
- The third live attempt permanently exhausts this pilot and disables further
  sending, including when that attempt is denied.
- A fourth attempt is rejected before any send and does not consume another
  attempt. A ledger `blocked` event records the rejection but is not an attempt.
- Dry runs consume neither count.

Sender identity is pinned. `GmailApiSender` requires an explicit
`expected_account`; before any send it calls `users.getProfile` and rejects a
missing, unverified, or mismatched authenticated address. The message `From` is
set to the verified profile address. The recipient is the single approved
recipient, configured via `JOBQUEST_GMAIL_APPROVED_RECIPIENT`; it is required
and validated when Gmail sending is enabled, and the state recipient must equal
the configured value. Missing or invalid recipients fail closed before a send.
Cc/Bcc, aliases and additional recipients are rejected by the transport and
report validation.

Read-back is mandatory before any live send. Reconciliation must match send ID,
run ID and report hash (and the returned message ID when present). Missing or
mismatched correlation is never treated as confirmed delivery: the run remains
`Uncertain` and the pilot remains protected. The existing no-resend protection
for a run ID is preserved. A blocked fourth attempt is not an attempt and does
not bypass the third-attempt exhaustion.

For an uncertain send, the run stays `Uncertain` and the JobQuest run stays
`Partial`. Read-back must identify the same send ID/run ID/report hash and return
a message ID. On match, the ledger appends a reconciled event, increments the
confirmed count, and auto-disables when the third report is reconciled. Without
a matching read-back, the run remains uncertain and must not be retried as a new
send.

Crash-after-intent recovery: a prior `IntentPersisted` entry is not treated as a
successful send. With read-back that finds the message, it is reconciled; without
a matching read-back, it remains blocked/uncertain and requires manual
reconciliation. Never delete the ledger entry or resend the same run ID to force
completion.

## Production wiring and configuration

The project-owned Gmail configuration is built from the separate Gmail client and
token files, with no Sheets-token or global-Hermes fallback:

```text
JOBQUEST_GMAIL_CLIENT_SECRETS=config/local/gmail-client-secret.json
JOBQUEST_GMAIL_TOKEN_FILE=config/local/gmail-token.json
JOBQUEST_GMAIL_EXPECTED_ACCOUNT=sender@example.com
JOBQUEST_GMAIL_APPROVED_RECIPIENT=approved-recipient@example.com
```

`JOBQUEST_GMAIL_APPROVED_RECIPIENT` is the single approved recipient (shown
as a placeholder); it must be set and valid when Gmail sending is enabled.
Missing or invalid values fail closed before a send, and the state recipient
must match the configured value. Defaults are `config/local/gmail-client-secret.json` and
`config/local/gmail-token.json`; both are required and must be project-owned.
`load_gmail_config` validates the client block, redirect URI, token client binding,
and the exact `gmail.send` + `gmail.readonly` scope pair before a sender is built.
`build_gmail_sender` constructs the sender from that config. `scripts/jobquest_run.py`
builds the sender and its read-back adapter from this configuration when Gmail is
enabled and no authorized adapter was injected; missing or invalid configuration
fails closed with `CONFIGURATION_ERROR` before a pipeline send.

Dry runs do not require a sender or read-back adapter and do not write the ledger
or state. `scripts/pipeline.py` builds/validates the report and returns `DryRun`
without sending or changing pilot counts; the JSON CLI exposes the same path
through `reporting.gmail_dry_run` with `gmail_state_path` and a positive
`gmail_run_number`.

## Gmail-specific reauthorization and refresh

Gmail OAuth is independent of the Sheets token and of any global Hermes
credential.  The project-owned Gmail client and token are the only credential
sources.  Reauthorization is explicit and offline-testable:

```python
from scripts.gmail_reauth import (
    load_gmail_reauth_config,
    begin_gmail_reauthorization,
    complete_gmail_reauthorization,
)

config = load_gmail_reauth_config(
    client_secrets_path="config/local/gmail-client-secret.json",
    token_path="config/local/gmail-token.json",
)
request = begin_gmail_reauthorization(config)
# Print request.authorization_url.  The operator completes consent in a browser
# and returns the authorization code and state.
complete_gmail_reauthorization(
    config,
    request,
    authorization_code=<copied-code>,
    state=request.state,
    token_path="config/local/gmail-token.json",
)
```

`begin_gmail_reauthorization` never opens a browser or contacts Google.  It
builds a PKCE-protected authorization URL that requests exactly
`https://www.googleapis.com/auth/gmail.send` and
`https://www.googleapis.com/auth/gmail.readonly`, with `access_type=offline` and
`prompt=consent`.  `complete_gmail_reauthorization` exchanges the code with the
same client and redirect URI, validates the token response, and atomically
writes the token with mode 0600.  The response must include a refresh token and
must grant exactly the two required scopes; missing, extra, duplicate or
unexpected scopes, a non-Bearer token type, a client/redirect mismatch, an
invalid code, and expired token lifetimes fail closed.  Existing token bytes are
left unchanged unless every check passes and the new token has been written and
re-read.

A missing existing token is allowed for first-time authorization.  An existing
token must be an `authorized_user` token bound to the configured client with
exactly the two scopes and a refresh token; a mismatch is rejected rather than
overwritten or replaced by another credential source.

Expired access tokens with a valid refresh token can be renewed without a new
consent:

```python
from scripts.gmail_reauth import refresh_gmail_access_token

refresh_gmail_access_token(config, token_path="config/local/gmail-token.json")
```

The refresh path uses the same project-owned client/token, requires a refresh
token, validates the refreshed access/refresh tokens and exact scopes, and
writes mode 0600 only after validation.  An invalid, revoked, expired or
scope-changing refresh token leaves the old token intact.  The existing
`build_gmail_sender(config, refresh=True)` path remains supported and now also
validates refreshed scopes before saving; it does not fall back to Sheets,
global Hermes, or environment credentials.

## Operator procedure for Gmail reauthorization

This is an explicit, human-in-the-loop procedure. There is no automatic browser
flow and no helper that opens consent. Do not create a second OAuth
implementation; use the existing `begin_gmail_reauthorization` and
`complete_gmail_reauthorization` APIs.

1. Identify the project-owned Gmail client and token paths. The defaults are
   `config/local/gmail-client-secret.json` and
   `config/local/gmail-token.json`. Confirm both are the project's Gmail files,
   not the Sheets token or any global Hermes credential. Inspect the token mode
   and metadata before changing anything; do not print access tokens, refresh
   tokens or client secrets.

2. Load the reauthorization config with the same paths:

   ```python
   from scripts.gmail_reauth import load_gmail_reauth_config

   config = load_gmail_reauth_config(
       client_secrets_path="config/local/gmail-client-secret.json",
       token_path="config/local/gmail-token.json",
   )
   ```

   This validates the client block, redirect URI, token client binding and the
   exact scope pair before returning.

3. Begin reauthorization:

   ```python
   from scripts.gmail_reauth import begin_gmail_reauthorization

   request = begin_gmail_reauthorization(config)
   print(request.authorization_url)
   # Keep request.state and the in-memory request.code_verifier private.
   ```

   The call does not open a browser or contact Google. It returns an
   authorization URL bound to the project client/redirect and a PKCE-protected
   flow. `request.state` binds the completion and `request.code_verifier` is
   used by the completion call; do not log or copy either into chat, tickets,
   files or shell history beyond the immediate process. Open the printed URL in
   a browser, complete Google consent, and use the code returned at the redirect
   URI. Do not run a local server or automatic browser flow.

4. Complete with the operator-supplied code and the same state:

   ```python
   from scripts.gmail_reauth import complete_gmail_reauthorization

   result = complete_gmail_reauthorization(
       config,
       request,
       authorization_code=<copied-code>,
       state=request.state,
       token_path="config/local/gmail-token.json",
   )
   print(result)  # print non-secret status/metadata only
   ```

   The completion validates the request binding, state, client/redirect, exact
   scopes, token type, refresh token and expiry, then writes the token atomically
   with mode 0600 and re-reads it. `begin` may be used without completing; a
   pending request is not a token change. `complete` without a valid binding,
   code or state must fail before writing.

5. Expected failures and safe recovery. `GmailReauthValidationError` covers
   client/redirect mismatches, missing/extra/duplicate scopes, non-Bearer token
   type, missing refresh token, invalid/expired code responses, and an existing
   token that is not an `authorized_user` token bound to the configured client
   with exactly the two scopes. `GmailReauthError` covers refresh and
   credential failures such as a revoked/invalid refresh token or a
   scope-changing response. In every case the existing token bytes must remain
   unchanged unless every validation passes and the new token has been written
   and re-read. If a write fails, treat the operation as failed and retry from a
   fresh `begin` after correcting the cause; do not manually overwrite, reset or
   replace the token to bypass validation. If the existing token is missing,
   first-time authorization is allowed. If it is present but mismatched, do not
   silently replace it: resolve the project-owned client/token relationship
   through the operator's authorized process. A revoked refresh token requires
   fresh consent; a stale/expired access token can be renewed with
   `refresh_gmail_access_token` without new consent when a valid refresh token
   remains.

6. Verify token permissions and exact scopes without printing secrets. Check
   the mode and non-secret metadata:

   ```python
   import json
   import os
   import stat

   path = "config/local/gmail-token.json"
   with open(path, encoding="utf-8") as handle:
       token = json.load(handle)
   print("mode:", oct(stat.S_IMODE(os.stat(path).st_mode)))
   print("client_id:", token.get("client_id"))
   print("token_type:", token.get("token_type"))
   print("token_uri:", token.get("token_uri"))
   print("scopes:", token.get("scopes"))
   print("expiry:", token.get("expiry"))
   ```

   The expected mode is `0o600`; the expected scopes are exactly
   `https://www.googleapis.com/auth/gmail.send` and
   `https://www.googleapis.com/auth/gmail.readonly`; the token type is `Bearer`.
   Do not print or persist `access_token`, `refresh_token`, `client_secret` or
   any authorization code. After a refresh/reauthorization, re-run this check
   and confirm the token still carries a refresh token and the exact scopes;
   a token that loses either must be treated as unusable and reauthorized.

## Dry run

`dry_run_gmail_report` and the pipeline/CLI dry-run path validate and build the
report without sending and without writing ledger entries or pilot-state counts.
They expose the recipient, content summary, run ID, pilot counts, and reasons
for review. A dry run must not create a send intent, increment an attempt/report,
or disable/enable the pilot.

Dry runs require the global `JOBQUEST_GMAIL_ENABLED` kill switch to be enabled
but do not require per-run authorization. With the global switch disabled, a
dry run is denied and writes nothing. When enabled, a dry run builds/validates
the standard report or approved artifact, checks the same recipient/sender/state
and artifact eligibility policies used for a live path, and reports
`DryRun`/`would_send` when a send would proceed, `Denied` with reasons when it
would be blocked, or `NotRequired` when the report has no final recommendations.
It performs no ledger intent, no count increment and no state change. A dry run
with an artifact uses the same trusted-root, SHA256, 32-column, Run Summary,
final-recommendation and URL-verification checks, but does not attach, send, or
write the artifact into the ledger. A dry run with a missing/invalid artifact
is denied without sending.

## Offline acceptance suite and operational limitations

The offline acceptance suite exercises the integrated Phases 1-3 behaviour with
temporary state files, fake senders and fake OAuth responses. It covers the
global/state/per-run gates and their denial side effects, dry-run previews
without writes, standard report projection to 22 columns, valid and invalid
artifact identity/content/eligibility, exact-byte attachment and ledger
binding, read-back metadata mismatch remaining `Uncertain`, historical ledger
entries, OAuth refresh failure preservation, and reauthorization missing-scope
failure. No live Google, Gmail, Sheets, database or LLM calls are made.

Operational limitations that remain unverified:

- Real Google OAuth browser consent, the authorization-code exchange, and real
  refresh-token issuance have not been exercised; only fake responses are used.
- The production Gmail token has not been refreshed or modified, and no live
  Gmail send or read-back has been performed.
- Live 0600 enforcement on an existing production token has not been
  independently verified; token writes in this implementation use mode 0600,
  and tests verify new/updated token bytes and permissions offline.
- Live delivery, pilot caps, duplicate protection, ledger recovery and
  reconciliation against real Gmail messages remain operational checks, not
  offline proof.
- The implementation intentionally does not start a browser, open a local
  consent server, or automate consent; those remain explicit operator actions.
