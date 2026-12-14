# JobQuest — Reporting

## 1. Reporting destinations

JobQuest reports curated job opportunities through:

- **Google Sheets:** Persistent job tracker with the `JobQuest Tracker` spreadsheet and its `Tracker` and `Run History` worksheets.
- **Gmail:** Optional curated opportunity report.

Google Sheets is the persistent tracker for relevant opportunities that have passed initial discovery screening and been evaluated. It is not a dump of every raw listing encountered during discovery.

For the current implementation, Gmail is implemented but disabled by default under the approved Approval 5 pilot. Repository default: Gmail is disabled and fail-closed, with no Gmail credentials, live connection, activation, approved recipient, or authorization bundled in the repository. Optional Gmail configuration and authorization are separate, operator-maintained settings; local runtime/pilot state is maintained independently and may differ from the repository default. A send is possible only under the applicable configuration, the single approved recipient, separate live-pilot authorization, and the hard caps of 3 live pilot attempts and 3 confirmed/reconciled reports. Sender identity must match the configured expected account, read-back must reconcile by send ID/run ID/report hash, a denied third attempt consumes the third attempt and exhausts the pilot, a fourth attempt is rejected without sending, and dry runs consume neither count.

## 2. Google Sheets structure

### 2.1 Spreadsheet identity and persistence

There is one persistent Google Spreadsheet titled **JobQuest Tracker**. It contains exactly two worksheets:

1. `Tracker`
2. `Run History`

The spreadsheet is created only once, during initial setup, by an explicitly approved initialization or test operation. Its spreadsheet ID and worksheet names are stored in ignored local configuration (`config/local/sheets.json` by default). Every subsequent normal discovery or synchronization run must use that existing spreadsheet ID and append to the existing worksheets. The lifecycle is enforced as follows:

- **One persistent production spreadsheet.** Do not create a new spreadsheet for each run or for each opportunity.
- **Normal runs use the existing ID.** `verify`, `upsert`, `run-history`, and `sync` use the spreadsheet ID and worksheet names in the local configuration; they never call the spreadsheet-create operation.
- **New opportunities append; existing opportunities update in place.** New opportunities are appended to the existing `Tracker` worksheet. Previously discovered opportunities are updated in place, with no duplicate rows.
- **Run History is append-only and uses the existing worksheet.** The complete `sync` workflow appends one Run History record to the existing `Run History` worksheet, including successful, partial, and failed records where the spreadsheet is reachable. Standalone `upsert` is a lower-level operation and does not append a Run History record; `run-history` explicitly appends a supplied record.
- **Missing, invalid, or inaccessible spreadsheet: stop and report.** If the ID is missing, is not a valid Google Sheets file ID, or the spreadsheet cannot be accessed, the run stops with a clear error. The implementation must not silently create a replacement.
- **Creation is reserved for approved initialization/test operations.** Only an explicitly approved initialization or test operation may create another spreadsheet. The `create` command is the only script creation path and requires `--confirm-create-new-spreadsheet`; `init` configures an existing spreadsheet and never creates one. Normal runs must never create a new spreadsheet.
- **Normal commands use the configured target.** Normal commands use the default `config/local/sheets.json`; `--spreadsheet-id`, `--tracker-sheet`, and `--run-history-sheet` overrides, and a non-default `--config`, require `--allow-spreadsheet-override` and are for an explicit test/initialization operation, not a normal run.

Do not commit the real spreadsheet ID to the repository or to the example template. The example template intentionally leaves `spreadsheet_id` empty; set it locally in the ignored `config/local/sheets.json` for the real production spreadsheet.

The three URL-related fields are core and always present:

- `Job Source(s)`
- `Job URL`
- `URL Verification Status`

They must not be disabled by configuration. `Job Source(s)` should preserve the original source and any additional sources where the same opportunity is discovered.

**Production schema.** The existing `JobQuest Tracker` workbook remains base 22/20 and must not be migrated to v2 without explicit approval. The 32/24 schemas below are the additive v2 schemas supported for new or explicitly approved workbooks; base `Tracker` rows are 22 columns and base `Run History` rows are 20 columns.

### 2.2 Tracker worksheet — v2 32 columns (base 22 + appended 10)

