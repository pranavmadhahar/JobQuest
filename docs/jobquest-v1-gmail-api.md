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

## Dry run

`dry_run_gmail_report` and the pipeline/CLI dry-run path validate and build the
report without sending and without writing ledger entries or pilot-state counts.
They expose the recipient, content summary, run ID, pilot counts, and reasons for
review. A dry run must not create a send intent, increment an attempt/report, or
disable/enable the pilot.
