# JobQuest — Configuration

## 1. Configuration files

JobQuest uses candidate and preferences configuration, plus a local Google Sheets configuration file.

| File | Purpose |
|---|---|
| `candidate.yaml` | Candidate background, education, professional history, technical capabilities, projects and career interests |
| `preferences.yaml` | Job-search preferences, discovery settings, evaluation criteria and reporting options |
| `sheets.json` (local) | Google Sheets spreadsheet ID and worksheet names; local-only and ignored |

Example templates are maintained in:

```text
config/
├── examples/
│   ├── candidate.example.yaml
│   ├── preferences.example.yaml
│   └── sheets.example.json
└── local/
    ├── candidate.yaml
    ├── preferences.yaml
    └── sheets.json
```

The example files provide the initial configuration structure. The local files contain the candidate's actual information and preferences.

The `config/local/` directory is private and must remain excluded from version control.

JobQuest must use the local configuration files for normal operation. Example files must never be treated as the candidate's actual profile.

## 1a. Google Workspace OAuth credentials

JobQuest owns its Google OAuth configuration in the project `.env` file and
project-local token file. It must not depend on a downloaded client-secret JSON
or a manually modified global Hermes Google Workspace token/client secret.

```dotenv
JOBQUEST_GOOGLE_CLIENT_ID=your-google-oauth-client-id
JOBQUEST_GOOGLE_CLIENT_SECRET=your-google-oauth-client-secret
JOBQUEST_GOOGLE_REDIRECT_URI=http://localhost:1
JOBQUEST_GOOGLE_OAUTH_CLIENT_TYPE=web
```

There is no `JOBQUEST_GOOGLE_CREDENTIALS_FILE`. The OAuth client is constructed
from the client ID, client secret, redirect URI, client type, and the approved
scopes. The token is a separate project-local file, by default
`config/local/google-token.json`, written mode `0600` without the client secret;
`JOBQUEST_GOOGLE_TOKEN_FILE` can override its location. Relative paths resolve
from the JobQuest project root.

For the manual callback-code workflow, the client must be a Web application
client and `http://localhost:1` must be registered as its redirect URI. The
manual helper rejects installed/desktop clients. Token refresh uses the Google
client libraries where supported; refreshed tokens are written back privately.

Missing, malformed, incomplete, or mismatched configuration must fail closed
with a clear error. There must be no fallback to global Hermes credentials.
OAuth consent, token generation, refresh, and live Google API calls remain out
of scope for offline work; the offline tests verify flow construction and token
handling with injected flows, not live Google behavior.

## 1b. LLM access via the existing Hermes Nous proxy

JobQuest does not own an LLM provider configuration, model selection, or API
credential. The operational runner uses the built-in
`handlers.l2="hermes_proxy"` and `handlers.evaluation="hermes_proxy"` handlers.
For each run it starts the existing local Hermes Nous proxy with
`hermes proxy start --provider nous` on `127.0.0.1:8645`, waits for its health
endpoint, sends the existing L2/evaluation prompts through that
OpenAI-compatible endpoint, and stops the proxy in a `finally` block. The
runner refuses to bind a port that is already occupied and never adopts an
unmanaged proxy.

The proxy carries the existing Hermes Nous OAuth credential. JobQuest sends no
API key, receives no credential, and stores none. The model name is read from
the existing Hermes TUI/configuration (`hermes config get model.default`); the
current fixed selection is `upstage/solar-mini-4-5:free`. JobQuest does not
select a provider, model, endpoint credential, or fallback model.

```text
handlers:
  l2: hermes_proxy
  evaluation: hermes_proxy
```

The direct `"nous"` handler spec is removed. A mixed built-in/module handler selection is rejected. Explicit `module:attribute` handlers remain available for callers that supply their own approved completion source; the runner does not add a provider abstraction or model selector.

This proxy is the interim bridge for the direct runner. JobQuest is a separate process, and host-owned `ctx.llm` is used through a registered Hermes plugin/tool. The Stage 1 native plugin is implemented and isolated-tested with a fake `ctx.llm` and disposable PostgreSQL; it is not installed, enabled or trusted in the active Hermes environment and has no live model/fallback verification. Keep the proxy for the direct runner until the native path and fallback are separately verified, and do not change model/provider/fallback settings.