Use the original 22 columns verbatim in their existing positions, then append these 10 columns. Do not reorder, rewrite, or clear columns 1–22.

| # | Column | Purpose and rules |
|---|---|---|
| 1 | Job ID | Stable identifier for the opportunity. Generate deterministically where possible; never reuse an ID for a different opportunity. |
| 2 | Job Title | Advertised position title. |
| 3 | Company | Actual hiring company, distinguishing it from recruitment agencies. |
| 4 | Location | Job location. |
| 5 | Work Mode | Remote, hybrid, onsite, or another clearly stated arrangement. |
| 6 | Employment Type | Full-time, part-time, internship, graduate trainee, contract, or another stated type. |
| 7 | Experience Required | Advertised experience requirement as written, including mandatory/preferred context where available. |
| 8 | Key Skills | Key skills from the listing or assessment. |
| 9 | Salary | Stated salary or compensation, if available. |
| 10 | Job Source(s) | Original source plus additional sources for the same opportunity. Preserve the original source and append new sources without losing existing ones. |
| 11 | Job URL | Original employer careers-page URL when available; otherwise the original job-board listing URL. Never invent, reconstruct, or guess a URL. |
| 12 | URL Verification Status | One of: `Verified`, `Available but not verified`, `Unavailable`, `Expired or inaccessible`. A successfully opening URL is not confirmation that applications are still being accepted. |
| 13 | Date Discovered | ISO date (`YYYY-MM-DD`) when JobQuest first discovered the opportunity. Preserve this value on every update; never reset it to the latest verification date. |
| 14 | Suitability | One of: `Good potential`, `Not suitable`, `Insufficient information`, `Excluded by role profile`. |
| 15 | Confidence | One of: `High`, `Medium`, `Low`. Keep confidence separate from suitability. |
| 16 | Experience Assessment | Contextual assessment of advertised requirements, the candidate's documented professional experience, relevant projects and transferable experience, mandatory requirements, possible alternative-experience acceptance, uncertainties, and important gaps. Do not reduce this to a simple years-of-experience comparison. |
| 17 | Match Explanation | Explanation of alignment, gaps, transferable capabilities, and the basis for the suitability and confidence values. |
| 18 | Key Gaps | Important unmet requirements, missing evidence, uncertainties, and development needs. |
| 19 | Company Research | Detailed but readable structured summary covering what the company does, products/services, industry and business model, available culture evidence, relevant reputation/employee feedback, and useful opportunities, concerns, or job-related insights. Do not invent company information or present unverified opinions as facts. |
| 20 | Research Sources | Links supporting the company research and other claims. |
| 21 | Application Status | User-managed. One of: `Not Reviewed`, `Interested`, `To Apply`, `Applied`, `Interview`, `Rejected`, `Offer`, `Withdrawn`, `On Hold`. New rows default to `Not Reviewed`. JobQuest must never automatically change or overwrite this field. |
| 22 | Notes | User-managed. JobQuest must never automatically change or overwrite this field. New rows are blank. |
| 23 | Record Source | `JobQuest` for new/current records; `Legacy` for preserved historical rows. Identifies how the row was created/migrated. |
| 24 | Screening Outcome | Authoritative screening outcome: `Retain` (L1 PASSED plus L2 Pass), `Exclude` (L1 HARD_EXCLUDED or completed L2 Exclude), `Defer` (completed L2 Defer), or `Not Evaluated` (L1 NOT_EVALUATED or L2 pending/not started/failed/interrupted/invalid). A failed or incomplete L2 must never be written as completed `Defer` or `Retain`. |
| 25 | Screening Note | Human-readable reason, rule ID, or processing explanation. Historical sentinel: `Unknown`. |
| 26 | Technical Alignment | Display summary of the authoritative final technical-alignment dimension. Historical sentinel: `Not Evaluated`. |
| 27 | Experience Eligibility | Display summary of the authoritative final experience-eligibility dimension. Historical sentinel: `Not Evaluated`. |
| 28 | Overall Suitability | Authoritative assessment field. Use this for reports and filters; if column 14 differs, column 28 wins and the mismatch is logged. Historical sentinel: `Not Evaluated`. |
| 29 | Experience Flexibility | Display summary of authoritative employer-flexibility/equivalent-experience acceptance. Historical sentinel: `Not Established`. |
| 30 | Recommendation | Final-only recommendation: `Recommended`, `Further Review`, `Not Recommended`, or `Not Established` before a final recommendation. Historical sentinel: `Not Established`. |
| 31 | Employer Attribution | Display/structured summary of employer attribution. Historical sentinel: `Unknown`. |
| 32 | Evaluation Status | Governs preliminary versus final authority: `Preliminary`, `Final`, or `Not Evaluated`. A pending or blocked final does not become authoritative; the preliminary remains labeled `Preliminary`. Historical sentinel: `Not Evaluated`. |

