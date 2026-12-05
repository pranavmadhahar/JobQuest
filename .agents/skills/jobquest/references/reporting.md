# JobQuest — Reporting

## 1. Reporting destinations

JobQuest reports curated job opportunities through:

- **Google Sheets:** Persistent job tracker.
- **Gmail:** Curated opportunity report.

Google Sheets is the ongoing record of discovered opportunities and their evaluations.

## 2. Google Sheets structure

### Core fields

These fields are maintained for every opportunity.

| Column | Description |
|---|---|
| Job Title | Advertised position title |
| Location | Job location |
| Job URL | Original job listing URL |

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

A value of `true` enables the corresponding column; `false` disables it.

JobQuest must respect the configured fields when creating or updating the tracker.

### Candidate-managed fields

These fields are maintained by the candidate and must never be overwritten by JobQuest.

- Application Status
- Application Date
- Candidate Notes
- Follow-up Date
- Interview Progress

## 3. Field population rules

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

### Evaluation status

- `Complete` — sufficient information was available for a meaningful assessment.
- `Partial` — some important information was unavailable.
- `Limited` — assessment relied on sparse listing information.

## 4. Date handling

Use ISO date format: `YYYY-MM-DD`.

- **Posted Date:** Use the publication date supplied by a reliable source.
- **Discovered Date:** Record the date JobQuest first discovers the listing.
- **Deadline:** Record only when explicitly available.
- **Last Verified:** Update whenever JobQuest checks whether the listing remains active.

Never invent missing dates. Leave unknown dates blank.

Distinguish the original posting date from the date a listing was updated or reposted.

## 5. Listing validation and deduplication

Before adding an opportunity:

1. Verify that the listing is accessible and appears current.
2. Check that the application URL is available.
3. Identify the actual hiring company, distinguishing it from recruitment agencies.
4. Check for existing entries using the job URL, company and position.
5. Avoid duplicate entries for the same opportunity.

If an existing opportunity is rediscovered:

- Update its verification information.
- Update genuinely changed job information.
- Preserve its original discovered date.
- Do not create another row unnecessarily.

## 6. Preserve candidate-managed fields

JobQuest must not overwrite manually maintained application-tracking information.

Examples include:

- Application status
- Application date
- Candidate notes
- Follow-up dates
- Interview progress

New opportunities should be appended rather than replacing existing records.

When updating an existing opportunity, modify only the fields JobQuest owns.

## 7. Reporting quality

Every opportunity must retain enough source information to understand how it was discovered and evaluated.

JobQuest must:

- Use source URLs wherever available.
- Distinguish verified information from inference.
- Disclose unavailable information.
- Avoid fabricated company or job details.
- Preserve the distinction between advertised requirements and inferred requirements.
- Never recommend an opportunity solely because its title matches a candidate preference.

Only curated opportunities that meet the evaluation criteria should be included in the final recommendations.