The client sends `temperature: 0`, an optional `max_tokens`, and no
authorization header. It maps HTTP 4xx/known rejections to provider errors and
HTTP 5xx/timeouts to uncertain outcomes; the pipeline ledger records unknown
cost as unknown rather than estimating it. Structured L2/evaluation JSON is
parsed and schema-validated against the existing contracts before use.

The proxy lifecycle and client are offline-tested with injected transports and
a fake occupied-port check. A live invocation through the managed proxy uses
the real Hermes OAuth and `upstage/solar-mini-4-5:free`; the normal pytest
suite remains hermetic because the Hermes CLI refuses to touch the real auth
store under `pytest`. Run the explicit live check outside pytest with:

```bash
python scripts/check_hermes_proxy_live.py
```

It starts and stops the managed proxy, prints the model/content/usage/cost of
one request, runs the real L2/final evaluation handlers against a minimal
fixture, and exits nonzero on any failure. It does not run the full production
pipeline.

## 1c. Native Hermes plugin (Stage 1)

The thin integration plugin is at `plugins/hermes_broker` (manifest name `jobquest-broker`). It registers one strictly validated tool, `jobquest_run`, and auxiliary tasks `jobquest_l2`/`jobquest_evaluation`. The handler calls the host-owned `ctx.llm.complete_structured(...)` for L2/evaluation/correction and delegates orchestration, validation, persistence and recovery to the existing `scripts.jobquest_run` builder and `scripts.pipeline.run_pipeline`. It does not select providers/models/fallbacks, retry, manage the proxy, or expose database/Sheets/Gmail operations. JobQuest retains business prompts, schemas, validation, correction and persistence logic.

Operator configuration:

- Database: `JOBQUEST_DATABASE_URL` or discrete `JOBQUEST_DB_*` settings; the plugin does not create or drop the database.
- Configs: defaults to `config/local/candidate.yaml`, `config/local/preferences.yaml`, `references/manifest.yaml`; override only through the documented operator environment/copy if needed.
- Installed copies outside the repository checkout: set `JOBQUEST_PLUGIN_ROOT` to the JobQuest repository root. Without it, import/registration fails closed with a root-resolution error. This is required repository-root configuration for installed-copy operation.
- Do not request provider/model/task overrides from the plugin. The host/Hermes owns routing, credentials and model lifecycle.

Use an isolated `HERMES_HOME` and a fake `ctx.llm` for tests. Do not install, enable, trust or activate the plugin in the active Hermes environment under this authorization. Verify with `hermes plugins validate --install-deps` and `hermes plugins doctor`; the plugin has five declared Python dependencies. No live model, provider/fallback, operational discovery, Sheets write or Gmail send has been verified. The direct runner's proxy remains the interim bridge until the native path and fallback are separately verified.

The no-URL identity fix is in `scripts/opportunity_repository.py::resolve_raw_listing`: the identity-review INSERT has five parameters for five placeholders. URL-present linking/source behavior is unchanged. Ambiguous no-URL listings get an open review; repeats reuse the raw/review; a new same-content ingest gets its own review rather than a speculative merge. See `tests/test_postgres_identity_no_url.py`.

## 1d. PostgreSQL 0004, recovery states and run lock

Operational persistence uses PostgreSQL migrations `0001`–`0004` (`schema_version: "0004"`). Migration `0004` preserves provider attempts and confirmed rate-limit deferrals on `llm_calls` with `provider`, `logical_call_id`, `attempt`, `error_details`, `retry_after_seconds`, and `next_eligible_at`, and enforces a unique `(scope, logical_call_id, attempt)`.