The three URL fields must remain core fields. Do not make them optional configuration toggles.

### 2.3 Run History worksheet — v2 24 columns (base 20 + appended 4)

Use the original 20 columns verbatim in their existing positions, then append these four columns. Do not reorder, rewrite, or clear columns 1–20.

| # | Column | Purpose and rules |
|---|---|---|
| 1 | Run ID | Stable unique identifier for the execution. |
| 2 | Run Date | Run start date and time in `YYYY-MM-DD HH:MM:SS` (Asia/Kolkata), captured automatically. |
| 3 | Run Status | Actual execution status, such as completed, partial, or failed. |
| 4 | Candidate Profile Version | Version or identifier of the candidate configuration/profile used. |
| 5 | Sources Configured | Number or description of configured sources. |
| 6 | Sources Successfully Searched | Number successfully searched. |
| 7 | Sources With Errors | Number that returned errors or were inaccessible. |
| 8 | Jobs Discovered | Number of genuinely discovered opportunities, excluding duplicates consolidated during discovery. |
| 9 | Jobs Evaluated | Number that completed evaluation. |
| 10 | Good Potential | Count classified `Good potential`. |
| 11 | Not Suitable | Count classified `Not suitable`. |
| 12 | Insufficient Information | Count classified `Insufficient information`. |
| 13 | Excluded by Role Profile | Count classified `Excluded by role profile`. |
| 14 | Jobs Recommended | Number recommended for candidate review. |
| 15 | New Opportunities | Number appended as new Tracker rows. |
| 16 | Previously Known Opportunities | Number matched to existing Tracker rows and updated rather than appended. |
| 17 | Google Sheets Status | Result of the tracker write/reporting operation. |
| 18 | Gmail Status | Separate from Google Sheets status. Record `Disabled` when Gmail is unconfigured or disabled; reserve `Out of scope` only for functionality genuinely outside the approved product scope. When enabled and authorized, record the actual send state (`Sent`, `Uncertain`, `Denied`, or `Disabled after third report`). Never use Sheets sync success as Gmail status. |
| 19 | Errors and Limitations | Actual errors, partial failures, access limitations, and unresolved ambiguities. |
| 20 | Run Summary | Human-readable summary of the execution. |
| 21 | Record State | `Current v2` for new/current records; `Legacy v1` for preserved historical rows. Identifies how the row was created/migrated. |
| 22 | Coverage Summary | Authoritative coverage/reconciliation summary: raw listings, confirmed opportunities, missing L1/L2, missing decisions, material unresolved identity, and pending mandatory work. Historical sentinel: `Unknown`. |
| 23 | Screening Counts | Authoritative counts of `Retain`, `Exclude`, `Defer`, and `Not Evaluated` for the run/confirmed population. Historical sentinel: `Unknown`. |
| 24 | Recommendation Counts | Authoritative counts of `Recommended`, `Further Review`, `Not Recommended`, and `Not Established`. Historical sentinel: `Unknown`. |

Run History is append-only. The complete `sync` workflow must append one new Run History record to the existing `Run History` worksheet, including unsuccessful or partially completed runs where possible; standalone `upsert` is lower-level and does not append a Run History record, while `run-history` explicitly appends a supplied record. The `Run Date` column is populated automatically with the run start date and time in `YYYY-MM-DD HH:MM:SS` (Asia/Kolkata) for successful, partial, and failed records the script writes. If the spreadsheet is not reachable, the script cannot write a record and reports that failure; a normal run never creates a new spreadsheet or a replacement worksheet. Do not update or delete prior Run History records.

### 2.4 Synchronization behaviour

