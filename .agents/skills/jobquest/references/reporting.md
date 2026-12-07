# JobQuest — Reporting

## 1. Reporting destinations

JobQuest reports curated job opportunities through:

- **Google Sheets:** Persistent job tracker.
- **Gmail:** Curated opportunity report.

Google Sheets is the persistent tracker for relevant opportunities that have passed initial discovery screening and been evaluated. It is not a dump of every raw listing encountered during discovery.

Retain opportunities with meaningful potential, including suitable and promising stretch opportunities. Do not add irrelevant or clearly unsuitable listings merely to increase the tracker count.

## 2. Google Sheets structure

### Core fields

These fields are maintained for every opportunity.

| Column | Description |
|---|---|
| Job Title | Advertised position title |
| Location | Job location |
| Job URL | Original job posting URL |
| Job URL Source | Original employer careers page, job board, secondary source or search result |
| Job URL Verification Status | Verified; available but not verified; unavailable; expired or inaccessible |

### Configurable fields

These fields are controlled by `reporting.google_sheets` in `preferences.yaml`.

| Configuration key | Sheet column | Description |
|---|---|---|
| `listing_src` | Listing Source | Job board, recruitment agency or other listing source |
| `company` | Company | Actual hiring company |
| `job_desc` | Job Description | Whether the job description was available: Yes / No / Partial |
| `jd_src` | JD Source | URL of the job description |
| `company_site` | Company Website | Company website URL |
| `company_reviewed` | Company Reviewed | Whether JobQuest visited and reviewed the company website: Yes / No |
| `info_src` | Info Source | URL of additional role-related information |
| `eval_src` | Evaluation Source | Sources used for the candidate assessment |
| `eval_status` | Evaluation Status | Complete / Partial / Limited |
| `posted_date` | Posted Date | Original job publication date |
| `discovered_date` | Discovered Date | Date JobQuest discovered the opportunity |
| `deadline` | Deadline | Application deadline, if available |
| `last_verified` | Last Verified | Date the listing was last checked |
| `suitability` | Suitability | Overall suitability classification |
| `listing_status` | Listing Status | Current status of the job listing |
| Suitability | Strong match, Good potential, Stretch opportunity, Low alignment, Not suitable, or Insufficient information |
| Listing Status | Open, Closed, Expired, Removed, or Unverified |

A value of `true` enables the corresponding column; `false` disables it.

JobQuest must respect the configured fields when creating or updating the tracker.

### Candidate-managed fields

These fields are maintained by the candidate and must never be overwritten by JobQuest.

- Application Status
- Application Date
- Candidate Notes
- Follow-up Date
- Interview Progress

## 3. Gmail reporting

Gmail is an optional reporting channel for curated opportunity reports. It is not a routine or automatic output of a JobQuest run, and it is not enabled by the absence of a setting.

Gmail is unconfigured until the required settings and authorisation are supplied. The current configuration contains no Gmail block, so no Gmail report is sent by default. To use it, the configuration must supply an enabled state, a recipient and an observation arrangement, and the candidate must authorise Gmail for the particular run.

A configured observation period governs how and when Gmail may be used once it is active. It is not permission to send a Gmail report on every routine run. After the observation period, Gmail remains off unless the candidate explicitly re-authorises it; the implementation and settings are retained for possible reactivation.

Gmail reporting must:

- Include only curated opportunity recommendations and relevant session findings.
- Avoid sending raw discovery dumps or unfiltered listings.
- Use the authorised reporting recipient once supplied.
- Include a clickable direct job posting URL for every recommended opportunity, with its URL verification status; if the URL is unavailable or expired, state that explicitly rather than linking to a search-results page.
- Be explicitly requested and authorised for the run in which it is sent.
- Respect any Gmail reporting enabled/disabled setting once supplied.
- Never send applications, recruiter messages, employer enquiries or unrelated emails.

Google Sheets remains the primary opportunity tracker regardless of whether Gmail reporting is enabled.

Gmail access is provided through the Google API integration configured for Hermes.
JobQuest must use that access only in accordance with its reporting configuration
and the email authorisation boundaries defined in this document.

## 4. Field population rules

### Company information

- Record the actual hiring company, distinguishing it from recruitment agencies.
- Populate `Company Website` with the relevant company website URL when available.
- Set `Company Reviewed` to `Yes` only after actually visiting and reviewing the website.
- Set it to `No` when the website was not reviewed.
- Do not treat general company information as a job description.

### Job description

Record:

- `Yes` — a job description was available and retrieved.
- `Partial` — only part of the description was available.
- `No` — no job description could be retrieved.

Whenever a job description is available, read and analyse it regardless of its source.

If it is unavailable and a company website link is provided, visit the linked website and gather relevant role information where possible.

### Information sources

- `JD Source`: URL of the actual job description.
- `Info Source`: URL of additional information used to understand the opportunity.
- `Evaluation Source`: Identify whether the assessment used the job description, company website, listing details or a combination of sources.

### Job URL

- Record the original employer careers-page URL when available; otherwise record the original job-board listing URL.
- Never invent, reconstruct or guess a URL.
- Record whether the URL is the original employer posting, a job-board listing, a secondary source or a search result.
- Verify that it opens the intended posting whenever technically possible. Record one of: Verified; Available but not verified; Unavailable; Expired or inaccessible.
- If only a secondary source or search-result URL is available, identify it as such and do not present it as the original posting.
- Do not discard an otherwise relevant opportunity merely because its URL cannot be verified. Preserve the opportunity and report the limitation.
- When updating or revisiting an opportunity, retain the original URL. If it has expired or become inaccessible, record that status and, only if a verified replacement is available, record the replacement while preserving the original reference where possible.
- Do not replace a verified original URL with a different source without documenting the change.

### Evaluation status

- `Complete` — sufficient information was available for a meaningful assessment.
- `Partial` — some important information was unavailable.
- `Limited` — assessment relied on sparse listing information.

## 5. Date handling

Use ISO date format: `YYYY-MM-DD`.

- **Posted Date:** Use the publication date supplied by a reliable source.
- **Discovered Date:** Record the date JobQuest first discovers the listing.
- **Deadline:** Record only when explicitly available.
- **Last Verified:** Update whenever JobQuest checks whether the listing remains active.

Never invent missing dates. Leave unknown dates blank.

Distinguish the original posting date from the date a listing was updated or re-posted.

Preserve the original discovery date when an opportunity is rediscovered or updated. Do not reset it to the latest verification date.

## 6. Listing validation and deduplication

Before adding an opportunity:

1. Verify that the listing is accessible and appears current.
2. Check that the original job posting URL is available, and record its source and verification status; distinguish a verified posting URL from an unverified or secondary link.
3. Identify the actual hiring company, distinguishing it from recruitment agencies.
4. Check for existing entries using the job URL, company and position.
5. Avoid duplicate entries for the same opportunity.
6. If the URL is unavailable, expired or only a search-result link, preserve the opportunity and report the limitation rather than discarding it.

If an existing opportunity is rediscovered:

- Update its verification information.
- Update genuinely changed job information.
- Preserve its original discovered date.
- Do not create another row unnecessarily.

## 7. Preserve candidate-managed fields

JobQuest must not overwrite manually maintained application-tracking information.

Examples include:

- Application status
- Application date
- Candidate notes
- Follow-up dates
- Interview progress

New opportunities should be appended rather than replacing existing records.

When updating an existing opportunity, modify only the fields JobQuest owns.

## 8. Reporting quality

Every opportunity must retain enough source information to understand how it was discovered and evaluated.

JobQuest must:

- Use source URLs wherever available.
- Retain the original job posting URL and its verification status in the record and in every report.
- Distinguish verified information from inference.
- Disclose unavailable information.
- Avoid fabricated company or job details.
- Preserve the distinction between advertised requirements and inferred requirements.
- Never recommend an opportunity solely because its title matches a candidate preference.

Only curated opportunities that meet the evaluation criteria should be included in the final recommendations.

Gmail authorisation is limited to the configured curated opportunity reporting workflow.

It does not authorise JobQuest to communicate with recruiters, employers or other third parties.

## 9. Session summary

Maintain session-level discovery accounting separately from individual opportunity records.

Where available, report:

- Total opportunities discovered.
- Duplicate listings consolidated.
- Closed, expired or outdated opportunities.
- Opportunities excluded, with reasons.
- Opportunities evaluated.
- Opportunities retained for recommendations.
- Strong matches, good potential opportunities and stretch opportunities.
- Important market observations and exploratory findings.

Do not confuse the number of discovered listings with the number of qualifying recommendations.

A session with zero recommendations is a valid outcome and must be reported honestly.

Present the session summary as part of the JobQuest session results.

When Gmail reporting is enabled, include the relevant summary in the curated email report.

When Gmail reporting is disabled, retain the summary in the session output. Do not make Gmail a prerequisite for session reporting.