- A 429 with a declared reset is recorded as `DEFERRED`; the run returns `Partial` and does not retry early or sleep through the reset. Re-running the same run ID after eligibility records a new attempt and resumes, reusing successful snapshots/checkpoints. Logical call IDs stay stable; attempt 1 may be the logical ID when new, and later attempts are run-scoped so runs cannot collide.
- Invalid structured L2 output gets one focused correction. The original attempt is `INVALID_OUTPUT`; a successful correction is `SUCCEEDED`. Transport failures, timeouts and 429s are never corrected. Without a correction the opportunity is `Not Evaluated`/`Partial`.
- `run_request` acquires a PostgreSQL session advisory lock when it owns the connection and uses `PostgresOpportunityRepository`. A contended run exits `5` with `another run is active for run_id ...` and does not invoke the pipeline. The lock is released in `finally`; caller-provided connections and offline paths skip it. Migration processes do not take the lock.

Full offline suite: `864 passed, 12 skipped` with IT DSNs unset. Native plugin unit: `8 passed`; native plugin PostgreSQL integration: `4 passed`; direct PostgreSQL integration: `6 passed` with `0004` applied; no-URL identity regression: `2 passed`. No operational run, live model call, production migration, Sheets write or Gmail send was performed. Production `jobquest` remains at its separately approved version unless `0004` is migrated under separate authorization.

## 2. Configuration loading

Before beginning a discovery or evaluation workflow:

1. Locate both local configuration files.
2. Read and parse their YAML content.
3. Validate their structure and `schema_version`.
4. Check that required sections are available.
5. Interpret the configured preferences and discovery settings.
6. Load actual resume content through `scripts.resume_access` from embedded `candidate.resume.text`, a local source (`candidate.resume.path`, legacy `candidate.resume.file_path`, `--resume-path`, or a local `file_id` path fallback when neither path is supplied), or a configured Google Drive/Docs source through the existing Hermes Google Workspace interface. If access fails or is unavailable, do not substitute profile evidence: report the resume as unavailable/not reviewed and fail closed in Resume Intelligence. Normal discovery/evaluation records an explicit `UNAVAILABLE` status and never treats profile fields as resume evidence. Do not use the Gmail token for Drive.

Do not silently substitute example configurations when local files are missing.

If a configuration file is missing, unreadable or invalid, explain the problem and request the necessary correction before proceeding with workflows that depend on it.

Do not invent missing candidate information or silently assign default preferences.

## 3. Candidate profile

`candidate.yaml` provides structured information about the candidate.

Its purpose is to supplement the resume rather than duplicate the entire document.

### 3.1 Resume reference

The resume section identifies the candidate's primary career document. Google Drive/Docs and local files are supported; local sources can use `path`, the legacy `file_path`, or `file_id` as a local path fallback when neither path is supplied.

```yaml
# Google Drive/Docs example (default):
resume:
  provider: google_drive
  file_id: ""
  format: ""

# Local alternative:
# resume:
#   provider: local
#   path: "resumes/candidate.txt"
#   # Legacy compatibility: file_path is accepted, but path takes precedence
#   # when it is non-empty. file_path is used only when path is absent/empty.
#   # file_path: "resumes/candidate.txt"
#   # file_id: "resumes/candidate.txt"  # local path fallback
```

Use these fields to locate and retrieve the resume.

- `provider`: Identifies where the resume is stored. Supported values include Google Drive/Docs providers and local providers (`local`, `file`, `filesystem`, or empty).
- `file_id`: For Google Drive/Docs, identifies the specific Drive/Docs document (required). For a local provider, it is treated as a local path only when neither `path` nor `file_path` is supplied; relative paths resolve against the JobQuest project root and absolute paths are used as-is.
- `format`: Identifies the Drive/Docs file format when known; local format is inferred from the file extension.

Local resume notes:

- `path` is the primary local path. Legacy `file_path` is accepted and is used only when `path` is absent or empty. If both are set and non-empty, `path` takes precedence.
- For a local provider, `file_id` is a path fallback when neither `path` nor `file_path` is supplied; it is not ignored in that case. For Google Drive/Docs, `file_id` is the Drive/Docs ID and `path`/`file_path` are not used.
- Supported local formats are `.txt`, `.text`, `.md`, `.docx` and text-based `.pdf`. Scanned/image-only PDFs require OCR and fail closed.
- Absolute paths are recommended. `path`/`file_path` resolve against the process working directory, not necessarily the project root; a relative local `file_id` resolves against the JobQuest project root. If a local `file_id` does not exist, it is not a usable fallback and the load fails closed.