The same existing spreadsheet must be reused across all subsequent JobQuest executions. New opportunities are appended to the existing `Tracker` worksheet; previously discovered opportunities are updated in place. No normal run creates a new spreadsheet or replacement worksheet.

**New opportunities**

When JobQuest discovers a genuinely new opportunity:

- Generate or assign a stable Job ID.
- Append a new row to Tracker.
- Populate the available job information and evaluation.
- Set `Application Status` to `Not Reviewed`.
- Leave `Notes` blank.

**Previously discovered opportunities**

When JobQuest rediscovers an existing opportunity:

- Identify the existing record.
- Update relevant job details, URL verification information, company research, and the latest evaluation.
- Do not append another row for the same opportunity.
- Preserve the original `Date Discovered`.
- Update the latest relevant information without changing user-managed fields.

**Deduplication**

Use a reliable matching strategy:

1. Original source posting ID, where available. Because the base 22-column schema (including the appended v2 columns) has no separate posting-ID column, preserve any source posting ID within `Job Source(s)` and use it as a supporting match key.
2. Canonical original job posting URL.
3. Supporting comparison of company, job title, and location.

Do not merge two opportunities solely because their titles or company names look similar. If identity is ambiguous, flag it for review rather than merging automatically.

**Protection of user-managed information**

During every update, preserve:

- `Application Status`
- `Notes`
- `Date Discovered`

Never overwrite user-entered application information or notes as a side effect of updating job information.

**Re-evaluation**

Previously discovered opportunities may be evaluated again when:

- Job descriptions or requirements change.
- New candidate information becomes available.
- JobQuest discovers materially new company information.
- A subsequent run provides meaningful new evidence.

Update the latest evaluation without creating duplicate opportunity records.

### 2.5 Run History behaviour

At the end of every complete `sync` execution, append one new Run History record to the existing `Run History` worksheet. Record the actual execution results, including:

- Sources searched and access failures.
- Jobs discovered and evaluated.
- Suitability breakdown.
- Number of new and previously known opportunities.
- Run start date and time in `YYYY-MM-DD HH:MM:SS` (Asia/Kolkata), captured automatically.
- Reporting success or failure.
- Relevant limitations and errors.

Do not fabricate counts or mark incomplete operations as successful. If an unexpected failure occurs before the tracker summary is available, the script attempts to append a `Failed` Run History record with the start timestamp and the error. If tracker operations succeed but the Run History append fails, the script prints the successful tracker summary and attempts to append a `Partial` record guarded by the run ID so a failed append is not retried into duplicate tracker writes; if no record can be written, it reports that explicitly. Standalone `upsert` does not append a Run History record; `run-history` explicitly appends a supplied record.

### 2.6 Spreadsheet usability

Set up sensible spreadsheet usability features:

- Clearly formatted header rows.
- Freeze the header row.
- Enable filters.
- Use sensible column widths.
- Wrap longer text fields such as `Company Research`, `Match Explanation`, `Research Sources`, and `Run Summary`.
- Apply dropdown validation to `Suitability`, `Confidence`, `URL Verification Status`, and `Application Status` where practical.

Keep the design functional and readable. Avoid excessive formatting or unnecessary complexity.

### 2.7 Synchronization script

The repository includes `scripts/jobquest_sheets.py`. It uses JobQuest's own Google Workspace OAuth integration (`scripts/google_workspace.py`) and the Sheets API client. It does not read a downloaded client-secret JSON or a token/client secret from a globally modified Hermes Google Workspace setup and does not create a separate authentication module.

Run it with a Python environment that provides JobQuest and the Google auth/API client libraries:

```text
uv run python scripts/jobquest_sheets.py verify --expect-empty
uv run python scripts/jobquest_sheets.py sync opportunities.json run_record.json
```

Google authentication itself is not validated offline. If the project-owned credentials/token configuration is missing or invalid, the script fails closed instead of falling back to global credentials.