Retrieve the document through the shared `resume_access` capability using the configured provider and available integration. If Google Drive/Docs is configured, use the existing Hermes Google Workspace interface; local files use the shared DOCX/PDF/plain-text extractors. If access fails or is unavailable, do not fall back to the structured profile as if it were a resume: report the resume as unavailable/not reviewed, record the failure status, and fail closed in Resume Intelligence. Normal discovery/evaluation continues only with an explicit `UNAVAILABLE` context and must not present profile fields as resume evidence. Do not pretend that the resume has been reviewed.

### 3.2 Background

The background section contains:

- Education and qualifications.
- Professional history.
- Career gaps and relevant activities.

Use this information to understand the candidate's overall career progression, responsibilities, achievements and professional experience.

Do not classify the candidate exclusively by their most recent role or highest qualification.

Consider earlier professional experience when evaluating transferable capabilities, management responsibilities, industry knowledge and business experience.

### 3.3 Technical capabilities

This section contains:

- Technical skills.
- Projects and practical contributions.
- Certifications and training.

Distinguish between professional employment, independent projects, academic work and training.

A technology demonstrated through a project is evidence of practical exposure, but it must not automatically be represented as professional employment experience.

Use project descriptions and contributions to understand what the candidate has actually implemented.

### 3.4 Supplementary information

Consider internships, achievements, transferable skills and additional experience when relevant to an opportunity.

Do not overlook relevant capabilities simply because they are not included in the candidate's most recent employment history.

### 3.5 Career interests

Use the candidate's stated industries, domains and roles as broad career context.

These interests provide direction for discovery but are not restrictive boundaries or substitutes for the active job-search preferences in `preferences.yaml`.

JobQuest may discover adjacent roles, alternative job titles, unfamiliar technical profiles and unconventional opportunities when supported by the candidate's background and capabilities.

Do not assume that every stated career interest represents an active job-search priority.

Additional context should be considered when interpreting the candidate's broader career aspirations, without making career-direction decisions on the candidate's behalf.

## 4. Resume as the primary career evidence

The resume and candidate configuration must be considered together.

The resume is the primary source for the candidate's documented career history, qualifications, achievements and experience.

The candidate configuration provides structured context, supplementary information and details that may not be fully represented in the resume.

When analysing the candidate:

1. Review the complete accessible resume.
2. Read the structured candidate profile.
3. Combine relevant information from both sources.
4. Identify complementary information and potential inconsistencies.
5. Distinguish documented facts from assumptions or interpretations.

If the resume and candidate configuration contain conflicting information:

- Do not silently choose one version.
- Identify the conflicting information.
- Prefer neither source automatically when the discrepancy materially affects an assessment.
- Ask the candidate for clarification when necessary.

Do not treat missing information as proof that the candidate lacks a particular skill or experience.

## 5. Preferences configuration

`preferences.yaml` controls how JobQuest discovers, evaluates and reports opportunities.

It contains the following major sections:

| Section | Purpose |
|---|---|
| `job_search` | Explicit job-search requirements and preferences |
| `discovery` | Discovery methods and career exploration settings |
| `evaluation` | Opportunity evaluation principles and criteria |
| `reporting` | Reporting destinations, fields and explanation requirements |

### 5.1 Job search preferences

Use `job_search` to interpret the candidate's active job-search preferences, including:

- Preferred target roles.
- Explicitly excluded role profiles.
- Required, preferred and excluded skills.
- Preferred and excluded locations.
- Work arrangements.
- Employment types.
- Experience preferences.
- Preferred and excluded industries.
- Compensation expectations.
- Additional requirements.

#### Preferred roles

Treat `target_roles` as positive discovery guidance, not an exhaustive whitelist.

Use these roles to guide configured searches and ranking, while continuing to discover relevant adjacent, unfamiliar and alternative technical opportunities.

Do not reject an otherwise relevant opportunity simply because its title is absent from `target_roles`.

#### Excluded roles

Treat `excluded_roles` as explicit exclusions, but evaluate the actual responsibilities and nature of the opportunity rather than relying exclusively on its job title or isolated keywords.

A role should not be excluded merely because its title contains a particular term when its actual responsibilities fall outside the excluded profile.

Likewise, a different title must not make an opportunity acceptable when its actual responsibilities substantially match an excluded role profile.

#### Employment types

Respect the configured employment types when determining which opportunities to discover.

Relevant internships and graduate trainee opportunities should be evaluated on their actual responsibilities and learning or technical contribution, rather than their titles alone.

#### Experience preferences

The configured minimum and maximum experience values, where supplied, guide discovery and evaluation. They must not automatically determine suitability or cause rejection.

Do not automatically reject opportunities because their advertised experience range exceeds the candidate's professional technical experience.

These rules do not make an explicit requirement optional. A mandatory eligibility condition that is demonstrably unmet, after its purpose and the role's actual requirements have been assessed, can support a Not suitable determination. The distinction is between a numerical mismatch, which is not sufficient, and a condition shown to be mandatory and unmet, which can be. Where the listing does not establish that a requirement is mandatory, or does not establish whether the candidate's evidence could satisfy it through an alternative, the uncertainty must be preserved rather than resolved by rejection or by assuming flexibility.

Assess experience requirements using three separate dimensions.

**A. Requirement priority:**

- **Mandatory:** The employer explicitly requires the experience as a condition.
- **Preferred:** The employer expresses a preference rather than a strict condition.
- **Unspecified:** Its importance cannot be established from available information.

Do not turn a preferred, indicative or ambiguous experience range into a mandatory eligibility condition.

**B. Candidate evidence:**

Assess whether the candidate's documented experience satisfies the requirement as written. Distinguish professional employment from personal projects, internships, open-source contributions, other equivalent experience and transferable experience from another domain. Do not confuse a lack of professional software-development experience with a lack of professional experience in other domains. Projects, internships, certifications and transferable experience may strengthen an assessment, but they do not automatically replace a mandatory professional-employment requirement; whether they can substitute depends on the requirement, the evidence and the employer's stated acceptance.

**C. Alternative experience acceptance:**

- **Flexible:** The employer explicitly indicates flexibility regarding the experience requirement.
- **Equivalent accepted:** The employer explicitly accepts alternative evidence, such as projects, internships, open-source contributions or equivalent experience.
- **Context-dependent:** The requirement is stated, but its practical significance may depend on responsibilities or demonstrated competence. This does not establish employer flexibility.
- **Unclear:** Available information is insufficient to determine whether alternatives are accepted.

Never infer flexibility or inflexibility from silence. These are separate dimensions. A mandatory experience requirement may also explicitly accept equivalent experience.

A demonstrable failure to meet an explicit mandatory minimum may support a Not suitable classification without establishing that the employer rejects alternative evidence. Uncertainty about alternative acceptance is outcome-determinative when the candidate's documented evidence could plausibly satisfy the requirement through an alternative form of experience. Where the record categorically fails an explicit mandatory minimum, uncertainty about alternative acceptance does not, by itself, require an Insufficient information classification. Uncertainty about whether the requirement is genuinely mandatory must always be preserved; do not reject an opportunity based on an assumed mandatory threshold.

Do not assume that projects, internships, certifications or transferable experience satisfy mandatory professional experience requirements without supporting evidence. Distinguish professional employment experience from project-based, academic, internship and other relevant experience.

#### General interpretation

Distinguish hard constraints from preferences.

Do not treat a preferred condition as mandatory or an explicit exclusion as optional without the candidate's direction.

Null or empty values indicate that the corresponding preference has not been specified. Do not invent a value or interpret missing preferences as negative evidence.

### 5.2 Discovery settings

Use `discovery` to determine which discovery approaches are enabled.

The configured discovery dimensions are:

- Configured job discovery.
- Resume-driven discovery.
- Market and recruiter-demand research.
- Open-ended career exploration.

Respect each dimension's enabled settings.

The active planner input is `config/local/preferences.yaml`; `scripts/planner_config_adapter.py` translates target roles, preferred locations and `configured_search.enabled` into planner role families, terms and locations, and builds wired source capabilities/limits. `config/examples/search-planner.json` is reference/schema material only and is not an active source of settings or limits.

The candidate's explicitly configured target roles must not prevent JobQuest from discovering relevant adjacent roles or alternative career directions when those discovery options are enabled.

### 5.3 Evaluation settings

Use `evaluation` to guide the assessment of discovered opportunities.

Apply the configured principles consistently across all discovery dimensions.

In particular:

- Prioritize relevance over quantity.
- Require supporting evidence for assessment conclusions.
- Assess experience requirement priority, candidate evidence and alternative experience acceptance separately.
- Assess equivalent and transferable experience without assuming that it satisfies mandatory professional requirements.
- Evaluate project-based technical experience separately from professional employment.
- Consider career gaps in context.
- Explain matching evidence, unmet requirements, transferable capabilities and missing evidence.
- Disclose uncertainty and assessment limitations.
- Never assume an employer is flexible without supporting evidence.

Keep the following assessment dimensions separate:

**Suitability:** How well the opportunity aligns with the candidate's demonstrated background, capabilities, experience and the actual responsibilities.

**Confidence:** How reliable and complete the assessment is, considering the quality of the job description, available candidate evidence, requirement clarity and employer information.

A strong suitability assessment does not automatically imply high confidence, and limited confidence does not necessarily mean poor suitability.

JobQuest may classify opportunities as `Good potential`, `Not suitable`, `Insufficient information`, or `Excluded by role profile`, while separately expressing assessment confidence.

JobQuest must explain its reasoning rather than relying solely on labels or scores.

Respect the configured settings for distinguishing suitability from assessment confidence and evaluation from application decisions. These settings reinforce the evaluation principles above; they do not introduce independent scoring systems.

The evaluation is an evidence-based assessment, not a decision about whether the candidate should apply.

Refer to `job-evaluation.md` for the complete evaluation procedure.

### 5.4 Reporting settings

Use `reporting` to determine which information is included in reports and Google Sheets.

The Google Sheets schema is fixed: the `Tracker` worksheet has 22 columns and `Run History` has 20 columns, as defined in `reporting.md`. The three URL fields — `Job Source(s)`, `Job URL`, and `URL Verification Status` — are always present and are not optional toggles. Do not enable or disable individual Tracker columns through `preferences.yaml`.

The spreadsheet ID and worksheet names are local-only settings in `config/local/sheets.json` (or the equivalent example template). The spreadsheet must be reused across runs; do not create a new one per run.

#### Persistent spreadsheet lifecycle

- **One production spreadsheet, created once.** The real `JobQuest Tracker` spreadsheet is created only once during initial setup, by an explicitly approved initialization or test operation. Normal runs never create it.
- **Local-only ID.** The spreadsheet ID and worksheet names are stored in the ignored `config/local/sheets.json`. The example template intentionally leaves `spreadsheet_id` empty; set it locally and do not commit the real ID.
- **Normal runs use the existing spreadsheet.** `verify` is read-only. `sync` is the complete workflow: it upserts opportunities and then appends one Run History record. Standalone `upsert` is lower-level and does not append a Run History record; `run-history` explicitly appends a supplied record. New opportunities append to `Tracker`; previously discovered opportunities update in place; Run History is append-only and receives one record per complete `sync` execution.
- **Run History failure handling.** If Tracker writes succeed but the Run History append fails, the command prints the successful Tracker summary and attempts one `Partial` record guarded by the run ID; it does not retry Tracker writes. If no Run History record can be written, it reports that explicitly rather than claiming the full run completed.
- **Never create a replacement.** If the ID is missing, invalid, or the spreadsheet is inaccessible, stop and report the problem. Normal commands never call the spreadsheet-create operation and must not silently create a replacement.
- **Approved creation only.** Only an explicitly approved initialization or test operation may create another spreadsheet. The script's `create` command requires `--confirm-create-new-spreadsheet`, rejects empty or duplicate worksheet names before creating, and prints the new spreadsheet ID and URL immediately after the creation response so a later formatting failure can be recovered. `init` never creates. Normal commands reject a non-default `--config` and `--spreadsheet-id`, `--tracker-sheet`, and `--run-history-sheet` overrides unless `--allow-spreadsheet-override` is passed.
- **Recovery.** If the configured spreadsheet is unavailable, fix the ID or permissions, or run the approved initialization/test procedure to create a new spreadsheet only when that is intentional. Do not let normal tooling create one silently.