`init` writes the approved headers and applies usability settings to an existing spreadsheet; it never creates one. `verify` is read-only. `sync` is the complete workflow: it upserts opportunities and then appends one Run History record; `upsert` is a lower-level operation that does not append a Run History record, and `run-history` explicitly appends a supplied record. Both complete commands capture the run start time automatically in `Run Date` as `YYYY-MM-DD HH:MM:SS` in Asia/Kolkata, including for `Partial` and `Failed` records. `--dry-run` prints the planned Run History record, including that timestamp and accurate new/duplicate counts, without writing. Use `--dry-run` first when available. The lower-level `upsert` and explicit `run-history` commands remain available when the two operations need separate control.

The normal discovery/synchronization commands use the default `config/local/sheets.json` and never call the spreadsheet-create operation. If the configured spreadsheet ID is missing, invalid, or the spreadsheet is inaccessible, the command stops with a clear error and never creates a replacement. A non-default `--config` or any spreadsheet/worksheet override requires `--allow-spreadsheet-override`; use that only for an explicit approved test or initialization operation.

`create` is the only script creation path and is reserved for an explicitly approved initialization or test operation. It requires `--confirm-create-new-spreadsheet`, rejects empty or duplicate worksheet names before calling the service, creates a new spreadsheet with the `Tracker` and `Run History` worksheets, applies the fixed headers and usability settings, and prints the new spreadsheet ID and URL immediately after the creation response so the operator can recover a partially created spreadsheet if a later formatting step fails. It does not update `config/local/sheets.json`; the operator must deliberately point the approved configuration at the new ID. Normal discovery and synchronization runs never invoke `create`.

The script writes only JobQuest-owned ranges on updates. It leaves `Date Discovered`, `Application Status`, and `Notes` untouched, and it never silently replaces an existing non-empty Job URL or merges ambiguous matches. If a new opportunity has a different Job URL from an existing row, the original URL and its verification status are preserved and the discrepancy is reported for manual review; the new URL is not silently applied. `--dry-run` performs no Google Sheets writes, including no append or validation batch update. `--spreadsheet-override` and `--allow-spreadsheet-override` are the only paths that can target a different spreadsheet, and they remain explicit test/initialization operations.

`scripts/test_persistent_spreadsheet.py` contains regression tests for these rules: missing/invalid IDs are rejected, inaccessible spreadsheets are reported without creation, normal commands do not create a spreadsheet, and the create command requires confirmation. It now also exercises the real `upsert_opportunities()` and `cmd_sync()` logic against an in-memory fake Sheets service, covering append/update, same-run duplicates, URL and verification-status preservation, source unioning, ambiguous matches, dry-run planning, Run History derived fields, validation failures after append, and Run History append failures. The tests use fake services and temporary configurations; they do not create a spreadsheet or write to the real Tracker.

### 2.8 Sync input contract and derived Run History fields

The complete `sync` workflow takes two input files:

```text
python scripts/jobquest_sheets.py sync opportunities.json run_record.json
```

`opportunities.json` is an object or an array of opportunity objects. A minimal example is:

```json
[
  {
    "job_id": "JOB-1001",
    "job_title": "Senior Python Engineer",
    "company": "Example Corp",
    "location": "Remote",
    "work_mode": "Remote",
    "employment_type": "Full-time",
    "experience_required": "5+ years",
    "key_skills": "Python, AWS",
    "salary": "$150,000",
    "job_sources": "example.com",
    "source_posting_id": "111",
    "job_url": "https://example.com/jobs/1001",
    "url_verification_status": "Verified",
    "date_discovered": "2026-12-07",
    "suitability": "Good potential",
    "confidence": "High",
    "experience_assessment": "Strong match",
    "match_explanation": "Relevant experience and skills.",
    "key_gaps": "",
    "company_research": "Company profile.",
    "research_sources": "https://example.com"
  }
]
```

For an existing row, the script matches on `job_id` when present, and also accepts a posting-ID match in `job_sources` / `source_posting_id` or a normalized Job URL match; when `job_id` is absent, the posting ID or URL are the available exact keys. If no exact ID, posting-ID, or URL match is found, it falls back to fuzzy title/company/location matching; an ambiguous fuzzy match is skipped and reported rather than merged. `source_posting_id` is also used when unioning `Job Source(s)`; a bare ID and `postingId=111` refer to the same source. For an existing row, the script preserves `Date Discovered`, `Application Status`, and `Notes`; it updates the other managed fields. `job_url` is a special case: if the existing URL is non-empty and differs from the input URL, the original URL and its verification status are preserved and the discrepancy is reported for manual review. If the existing URL is empty, the new URL and a provided status are accepted. If the URL is unchanged, a provided new status is applied to that URL and an omitted status is preserved.

`run_record.json` supplies operator metadata for the Run History record. A minimal example is:

```json
{
  "candidate_profile_version": "candidate-2026.12",
  "sources_configured": 5,
  "sources_successfully_searched": 5,
  "sources_with_errors": 0,
  "jobs_discovered": 1,
  "jobs_evaluated": 1,
  "good_potential": 1,
  "not_suitable": 0,
  "insufficient_information": 0,
  "excluded_by_role_profile": 0,
  "jobs_recommended": 1,
  "gmail_status": "Disabled",
  "errors_and_limitations": "",
  "run_summary": "Discovery and evaluation completed; 1 job discovered."
}
```

Operator-supplied fields are normally preserved:

| Field | Role |
| --- | --- |
| `candidate_profile_version` | Operator metadata; retained. |
| `sources_configured` | Operator metadata; retained. |
| `sources_successfully_searched` | Operator metadata; retained. |
| `sources_with_errors` | Operator metadata; retained. |
| `jobs_discovered` | Operator metadata. If omitted, the script derives it from the input records minus same-run duplicates. If supplied, the supplied value is authoritative. |
| `jobs_evaluated` | Operator metadata; retained. |
| `good_potential` | Operator metadata; retained. |
| `not_suitable` | Operator metadata; retained. |
| `insufficient_information` | Operator metadata; retained. |
| `excluded_by_role_profile` | Operator metadata; retained. |
| `jobs_recommended` | Operator metadata; retained. |
| `gmail_status` | Operator metadata; defaults to `Disabled` when missing. |
| `errors_and_limitations` | Operator text; the script appends duplicate, ambiguous, error, validation, and URL-discrepancy notes. |
| `run_summary` | Operator text; if missing or empty, the script generates a tracker summary. A failed Run History append adds its failure note. |
| `run_id` | Optional; generated from the current UTC time if missing. It is used as the Run History run ID and, when an append fails, as the guard against writing a duplicate record. |

The script derives or overwrites these fields from the actual tracker summary:

| Field | Behaviour |
| --- | --- |
| `run_date` | Always replaced with the run start timestamp (`YYYY-MM-DD HH:MM:SS`, Asia/Kolkata). |
| `new_opportunities` | Always replaced with `summary["appended"]`, the number of rows actually appended. A row that is appended and then fails post-append validation still counts here. |
| `previously_known_opportunities` | Always replaced with `summary["updated"]`, the number of existing rows updated in place. |
| `run_status` | `Partial` if the summary has ambiguous matches, per-record errors, or post-append validation errors; otherwise `Completed`. A stale `run_status` in the input template is never trusted. |
| `google_sheets_status` | `PARTIAL` when the run is partial; otherwise `OK`. A stale value in the input template is never trusted. |
| `jobs_discovered` | Preserved when the operator supplies it. When omitted, it is `max(0, input record count - same-run duplicate count)`. This is a fallback for low-input/testing use, not a source-discovery count. |
| `errors_and_limitations` | Operator text is preserved and combined with generated notes and per-record details; it is not replaced wholesale. |
| `run_summary` | Operator text is preserved when non-empty; otherwise generated from the tracker summary. The Run History failure path appends the failure note. |

The Run History worksheet does not have a duplicate-count column. Same-run duplicates are counted in the operation summary (`duplicates_in_run`) and recorded as a note in `Errors and Limitations`; the row is skipped, so no duplicate Tracker row and no double count as a new or previously known opportunity. A duplicate is not counted in `jobs_discovered` when that field is derived, and it is not counted in `new_opportunities` or `previously_known_opportunities`.

A complete run that has URL discrepancies still has both new and previously known counts derived from the tracker summary; the URL changes are reported separately so they can be reviewed without altering the preserved URL. A post-append validation failure does not remove the row from the count of appended opportunities; it is reported as a validation error and makes the run `Partial` and Google Sheets status `PARTIAL`. A run that fails before a tracker summary is available uses the pre-summary `Failed`/`FAILED` fallback and leaves the tracker-count cells blank rather than carrying stale template values.