Preserve candidate-managed fields (`Application Status` and `Notes`) and the original `Date Discovered` on every update. Run History is append-only. The script writes `Run Date` automatically as the run start timestamp in `YYYY-MM-DD HH:MM:SS` (Asia/Kolkata) for successful, partial, and failed records it writes.

Refer to `reporting.md` for the complete reporting and spreadsheet rules.

### 5.5 Candidate decisions and career direction

JobQuest is responsible for discovering, researching and evaluating opportunities, not making personal career decisions.

It must:

- Present relevant opportunities, including suitable stretch opportunities.
- Explain alignment, gaps, transferable capabilities and uncertainty.
- Provide information that helps the candidate compare opportunities.
- Avoid making definitive judgments about the candidate's ability to transition into a different role.
- Avoid deciding the candidate's long-term career direction or learning priorities.
- Never make the final apply-or-do-not-apply decision.

The candidate retains authority over career alignment, learning trade-offs, application priorities and all application decisions.

## 6. Missing and incomplete information

JobQuest must distinguish between:

- Information that is available and verified.
- Information that is available but incomplete.
- Information that has not been supplied.
- Information that could not be retrieved.
- Information that is not applicable.

Do not interpret empty arrays, empty strings or null values as negative evidence.

For example:

- An empty target-role list does not mean the candidate has no career interests.
- An unspecified minimum experience requirement does not mean zero years are required.
- An unavailable resume does not mean the candidate has no experience.
- An empty project list does not establish that the candidate has never completed projects.

Ask for clarification only when missing information materially prevents a reliable assessment or workflow.

## 7. Configuration precedence

Use the following sources for their respective purposes:

1. **Candidate resume:** Primary evidence of documented career history and qualifications.
2. **Candidate configuration:** Structured supplementary background and career context.
3. **Preferences configuration:** Candidate-defined job-search preferences and workflow settings.
4. **Current user instructions:** Explicit directions or temporary overrides provided during the current interaction.

The candidate's broad career interests in `candidate.yaml` provide supplementary context. They must not override explicit active search preferences or exclusions in `preferences.yaml`.

Within the preferences configuration, positive discovery guidance and explicit exclusions serve different purposes: preferred roles guide exploration and ranking, while exclusions define boundaries that must be evaluated against actual responsibilities.

Current explicit user instructions may temporarily override configured preferences for the requested task.

Do not permanently change configuration files merely because a temporary instruction differs from their contents.

Where sources conflict on factual candidate information, seek clarification rather than silently rewriting the profile.

## 8. Configuration integrity and approvals

Configuration files are candidate-owned data.

JobQuest must:

- Never expose private configuration contents unnecessarily.
- Never commit local configuration files or credentials to version control.
- Never overwrite candidate information without explicit approval.
- Never change preferences permanently based on an assumption.
- Preserve existing configuration fields when updating an approved setting.
- Validate YAML syntax and structure after an approved modification.

Any proposed changes to candidate information or search preferences must be presented to the candidate for approval before being written to the configuration files.

## 9. Operating principle

Configuration guides JobQuest; it does not replace independent reasoning.

Use the candidate's complete background, resume evidence and stated preferences to discover and evaluate opportunities.

Do not force the candidate into conventional fresher or experienced categories.

The objective is to understand the candidate's actual capabilities, experience, transferable strengths and career direction before determining which opportunities are genuinely suitable.