`upsert` is a lower-level operation and does not append a Run History record. `run-history` explicitly appends a supplied record after overwriting `run_date`; it does not upsert opportunities. Only the complete `sync` workflow performs both tracker upserts and the Run History append.

## 3. Gmail reporting

Gmail is an optional reporting channel for curated opportunity reports. It is not a routine or automatic output of a JobQuest run, and it is not enabled by the absence of a setting. The offline implementation in `scripts/gmail.py` exists; repository default is disabled and fail-closed, with no Gmail credentials, live connection, or sending bundled in the repository. Optional Gmail configuration and authorization are separate, operator-maintained settings; local runtime/pilot state is maintained independently and may differ from the repository default.

Approval 5 — Gmail Pilot policy:

1. Pilot period: the first 3 live JobQuest runs.
2. Recipient: the single approved recipient only, configured via `JOBQUEST_GMAIL_APPROVED_RECIPIENT` and validated when sending is enabled. No aliases, CC/BCC, or alternate recipients.
3. Authorization: one authorization covering a maximum of 3 reports and 3 live pilot attempts.
4. Frequency: maximum one report per live run. A live attempt consumes its attempt slot even when denied, rejected, or uncertain; a confirmed or reconciled report consumes the report slot.
5. Before each send, validate the pinned authenticated sender against the configured expected account, the recipient, run status, checklist/content policy, remaining authorization, and pilot-run position. Require read-back capability and reconcile by send ID/run ID/report hash; missing or mismatched correlation is uncertain, never confirmed.
6. Do not send reports for `Failed` runs or reports containing unexpected or sensitive information without review.
7. The third live attempt permanently exhausts the pilot and disables Gmail sending, including when that attempt is denied; a fourth attempt is rejected before sending and does not consume another attempt. After the third confirmed/reconciled report, Gmail sending is also disabled. Retain implementation and configuration for future reactivation.
8. Google Sheets remains the primary opportunity tracker.

If fewer than 3 reports and 3 live attempts are used within the pilot period, Gmail remains bounded by both caps and any further send requires explicit review; the pilot does not expand. Dry runs consume neither count. Reactivation requires explicit candidate authorization and a new bounded authorization.

- Include only curated opportunity recommendations and relevant session findings.
- Avoid raw discovery dumps or unfiltered listings.
- Include a clickable direct job posting URL for every recommended opportunity, with its URL verification status; if unavailable or expired, state that explicitly rather than linking to a search-results page.
- Never send applications, recruiter messages, employer enquiries, or unrelated emails.
- Record Gmail status in Run History separately from Google Sheets status; a successful Sheets sync is not Gmail success.

Google Sheets remains the primary opportunity tracker regardless of whether Gmail reporting is enabled.

## 4. Field population rules

### Company information

- Record the actual hiring company, distinguishing it from recruitment agencies.
- Populate `Company Research` with a structured summary supported by available evidence.
- Populate `Research Sources` with the supporting links.
- Do not treat general company information as a job description.
- Do not invent company information or present unverified opinions as facts.

### Job description

Record whether a job description was available and use it for evaluation. If it is unavailable and a company website link is provided, visit the linked website and gather relevant role information where possible.

### Information sources

- `Research Sources`: URLs supporting company research and other claims.
- `Job Source(s)`: original and additional listing sources.
- `Job URL`: the original posting URL, with its verification status.

### Job URL and verification

- Record the original employer careers-page URL when available; otherwise record the original job-board listing URL.
- Never invent, reconstruct, or guess a URL.
- Record whether the URL is the original employer posting, a job-board listing, a secondary source, or a search result.
- Verify that it opens the intended posting whenever technically possible. Record one of: `Verified`, `Available but not verified`, `Unavailable`, `Expired or inaccessible`.
- If only a secondary source or search-result URL is available, identify it as such and do not present it as the original posting.
- Do not discard an otherwise relevant opportunity merely because its URL cannot be verified. Preserve the opportunity and report the limitation.
- When updating or revisiting an opportunity, retain the original URL. If it has expired or become inaccessible, record that status and, only if a verified replacement is available, record the replacement while preserving the original reference where possible.
- Do not replace a verified original URL with a different source without documenting the change.
- A successfully opening URL is not confirmation that applications are still being accepted.

### Experience assessment and match explanation

- Record advertised experience requirements and the candidate's documented professional experience separately.
- Distinguish professional employment from projects, internships, open-source contributions, and other transferable experience.
- Assess mandatory requirements, preferred requirements, and unspecified requirements separately.
- Assess alternative-experience acceptance as flexible, equivalent accepted, context-dependent, or unclear, using evidence from the employer or listing.
- Never infer flexibility or inflexibility from silence.
- Do not reduce the assessment to a simple numerical years-of-experience comparison.
- Explain the basis for suitability and confidence, including important gaps and uncertainties.

## 5. Date handling

Use ISO date format: `YYYY-MM-DD`.

- **Date Discovered:** Record the date JobQuest first discovers the listing. Preserve this date when an opportunity is rediscovered or updated; do not reset it to the latest verification date.
- **Posted Date:** Use the publication date supplied by a reliable source, if the field is retained in a future schema.
- **Deadline:** Record only when explicitly available, if the field is retained in a future schema.
- **Last Verified:** Update whenever JobQuest checks whether the listing remains active, if the field is retained in a future schema.

Never invent missing dates. Leave unknown dates blank.

Distinguish the original posting date from the date a listing was updated or re-posted.

## 6. Listing validation and deduplication

Before adding an opportunity:

1. Verify that the listing is accessible and appears current.
2. Check that the original job posting URL is available, and record its source and verification status; distinguish a verified posting URL from an unverified or secondary link.
3. Identify the actual hiring company, distinguishing it from recruitment agencies.
4. Check for existing entries using the source posting ID where available, the canonical original job posting URL, and supporting company/title/location comparison.
5. Do not merge two opportunities solely because their titles or company names look similar. If identity is ambiguous, flag it for review rather than merging automatically.
6. Avoid duplicate entries for the same opportunity.
7. If the URL is unavailable, expired, or only a search-result link, preserve the opportunity and report the limitation rather than discarding it.

If an existing opportunity is rediscovered:

- Update its verification information.
- Update genuinely changed job information and the latest evaluation.
- Preserve its original discovered date.
- Do not create another row unnecessarily.

## 7. Preserve candidate-managed fields

JobQuest must not overwrite manually maintained application-tracking information.

The user-managed fields in the fixed Tracker schema are:

- `Application Status`
- `Notes`

JobQuest must never automatically change or overwrite these fields. New rows use `Application Status = Not Reviewed` and blank `Notes`.

Preserve the original `Date Discovered` as well. When updating an existing opportunity, modify only the fields JobQuest owns. Do not clear or overwrite user-entered values as a side effect of updating job information.

## 8. Reporting quality

Every opportunity must retain enough source information to understand how it was discovered and evaluated.

JobQuest must:

- Use source URLs wherever available.
- Retain the original job posting URL, its source, and its verification status in the record and in every report.
- Distinguish verified information from inference.
- Disclose unavailable information.
- Avoid fabricated company or job details.
- Preserve the distinction between advertised requirements and inferred requirements.
- Never recommend an opportunity solely because its title matches a candidate preference.

Only curated opportunities that meet the evaluation criteria should be included in the final recommendations.

Gmail authorisation is limited to the configured curated opportunity reporting workflow. It does not authorise JobQuest to communicate with recruiters, employers, or other third parties.

## 9. Session summary

Maintain session-level discovery accounting separately from individual opportunity records, and record it in Run History.

Where available, report:

- Total opportunities discovered.
- Duplicate listings consolidated.
- Closed, expired, or outdated opportunities.
- Opportunities excluded, with reasons.
- Opportunities evaluated.
- Opportunities retained for recommendations.
- Good potential, not suitable, insufficient information, and excluded-by-role-profile counts.
- Jobs recommended.
- New and previously known opportunities.
- Important market observations and exploratory findings.

Do not confuse the number of discovered listings with the number of qualifying recommendations. A session with zero recommendations is a valid outcome and must be reported honestly.

Present the session summary as part of the JobQuest session results. When Gmail reporting is disabled, unauthorized, or after the third pilot report, retain the summary in the session output; do not make Gmail a prerequisite for session reporting.
