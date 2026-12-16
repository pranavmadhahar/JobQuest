# JobQuest — Your AI Job & Career Consultant

JobQuest is an intelligent, on-demand AI career consultant that helps a candidate understand their professional value, discover relevant opportunities, and make better-informed career decisions.

Powered by Hermes and its configured AI model, JobQuest combines contextual reasoning with on-demand information gathering from configured sources to deliver more than conventional job search and keyword matching.

JobQuest is a focused personal career-intelligence tool. It is designed around approved capabilities including Resume Intelligence, Intelligent Job Discovery, Contextual Fit Assessment, Employer Intelligence, and Career Decision Support, with human review. Resume Intelligence is one optional, user-facing capability. It starts with the Level 1 evidence base automatically and can be extended with optional deeper research; Level 1 and Level 2 are internal depth distinctions only. Both paths are offline-tested. Actual resume content is shared through one reusable extraction/provenance capability with job discovery/evaluation and Resume Intelligence. Level 2 does not fetch web sources itself; the Hermes agent performs the focused research within the candidate's declared career domains and produces/validates the brief, and Resume Intelligence validates and integrates it. It is not an application-submission system, a recruiter outreach tool, an automatic hiring decision engine, or an autonomous recruitment platform.

## Contents

- [What JobQuest Is](#what-jobquest-is)
  - [Product identity](#product-identity)
  - [Core capabilities](#core-capabilities)
  - [Product boundaries](#product-boundaries)
- [How JobQuest Works Through Hermes](#how-jobquest-works-through-hermes)
  - [Architecture and responsibilities](#architecture-and-responsibilities)
  - [Plugin, skill, and runner](#plugin-skill-and-runner)
  - [Built-in handler and model selection](#built-in-handler-and-model-selection)
- [Fresh Installation](#fresh-installation)
  - [Prerequisites](#prerequisites)
  - [1. Install the project](#1-install-the-project)
  - [2. Configure the candidate and preferences](#2-configure-the-candidate-and-preferences)
  - [3. Configure discovery providers](#3-configure-discovery-providers)
  - [4. Configure PostgreSQL and migrations](#4-configure-postgresql-and-migrations)
  - [Apply migrations](#apply-migrations)
- [Verify Installation](#verify-installation)
  - [Offline tests](#offline-tests)
  - [Connectivity and application-role checks](#connectivity-and-application-role-checks)
- [Normal Workflow](#normal-workflow)
  - [Job discovery](#job-discovery)
  - [Contextual assessment](#contextual-assessment)
  - [Resume Intelligence](#resume-intelligence)
  - [Employer Intelligence](#employer-intelligence)
  - [Reporting and tracking](#reporting-and-tracking)
  - [Optional Gmail workflow](#optional-gmail-workflow)
- [Current Limitations and Verification Status](#current-limitations-and-verification-status)
  - [Verification status at a glance](#verification-status-at-a-glance)
  - [Known limitations](#known-limitations)
  - [What verification does not prove](#what-verification-does-not-prove)
- [Safety Boundaries](#safety-boundaries)
- [Source of Truth and Further Reading](#source-of-truth-and-further-reading)

## What JobQuest Is

### Product identity

JobQuest is designed for a single candidate who wants a focused, on-demand career-intelligence assistant rather than a broad job board or an autonomous recruitment service. It helps a candidate understand their professional value, explore relevant opportunities, research employers, and make better-informed decisions about where to focus. Resume Intelligence is one optional, user-facing capability. It starts with the Level 1 evidence base automatically and can be extended with optional deeper research; Level 1 and Level 2 are internal depth distinctions only.

JobQuest is advisory and candidate-controlled. It produces research, assessments, and recommendations for human review. It does not make hiring decisions, submit applications, contact recruiters or employers on the candidate's behalf, or automatically change the candidate's canonical profile or resume.

### Core capabilities

JobQuest combines several capabilities around one candidate and one workflow. The capabilities are complementary: discovery supplies opportunity information, assessment interprets it against the candidate, Resume Intelligence is designed to improve how the candidate's genuine experience is presented, Employer Intelligence adds organization-specific context, and Career Decision Support connects the results to the candidate's next focus.

#### A. Resume Intelligence — flagship capability

Resume Intelligence is a first-class, optional, user-facing capability. It starts with the Level 1 evidence base automatically: actual extracted resume content loaded through the shared `scripts/resume_access.py` capability (Google Drive/Docs via the existing Hermes Google Workspace interface, or a local DOCX, text-based PDF, or plain-text file), plus the structured candidate YAML profile as supplementary context, evaluated opportunities and job descriptions, and employer research already available through the JobQuest workflow. It produces the evidence-based analysis, then offers optional deeper market/employer research. If the user asks for it or accepts a clear offer, the Hermes agent performs focused live research within the candidate's declared career domains, produces and validates a sourced brief, and incorporates it into the same analysis/report. Level 1 findings are preserved and enriched; Level 2 is an internal depth distinction, not a separate user-facing feature. The structured profile is never a substitute for the resume. The capability does not run discovery, fresh research automatically, the full pipeline, or reporting automatically. `jobquest_resume` is unrelated Apify run collection.

**Internal depth levels (not user-facing)**

- **Level 1 (internal):** uses the actual resume, candidate profile/supplementary context, evaluated opportunities, job descriptions, employer requirements, and available existing research. It does not introduce redundant job searches or automatic fresh research. If resume access is unavailable, Resume Intelligence fails closed and never substitutes profile-only evidence.
- **Level 2 (internal):** extends the same analysis with a validated, focused market/employer research brief produced by the Hermes agent within the candidate's declared domains. It preserves source attribution, publication/access dates, limitations, and uncertainty, and converts only verified, market-relevant findings into market-requirement evidence. Model inferences and unanswered questions remain visible but are not treated as verified requirements. Adjacent-role research must be explicitly tied to the user's selected target domains; generic historical expansion is rejected. If research tools or a valid brief are unavailable, deeper research is reported as not completed and the Level 1 analysis is still provided.

**Implemented boundaries**

The capability starts with the Level 1 evidence base and adds the optional deeper extension only when requested or accepted. The internal CLI `--level` and `--research-json` controls remain orchestration/testing controls, not user-facing options. The Python component does not call web_search, web_extract, or browser_exec and cannot initiate live research; the Hermes agent performs the focused research and produces/validates the brief. The Level 1 integration is independently callable and read-only: it loads the candidate/preferences YAML, loads actual resume content through the shared `resume_access` capability, and loads either an explicit evaluated-opportunities JSON file or current/final evaluations from an existing JobQuest run checkpoint. It calls the isolated core with the existing Hermes-selected model (or an injected offline source in tests) and emits recommendations plus a separate cross-cutting ATS assessment with four dimensions: keyword/terminology alignment, responsibilities/achievements clarity, resume structure, and formatting/parsing risk. DOCX/PDF inputs with usable structure metadata can produce an `ASSESSED` or `PARTIAL` `FORMATTING_PARSING` finding that explicitly states document inspection only and no ATS parser; plain text must use `NOT_ASSESSABLE`. No parser is claimed to have been tested. ATS findings are not a recommendation category and are linked to recommendations only through `related_recommendation_ids`.

The optional deeper extension uses the same evidence and adds a validated focused research brief that the Hermes agent produces within the candidate's declared career domains. The CLI does not perform web search or fetch sources itself. The brief must identify scope, sources, findings, and for every finding its status (`verified`, `model_inference`, or `unanswered`), source attribution, source reference, publication/access dates where available, limitations, and uncertainty. Only verified findings whose relevance includes market, role expectations, essential/preferred qualifications, employer context, industry context, or ATS terminology are converted into market-requirement evidence. Model inferences and unanswered questions remain in the report with their provenance and are never presented as verified market requirements. The brief must declare `scope.target_domains` and represent adjacent roles as `{role, domain}` entries; when candidate/preferences declare target domains, the brief must stay within them, and adjacent roles must be tied to a declared target domain even without an external allow-list. If the brief is missing, malformed, or a verified claim lacks an external source, the internal deeper-research path fails closed and writes no outputs.

Resume access boundary: normal JobQuest discovery/evaluation loads actual resume content once per run through the shared capability and passes it into the existing evaluation/L2 context. Google Drive/Docs retrieval uses the existing Hermes Google Workspace interface; local DOCX/text-based PDF/plain-text inputs use the shared extractors. The structured candidate profile is always included as supplementary context, but it is never labeled or treated as resume evidence. If resume access fails or is unavailable, discovery/evaluation continues with an explicit `UNAVAILABLE` status and an error reason, and the prompt states that the profile is not a resume and that resume-only experience, accomplishments, or formatting must not be inferred from it. Resume Intelligence remains fail-closed: it does not run with profile-only evidence. Caching avoids repeated downloads/extractions for an unchanged source; a content change re-extracts. Expired/revoked auth, missing files, unsupported formats, corrupted documents, encrypted PDFs, and empty extraction fail closed.

**User-facing flow**

Ask for Resume Intelligence, for example "analyse my resume and the opportunities I have already evaluated." The workflow starts with the Level 1 evidence base automatically and produces one Resume Intelligence report. After that report, offer optional deeper market/employer research. If the user asks for it or accepts a clear offer, the Hermes agent performs focused live research, prepares and validates a sourced brief, and enriches the same report. Do not ask the user to select Level 1 or Level 2 or to pass CLI depth options.

**Internal default CLI example (not a normal user-facing command)**

```bash
uv run python scripts/resume_intelligence_integration.py \
  --candidate config/local/candidate.yaml \
  --preferences config/local/preferences.yaml \
  --run-id RUN_ID \
  --out resume-intelligence-report.md
```

This defaults to the Level 1 evidence base.

**Internal deeper-research orchestration (not a normal user-facing command)**

```bash
uv run python scripts/resume_intelligence_integration.py \
  --candidate config/local/candidate.yaml \
  --preferences config/local/preferences.yaml \
  --run-id RUN_ID \
  --level 2 \
  --research-json focused-research.json \
  --out resume-intelligence-report.md
```

`--level 2` and `--research-json` are internal orchestration/testing controls for the optional deeper-research extension. They are not user-facing options. The normal user flow is the single Resume Intelligence request followed by an optional offer of deeper research.

The research brief is a JSON document prepared by the Hermes agent using the existing research/citation workflow. The Resume Intelligence CLI does not call web_search, web_extract, or browser_exec and cannot initiate live research. It is not fetched or generated by this component. It must include scope, sources, and findings with status, source attribution/reference, publication/access dates where available, limitations, and uncertainty. Only verified, market-relevant findings are used as market requirements; model inferences and unanswered questions remain visible in the report. If the research tools or a valid brief are unavailable, report that deeper research could not be completed and still provide the Level 1 analysis; do not substitute profile data or an unverified brief. A missing, malformed, or source-less verified brief fails closed before outputs are written.

The candidate profile's `candidate.resume` source is loaded through the shared capability. If it points to a Google Drive/Docs file, retrieval uses the existing Hermes Google Workspace capability; if it points to a local file, the shared DOCX/PDF/plain-text extractor handles it. `--resume-path` is an optional local override and must be a supported format; `--resume-text` is explicit plain text only. A Google Drive/Docs file ID is not resume text and should not be passed as `--resume-text`; configure it as the candidate resume source instead. If resume access is unavailable, the command fails closed rather than falling back to profile-only evidence. Use `--opportunities-json path.json` instead of `--run-id` when the evaluated opportunities are already in an explicit JSON array. Add `--postgres` when the existing run was persisted in PostgreSQL; omit it only when using the explicit JSON data directory (`--json-data-dir`, or `$JOBQUEST_DATA_DIR`/`.jobquest` by default). The command does not modify the candidate profile, resume, opportunity records, or any reporting artifact.

**ATS status:** ATS compatibility is a cross-cutting assessment, not a fifth recommendation category. The four dimensions above are assessed separately; unsupported keywords are reported as gaps/questions and never inserted as established qualifications.

**Analytical categories**

1. **Underrepresented experience:** capabilities, accomplishments, or responsibilities that exist in the candidate's evidence but are not communicated prominently, specifically, or in a way that connects to the target role.
2. **Unverified or missing evidence requiring candidate confirmation:** claims or experiences that cannot be checked from available evidence. The output should identify what is missing, what the candidate must confirm, and why the point matters; absence of evidence must not be treated as proof of absence.
3. **Transferable experience and hidden strengths within the candidate's chosen career field**, including evidence-supported adjacent specialisations. This category remains within the candidate's chosen field and recommends only adjacent specialisations that the evidence supports. It must not recommend unrelated fields unless the candidate explicitly requests them.
4. **Genuine development gaps:** gaps supported by evidence that the capability or requirement is absent, as distinct from a mere lack of evidence or an unverified claim.

The analysis evaluates how existing employment experience, transferable capabilities, projects, and skills can be presented more effectively for the candidate's chosen field.

**Recommendation requirements**

Recommendations must explain:

- **Candidate evidence:** what the candidate has, where it is documented, and how strongly it supports the point.
- **Market evidence:** the relevant requirement, role expectation, or research basis, including its source and date or confidence where available.
- **Relevance:** why the change matters for the candidate's chosen career field and target roles.
- **Rationale:** the reasoning connecting the evidence to the suggested wording or change.
- **Uncertainty:** what is known, inferred, or unverified, and how that affects the recommendation.
- **Candidate confirmation:** what the candidate must verify or provide before the recommendation is actionable.

The design distinguishes proven capability from inference. A claim supported by documented evidence is described as supported; a claim based on judgment, context, or incomplete evidence is labeled as inferred or unverified. The output must not present an inference as a proven fact.

**Important boundaries**

- The approved design is advisory and read-only in the first version: it recommends proposed wording or structure but does not modify, reformat, replace, delete, or otherwise change the original resume or the canonical candidate profile. Any future editing capability requires candidate review and explicit approval.
- It does not run a separate job search or launch automatic fresh research on every invocation. The default analysis reuses existing JobQuest evidence. Optional deeper research occurs only when the user asks for it or accepts a clear offer and a validated brief is available. Not every recommendation is backed by live research; when evidence is limited, the output says so.
- It is not a simple grammar-correction or resume-formatting feature. Its value is connecting the candidate's existing experience with real-world market expectations.
- It is optional and on-demand, not a routine part of a job-search, evaluation, or reporting session. The design supports on-demand use independently of a job-discovery run.
- The approved design targets clarity, relevance, structure, and applicant-tracking-system (ATS) readability where supported, but it does not guarantee an ATS score, ranking, interview, or hiring outcome.

#### B. Intelligent Job Discovery

JobQuest searches multiple configured job sources using candidate context rather than relying solely on keywords or years of experience.

- Searches configured sources such as Jooble, Adzuna, and Apify-backed Naukri/Indeed actors, subject to each source's capabilities and the operator's permissions.
- Uses the candidate's target roles, skills, locations, work preferences, career interests, and actual extracted resume content (loaded through the shared `resume_access` capability, with the structured profile as supplementary context) to plan and adapt searches.
- Considers responsibilities, technical expectations, mandatory qualifications, and evidence of experience flexibility rather than applying a single keyword or years-only filter.
- Can identify suitable project-based, transferable-experience, and fresher-friendly opportunities when supported by evidence.
- Provides structured opportunity information for further assessment and reporting.

Discovery results are raw listings, not screened or evaluated decisions. A completed search that returns no results is not evidence of adequate coverage, and an unavailable or blocked source is reported as a limitation rather than a successful search.

#### C. Contextual Fit Assessment

JobQuest evaluates actual role expectations against the candidate's employment experience, capabilities, and projects.

- Distinguishes mandatory requirements from preferred qualifications.
- Evaluates experience expectations contextually instead of using simplistic years-only filtering.
- Explains strengths, gaps, uncertainty, and the reasons behind an assessment.
- Avoids assuming that an employer will accept alternative experience without supporting evidence.
- Separates candidate capability from employer willingness, and suitability from confidence.

This is decision support, not an automatic hiring decision engine. A recommendation is not an application decision, and a failed, pending, or invalid evaluation is not treated as a completed positive result.

#### D. Employer Intelligence

JobQuest can research employers using current information and relevant sources, including:

- Company background and business activities.
- Products, services, and market position.
- Relevant company developments and industry context.
- Employer expectations and role-specific context.
- Workplace culture information when reliable evidence is available and directly relevant.
- Sources, evidence, and uncertainty behind research findings.

Employer research is focused and proportionate. It helps the candidate understand the organization and the opportunity rather than merely collect a company description. It uses relevant employer and public sources, distinguishes the actual hiring company from an agency, job board, or listing platform, and records uncertainty. It does not routinely investigate broad employee reviews, unrelated business developments, general corporate strategy, or speculative workplace culture.

#### E. Career Decision Support

Career Decision Support connects the other capabilities. JobQuest helps a candidate:

- Understand where their experience is relevant.
- Identify market-facing resume and skill gaps.
- Decide which opportunities deserve attention.
- Connect employer research with role suitability.
- Make informed decisions about where to focus their career efforts.

JobQuest does not independently provide every form of career coaching or training. It supports the candidate's own judgment and keeps consequential decisions with the candidate.

### Product boundaries

JobQuest is a focused personal career-intelligence tool. It is:

- One candidate per installation.
- On-demand, not a 24/7 autonomous service.
- A focused personal career-intelligence tool, not a general-purpose production framework.
- Not a multi-tenant platform.
- Not an application-submission system.
- Not a recruiter outreach tool.
- Not an automatic hiring decision engine.
- Not a full application-management or recruiter CRM platform.

JobQuest assists with research, recommendations, and decision support. It does not:

- Submit applications.
- Contact recruiters or employers on the candidate's behalf.
- Automatically change the candidate's canonical profile or resume.
- Create accounts or alter candidate-managed records.
- Bypass provider authentication, quotas, paid-actor options, or approval gates.
- Provide a complete substitute for professional, legal, financial, or career-development advice.

## How JobQuest Works Through Hermes

### Architecture and responsibilities

JobQuest is designed to operate through Hermes Agent. Hermes provides the AI runtime and configured model, manages model/provider configuration and the associated credentials, and provides the environment through which JobQuest invokes AI capabilities and research tools. JobQuest provides career-specific domain logic, defines discovery and assessment workflows, and specifies approved designs for Resume Intelligence and employer research; it orchestrates relevant tasks, validates structured responses, applies product-specific rules, and maintains persistence and reporting responsibilities.

| Hermes | JobQuest |
|---|---|
| Provides the AI runtime and configured model. | Provides career-specific domain logic. |
| Manages model/provider configuration and credentials. | Defines discovery and assessment workflows; specifies approved designs for Resume Intelligence and employer research. |
| Provides the environment for invoking AI capabilities and research tools. | Orchestrates relevant tasks. |
| Coordinates the surrounding agent session and tool loop. | Validates structured responses and applies product-specific rules. |
| Supplies contextual reasoning through the configured model. | Maintains persistence and reporting responsibilities. |

JobQuest retains only the minimal task orchestration and response/schema validation required by its business logic. It does not maintain a separate provider-specific LLM adapter or duplicate provider credentials and model selection. Discovery-source providers — Jooble, Adzuna, and Apify-backed Naukri/Indeed — are separate from the LLM proxy/provider architecture. JobQuest configures discovery credentials and permissions; it does not choose the LLM model or manage LLM credentials.

Real-time research depends on the configured sources and tools actually being invoked. JobQuest does not imply universal or continuous internet access, and a source being enabled does not mean a search or research call has succeeded.

### Plugin, skill, and runner

The JobQuest Hermes plugin lives in `plugins/hermes` and provides three discovery tools:

- `jobquest_search` — starts an initial discovery cycle and saves execution state for later resume/expand. New Apify Actor executions are disabled by default; set `allow_apify_execution=true` only with explicit user authorization.
- `jobquest_resume` — collects eligible previously started Apify runs; it does not start new runs or create new plans. Collection is enabled by default (`allow_apify_collection=true`) and can be disabled independently.
- `jobquest_expand` — creates and executes an adaptive expansion plan from saved execution state/observations; new Apify executions are disabled by default.

Verify the installed plugin without modifying it:

```bash
hermes plugins doctor jobquest
hermes plugins list
```

Enable it if your Hermes setup does not already have it enabled:

```bash
hermes plugins enable jobquest
```

The plugin manifest is `plugins/hermes/plugin.yaml`; the registration code is `plugins/hermes/__init__.py`; the tool implementations are in `plugins/hermes/tools.py`.

The workflow manual is the project skill at `.agents/skills/jobquest/SKILL.md`, with references under `.agents/skills/jobquest/references/`. Hermes loads project skills from the repository when working in the JobQuest project. If a new session does not load the project skill, trust the project root:

```bash
hermes skills trust
```

Then verify the skill list/instructions in a fresh session. Do not duplicate or fork the skill manually; use the repository copy and keep its reference hashes consistent. The skill's §9 lists the authoritative reference documents for configuration, discovery, evaluation, employer research, Resume Intelligence, reporting, and safety.

The plugin tools are discovery-focused; they do not replace the full evaluation/reporting pipeline. For a full operational run, invoke the standalone runner (`scripts/jobquest_run.py`) with the raw listings and explicit candidate/preferences/manifest/config/evidence. The runner builds a shared PostgreSQL dependency set, enforces operational L2/evaluation handlers, and calls `run_pipeline()`.

### Built-in handler and model selection

The built-in `hermes_proxy` handler sends through a managed local Hermes proxy. The model is read from the existing Hermes configuration; the proxy provider, endpoint, and default port are deployment configuration, not permanent product requirements. Current installation configuration uses the configured Nous provider and the currently configured Hermes model `upstage/solar-mini-4-5:free`; that model/provider choice is deployment configuration for this installation, not a universal Hermes default or a JobQuest product requirement, and JobQuest does not choose or pin the model. JobQuest does not choose the LLM model or manage credentials.

When these handlers are selected, the runner starts and stops the proxy for that request, waits for its authenticated health endpoint, sends prompts through the OpenAI-compatible endpoint, and stops it in a `finally` block. It refuses to bind an occupied port, never adopts an unmanaged proxy, and reports failure if cleanup leaves the port bound.

The proxy carries the existing Hermes OAuth credential; JobQuest sends no API key, receives no credential, and stores none. See `docs/jobquest-v1-runner.md` for lifecycle, exit codes, and limitations.

An optional `JOBQUEST_HERMES_PROXY_URL` can override the built-in handler's base URL; the managed proxy path requires a local loopback address. The current loopback default URL and port are deployment defaults, not product requirements.

A real Hermes-authenticated invocation was verified outside pytest in a prior verification; the complete real-model L2/evaluation pipeline was not run. See the implementation-status document for the current verification boundary.

## Fresh Installation

### Prerequisites

- Python 3.14 or newer.
- [`uv`](https://docs.astral.sh/uv/) for dependency and environment management.
- PostgreSQL 17 for an operational database. PostgreSQL is the default operational persistence backend; JSON is an explicit offline/test mode.
- Hermes Agent for normal tool-driven use. The JobQuest plugin exposes three discovery tools and the project skill documents the full workflow.
- Optional for reporting: project-owned Google OAuth credentials for Google Sheets, and separate project-owned Gmail credentials only if the approved Gmail pilot is activated.
- Optional for discovery: provider credentials for Jooble, Adzuna, and/or Apify-backed Naukri/Indeed.

Do not install or run a full live pipeline merely to test installation. Start with offline checks and, when authorized, a controlled run.

Installation responsibilities are intentionally separate:

- uv/Python dependencies: install uv and run `uv sync --locked` from the project root; use `uv run --locked` for commands.
- PostgreSQL server and database provisioning: install/configure PostgreSQL 17, inspect whether the least-privilege role/database exist, and create them only if absent; this is separate from application dependencies.
- JobQuest migrations: apply the reviewed migrations with the project runner after the database/role exist; migrations are not part of `uv sync`.
- Hermes Agent installation: install/configure Hermes Agent for normal tool-driven use; JobQuest does not install Hermes.
- JobQuest plugin and skill registration: link/install the JobQuest Hermes plugin and trust/load the project skill; this is separate from dependency installation.
- External credentials: provide provider OAuth/API credentials only for the features actually used; credentials are environment-only and are not installed by `uv sync`.

### 1. Install the project

From the JobQuest project root:

```bash
uv sync --locked
```

Use `uv run --locked` for commands so the locked dependency set is used. The project declares Python `>=3.14` and its runtime/test dependencies in `pyproject.toml`/`uv.lock`.

### 2. Configure the candidate and preferences

Copy the examples into the private local configuration directory:

```bash
cp config/examples/candidate.example.yaml config/local/candidate.yaml
cp config/examples/preferences.example.yaml config/local/preferences.yaml
```

Fill in the candidate's real evidence and preferences. Both files must be YAML mappings with `schema_version: 1`. The runner and pipeline validate schema/version and required configuration; they do not substitute private data silently.

- `config/local/candidate.yaml` contains private candidate information, resume references, education, professional history, projects, certifications, career interests, and additional context.
- `config/local/preferences.yaml` contains target/excluded roles and skills, locations, work arrangements, employment types, experience ranges, industries, compensation, discovery dimensions, evaluation policy, and reporting options.

`config/local/` is private and ignored by Git. Do not commit candidate data or preferences. The examples are templates, not usable operational configurations.

### 3. Configure discovery providers

Provider credentials are environment-only. Never put them in a JSON request payload, documentation, Git, or logs. `.env.example` is a reference; the real `.env` is private.

| Provider | Role | Credential environment variable(s) |
|---|---|---|
| Jooble | Direct REST search API; one query and one location per request; pagination via page tokens. | `JOOBLE_API_KEY` |
| Adzuna | Direct REST search API; one query and one location per request; pagination/continuation. | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |
| Naukri | Apify Actor execution; multiple terms/locations where the Actor supports them. | `APIFY_API_TOKEN` (shared) |
| Indeed | Apify Actor execution; multiple terms/locations where the Actor supports them. | `APIFY_API_TOKEN` (shared) |

These are operator-provided credentials, supplied through the runtime environment for the features actually used. JobQuest consumes them as configured source credentials and permissions; it does not independently manage, store, distribute, or rotate external provider credentials. Source configuration, task planning, and execution/collection permissions are JobQuest configuration and product rules, not provider credentials.

Adzuna credentials and adapter support exist, but the example planner has Adzuna disabled by default and it is not live-verified. Enabling it requires separate configuration/authorization and a controlled run; a configured source is not evidence of a successful search.

The search-planner example at `config/examples/search-planner.json` declares these source IDs and capabilities. Enable/disable sources and set query/location limits there. A source may be enabled in the planner but unavailable if credentials or prerequisites are missing; report that as an availability/configuration issue, not a successful search.

See `docs/cli-contract.md` for the JSON CLI and Apify execution/collection permissions.

### 4. Configure PostgreSQL and migrations

For a fresh local operational database, first inspect the existing PostgreSQL installation and verify whether the `jobquest` role and `jobquest` database already exist. Do not overwrite or reuse an existing production role/database. As a PostgreSQL administrator, the example shows separate conditional statements:

```sql
-- Run only if the role does not already exist.
CREATE ROLE jobquest LOGIN
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 10;

-- Run only if the database does not already exist.
CREATE DATABASE jobquest
  OWNER jobquest
  ENCODING 'UTF8'
  LC_COLLATE 'en_US.UTF-8'
  LC_CTYPE 'en_US.UTF-8'
  TEMPLATE template0
  CONNECTION LIMIT 10;
```

Check first with an administrator connection, for example `\du jobquest` and `\l jobquest`, or query `pg_roles`/`pg_database`. Execute `CREATE ROLE` only if the role is absent, and `CREATE DATABASE` only if the database is absent. Do not rerun the block blindly against an existing production database or role. If either object already exists, verify ownership, privileges, schema/migration state, and connection settings, then use the existing setup.

The `LC_COLLATE` and `LC_CTYPE` values must match locales available on the target PostgreSQL host. `en_US.UTF-8` is only an example; check `locale -a` or the supported-locale information for the target and use an existing locale. If the selected locale is unavailable, `CREATE DATABASE` may fail; do not assume `en_US.UTF-8` exists everywhere.

Set the role password interactively (`\password jobquest`) so it is not written to shell history or command-line arguments. The application role must not be a superuser or have creation/bypass privileges.

The application reads discrete settings or a DSN from the environment:

```dotenv
JOBQUEST_DB_HOST=127.0.0.1
JOBQUEST_DB_PORT=5432
JOBQUEST_DB_NAME=jobquest
JOBQUEST_DB_USER=jobquest
# Optional discrete password, or use a protected pgpass file:
# JOBQUEST_DB_PASSWORD=...
PGPASSFILE=$HOME/.config/jobquest/production.pgpass
JOBQUEST_PERSISTENCE=postgres
```

`JOBQUEST_DATABASE_URL` is also supported and takes precedence when set. Relative `JOBQUEST_DATA_DIR` values resolve against the project root when JSON offline mode is used.

`production.pgpass` should be mode `0600`, owned by the operator, and outside the repository. For example, it may be `$HOME/.config/jobquest/production.pgpass`; use the operator's protected path or secret manager instead. Do not display or commit its contents. If your environment uses a different protected pgpass path or secret manager, point `PGPASSFILE` at it rather than placing a password in `.env` or a repository file.

#### Apply migrations

The migration runner does not load `.env` automatically. In a fresh shell, export the protected database/pgpass settings first, for example:

```bash
set -a
. ./.env
set +a
```

or export the same `JOBQUEST_DB_*`/`PGPASSFILE` values directly. The JSON CLI/plugin loads `.env` itself. Never print the `.env` contents.

Check the current state first:

```bash
uv run --locked python -m scripts.migrate --check
```

A dry run that recognizes all pending migrations:

```bash
uv run --locked python -m scripts.migrate --dry-run
```

The apply command applies pending versions in order, preserving the runner's transaction boundaries:

```bash
uv run --locked python -m scripts.migrate
```

For controlled one-at-a-time production execution, use the same runner with a temporary, version-scoped migration directory outside the repository containing only the target `.sql` file (a symlink to the repository file is sufficient). For example, for `0001`:

1. Replace `/path/to/jobquest-repo` with the actual repository path. This is a non-executable example path, not a real directory; do not run the example until it is replaced.
2. Create a temporary directory outside the repository, for example `/tmp/jobquest-migration-0001`.
3. Ensure only the intended migration SQL file is present in that directory; a symlink to the repository file is sufficient if it is the only file.
4. Run the migration:

```bash
mkdir -p /tmp/jobquest-migration-0001
ln -s /path/to/jobquest-repo/migrations/0001_init.sql /tmp/jobquest-migration-0001/0001_init.sql
uv run --locked python -m scripts.migrate --directory /tmp/jobquest-migration-0001
```

5. Verify migration history and the recorded checksum after execution.
6. If execution and verification succeed, remove the temporary directory.

Do not edit `migrate.py` or the SQL to work around this. Never run two migration processes concurrently; the runner has no advisory lock. The runner applies all pending versions in one invocation when using the repository migration directory. Remove the temporary directory only after successful verification; if execution fails, retain it for diagnosis and follow the recovery/approval process.

The migration workflow is designed to be forward-only: `0002` and `0003` have no down files. The runner has a destructive `--downgrade` path that requires explicit confirmation and a matching `<version>_down.sql`; do not use it for normal operations. Use backup/restore or an approved recovery plan instead. `0001_init.sql` is immutable once applied, `0002` is a forward-only FK hardening migration, and `0003` makes the screening supersession columns nullable and adds invariants. Back up before any future migration or recovery operation.

Target-database migration state must be verified, not assumed. Run `uv run --locked python -m scripts.migrate --check` and `--dry-run` against the target database before any apply, and apply only pending migrations with the required backups and approval. Do not treat a repository copy, a prior environment's migration set, or a documented production snapshot as the target's current state. Migration, schema, and application-connectivity checks are not a full live pipeline validation. The current verified production state, schema counts, backup/recovery record, and historical operational evidence are documented in `docs/jobquest-v1-implementation-status.md`; this README does not restate a historical snapshot.

Current schema/persistence architecture: PostgreSQL is authoritative for operational persistence. `run_pipeline` builds a shared `PostgresOpportunityRepository`, `PostgresRunCheckpointRepository`, and `PostgresLLMCallLedger` with one owned connection. Missing configuration fails closed; JSON/in-memory repositories are rejected in PostgreSQL mode. The JSON repositories/ledger remain explicit offline/test mode.

## Verify Installation

### Offline tests

```bash
uv run --locked python -m scripts.migrate --check
uv run --locked pytest -q
```

Offline tests use synthetic fixtures/fakes and make no live provider, LLM, URL, research, Sheets, or Gmail calls. The status document records the last full-suite result and the pytest-cache qualification; run a fresh full suite before treating the suite as currently clean. Application connectivity uses the application-role loader, not an administrator connection. Migration/schema/application-connectivity verification is not a full live pipeline validation. `migrate.py --check` must report `migration check: OK` and exit 0 when the schema is current.

### Connectivity and application-role checks

A live full pipeline is not required for a connectivity check. The application-role loader reports the authenticated role, database, migration rows, and opportunity count. Use that read-only path to confirm connectivity; do not use an administrator connection or `SET ROLE` as a substitute for application authentication.

## Normal Workflow

### Job discovery

The adaptive search planner turns candidate/preferences and the search-policy configuration into source-specific tasks. `scripts/adaptive_search_planner.py` is the authoritative planning implementation; it creates tasks but does not execute external searches. After execution, observations are used to decide whether to expand coverage, try alternative terms, continue pagination, or stop. Coverage is distinct from execution status: a completed task that returned no results is not evidence of adequate coverage.

The plugin exposes discovery-focused plugin tools:

- `jobquest_search` — plans and executes an initial discovery cycle, saves execution state/observations, and returns raw listings and summary counts.
- `jobquest_resume` — collects eligible previously started Apify runs; it does not start new runs or create new plans.
- `jobquest_expand` — creates and executes an adaptive expansion plan from saved execution state/observations.

For a full operational run, invoke the standalone runner with raw listings and explicit candidate/preferences/manifest/config/evidence. The runner builds a shared PostgreSQL dependency set, enforces operational L2/evaluation handlers, and calls `run_pipeline()`.

Provider roles and permissions:

| Provider | Search style | Pagination | Credentials | Permission boundary |
|---|---|---|---|---|
| Jooble | One query, one location per request | Page tokens | `JOOBLE_API_KEY` | Provider quota/rate limits; no paid upgrade without approval. |
| Adzuna | One query, one location per request | Provider continuation | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Provider quota/rate limits; trial/validation allowances are not permanent entitlements. |
| Naukri Actor | Multiple terms/locations where the Actor supports them | Actor/dataset continuation if supported | `APIFY_API_TOKEN` | Apify execution/collection permissions; shared daily run quota; no paid proxies/chargeable options without approval. |
| Indeed Actor | Multiple terms/locations where the Actor supports them | Actor/dataset continuation if supported | `APIFY_API_TOKEN` | Apify execution/collection permissions; shared daily run quota; no paid proxies/chargeable options without approval. |

Apify execution and collection are controlled independently:

- `allow_apify_execution` defaults to `false`; new Actor runs require explicit authorization.
- `allow_apify_collection` defaults to `true`; collecting existing/running runs does not start a new run or consume an additional execution slot.
- The shared daily Apify execution quota remains in force. The daily quota does not enforce the monthly compute allowance; monitor that separately.
- The monthly Apify compute allowance is a provider limit, not a JobQuest entitlement. Do not silently purchase capacity or enable paid proxies.

The CLI contract (`docs/cli-contract.md`) defines the JSON operations and permission fields. The plugin tool schemas expose the same `allow_apify_execution`/`allow_apify_collection` options.

Collection, resume, and expansion:

- New listings are normalized and retained with source provenance; retries use ingest keys, and genuine re-retrievals/new content can produce new rows.
- Deduplication uses canonical URLs and identity evidence; ambiguous near-duplicates remain visible and block completion until resolved.
- Execution state persists task status, provider metadata, observations, and pending/failed/blocked work. `jobquest_resume` collects eligible existing work; it does not start new plans or new Actor runs.
- Expansion uses coverage gaps and relevant-job yield, not raw volume. If a source is unavailable, a quota is exhausted, an Actor is unauthorized, or an implementation is missing, the affected task is blocked/preserved and the coverage limitation is reported.
- Never silently purchase additional capacity, enable paid proxies, or upgrade a service.

Provider credentials are read from the environment by the Python runtime. They must not be supplied by Hermes in JSON request payloads, copied into task metadata, logged, or committed. Missing credentials should produce a blocked/unavailable task with a clear reason, not a fabricated success. See `docs/source-adapter-contracts.md` for the common adapter interface, result/error contracts, pagination, normalization, retry/idempotency, and resource safeguards.

### Contextual assessment

Evaluation uses the candidate's full profile evidence (professional history, projects, skills, education, certifications, internships, achievements, transferable skills, and additional context) against the job's explicit and inferred requirements. The evaluation policy requires evidence, distinguishes mandatory/preferred/desirable requirements, assesses equivalent experience and transferable skills, considers career gaps in context, explains skill gaps, and discloses uncertainty.

The assessment is separated from candidate confidence and from any application decision. A recommendation (`Recommended`, `Further Review`, `Not Recommended`, or `Not Established`) is not an application decision. A failed/pending/invalid evaluation is `Not Evaluated` or `Blocked`, not a completed `Defer`/`Retain`. A valid `Defer` is completed screening and does not automatically make the run Partial.

Deterministic L1 hard rules and prohibited-reason guardrails run before/around LLM evaluation. Prohibited automatic exclusions include advertised experience alone, Senior/Lead/Architect titles alone, missing technology/skill alone, missing salary alone, and incomplete/ambiguous descriptions alone. `Not Suitable` is reserved for a conclusive mandatory eligibility barrier unless a documented, approved broader mismatch/substantial-conflict route is explicitly enabled; the broader route is deferred.

Final ranking is deterministic from persisted final assessments. Final work requires the mandatory research/verification evidence defined by the policy; optional omissions are recorded as limitations rather than silently ignored. The `Recommended`/`Final` eligibility rules live in the evaluation and reporting references.

Triggered employer research gathers focused evidence about the employer/flexibility; it is not a generic web crawl. Research records must be attributed, tied to the opportunity, and distinguished from candidate evidence. URL verification produces statuses such as verified, available-but-not-verified, unavailable/expired/inaccessible, blocked/inconclusive, and not provided; a successfully opened URL is not proof that applications are still being accepted.

### Resume Intelligence

**Status:** One optional, user-facing Resume Intelligence capability, with Level 1 as the automatic evidence base and deeper research as an optional internal extension. Both are implemented and offline-tested; live research, live Drive, and live model/runtime are not live-verified.

Resume Intelligence is optional and on-demand. It is not part of a routine job-search, evaluation, or reporting run. The user invokes only Resume Intelligence. The workflow starts automatically with the Level 1 evidence base: actual resume content loaded through the shared `resume_access` capability from the configured Google Drive/Docs source or a local DOCX/text-based PDF/plain-text path, the structured candidate YAML profile as supplementary context, and current/final evaluated opportunities from an explicit JSON file or an existing JobQuest run checkpoint. It calls the isolated core with the existing Hermes-selected model (or an injected offline source in tests) and returns evidence-grounded recommendations plus a separate cross-cutting ATS assessment covering keyword/terminology alignment, responsibilities/achievements clarity, resume structure, and formatting/parsing risk. DOCX/PDF inputs with usable structure metadata can produce an `ASSESSED` or `PARTIAL` `FORMATTING_PARSING` finding that states document inspection only and no ATS parser; plain text uses `NOT_ASSESSABLE`, and no parser test is claimed. If resume access is unavailable, the capability fails closed; `--profile-only` no longer exists and profile evidence is never substituted for the resume.

After the Level 1 analysis, the workflow offers optional deeper market/employer research. If the user asks for it or accepts a clear offer, the Hermes agent performs focused live research within the candidate's declared career domains, prepares and validates a sourced brief, and incorporates it into the same analysis/report as an internal Level 2 extension. Level 1 findings are preserved and enriched. The internal `--level` and `--research-json` CLI controls remain orchestration/testing controls, not user-facing options. The Python component does not call web_search, web_extract, or browser_exec and cannot initiate live research; the Hermes agent performs the research. If deeper research cannot be completed, the agent must say so and still provide the Level 1 analysis. If the optional brief is missing, malformed, or source-less, the deeper-research path fails closed and writes no outputs.

The workflow builds a source-grounded evidence inventory; analyzes the four analytical categories; and uses recurring requirements across relevant evaluated opportunities rather than tailoring the resume independently for every listing. It produces recommendations separately from the original resume. Each recommendation explains candidate evidence, market evidence, relevance, rationale, uncertainty, and any required candidate confirmation. The first version is read-only: it presents proposed changes and does not write to, reformat, replace, delete, or otherwise modify the original resume.

Resume Intelligence does not run a separate job search or launch automatic fresh research. It reuses evaluated job descriptions and candidate-to-role assessments from the JobQuest workflow by default. Optional deeper research adds focused market/employer findings only when the user explicitly requests or accepts them and a validated brief is available; the brief must include status, source attribution/reference, dates where available, limitations, and uncertainty. Only verified, market-relevant findings become market requirements; model inferences and unanswered questions are reported separately. This component does not fetch sources itself. It does not replace requirement matching, suitability determination, employer-flexibility assessment, or confidence assessment. Not every recommendation is backed by live research; when evidence is limited, the output says so.

Recommendations require candidate review and explicit approval before any future editing capability is used. The current implementation does not modify the canonical profile or resume automatically.

### Employer Intelligence

Employer research is focused and proportionate. It is triggered when employer information or potential flexibility could materially affect an evaluation. It prefers official employer sources and career pages, records supporting URLs, and distinguishes the actual hiring company from a recruitment agency, job board, or listing platform.

Research can cover company background and business activities, products/services and market position, relevant company developments and industry context, employer expectations and role-specific context, and workplace culture information when reliable evidence is available and directly relevant. It records sources, evidence, and uncertainty, and does not treat an absence of information as evidence that an employer is either flexible or inflexible.

Employer flexibility evidence is assessed separately from candidate capability. It does not infer that an employer accepts project-based, transferable, or alternative experience without supporting evidence. The implementation does not routinely investigate broad employee reviews, unrelated business developments, general corporate strategy, or speculative workplace culture. Live fetch/provider behavior remains a live-verification gap.

### Reporting and tracking

The pipeline produces decisions, evaluations, tracker rows, coverage counts, and a Run History record. A clean Sheets synchronization is not workflow completion: `cmd_sync` writes Completed/OK only when the run record explicitly records workflow completeness; otherwise it writes Partial/PARTIAL with a note. Run History is a synchronization report, not a full workflow report; it does not carry every plugin task status, research/verification detail, or provider usage.

The external tracker is the Google Sheets workbook `JobQuest Tracker` with `Tracker` and `Run History` worksheets. Production remains base 22-column Tracker / 20-column Run History; the implementation also supports additive v2 32/24 schemas for new or explicitly approved workbooks. The production workbook must not be migrated to v2 without approval. Normal runs use the configured spreadsheet and never create a replacement; `create` is an explicit initialization/test path requiring confirmation.

Sheets uses project-owned Google OAuth credentials, not the global Hermes token. The minimum scope is `https://www.googleapis.com/auth/spreadsheets`; Gmail/Drive/Docs scopes are not requested by the Sheets implementation. The token is project-local (`config/local/google-token.json` by default, mode 0600, without the client secret) and is separate from any Gmail token. Manual authorization uses a Web OAuth client with `http://localhost:1` and the callback-code flow; see `docs/jobquest-google-workspace-credentials.md`.

Sheets writes are append/update operations that preserve `Date Discovered`, `Application Status`, `Notes`, protected fields, and original URLs/verification status where required. Ambiguous matches are not merged; URL discrepancies are preserved and reported. `--dry-run` performs no Sheets writes.

The Gmail workflow can attach an Excel workbook generated from the report's recommended Tracker rows. It is the base 22-column production Tracker schema, not a separate email schema; v2 32-column assessment fields are pipeline-internal and projected away. Every row must be URL-verified with a direct posting URL. The attachment is named `JobQuest_Report_<run_id>.xlsx`. Attachment creation is implemented; live attachment delivery is not verified and must not be claimed.

### Optional Gmail workflow

Gmail is implemented but disabled by default. It is optional and never a routine output of a run. The Approval 5 pilot safeguards, which require explicit operator authorization, include:

- A configurable approved recipient (`JOBQUEST_GMAIL_APPROVED_RECIPIENT`), a pinned sender identity, and no aliases/CC/BCC/additional recipients. The recipient is required and validated when Gmail sending is enabled; missing or invalid values fail closed before a send.
- One report/run; maximum 3 live pilot attempts and 3 confirmed/reconciled reports.
- A denied third attempt consumes the third attempt and exhausts the pilot; a fourth attempt is rejected without sending.
- A confirmed/reconciled report consumes the report count; a dry run consumes neither count.
- Mandatory read-back by send ID/run ID/report hash before a live send is treated as confirmed; uncertain sends remain `Uncertain` and the run `Partial`, with reconciliation before any retry.
- Content/recipient/sensitivity validation; unexpected or sensitive content does not send without review.
- Gmail status is recorded separately in Run History; a successful Sheets sync is not Gmail success.

The Gmail token/config is separate from the Sheets token. If Gmail is enabled but no authorized sender/config/approved recipient is available, the runner fails closed before a pipeline send. Repository defaults contain no Gmail credentials, approved recipient, or activation. Local runtime state may still contain prior pilot activity; repository defaults alone do not establish the state of a local installation.

## Current Limitations and Verification Status

### Verification status at a glance

| Verification category | Meaning |
|---|---|
| Implemented with offline/schema verification | Core code/artifacts exist with implementation and verification evidence: PostgreSQL 17 provisioning/connectivity and applied migrations/schema verification; application-role read-only connectivity; plugin/CLI contract; deterministic planning, normalization, screening, evaluation helper logic, reference-pack hashing, and Sheets/Gmail policy logic covered by offline tests; and migration/schema/application-connectivity verification. Offline/schema verification is not live integration verification. |
| Implemented but not live-verified | Implemented functionality whose adapters, transports, persistence paths, integration logic, or complete workflow exists, but whose complete live-service or end-to-end operation has not been verified. This includes live PostgreSQL repository/ledger/pipeline runtime; live LLM/provider/URL/research calls; live Google Sheets writes/read-back; live Gmail sending/caps/reconciliation; live uncertain external operations; employer-research/URL fetch behavior; and the full discovery-to-evaluation-to-reporting pipeline. Existing implementations are not described as unimplemented merely because they have not been live-tested. |
| Planned, incomplete, or deferred | Functionality genuinely not implemented, unfinished, or deferred, plus historical work that is deferred or not authorized. Includes future resume editing/modification; the column-14 final-only stage guard, which is not established as implemented or verified; multi-tenant support; advanced analytics; and additional worksheet functionality, including a third worksheet. Resume Intelligence is one optional, user-facing capability. Its Level 1 evidence base is automatic and offline-tested, with shared actual-resume access/provenance and use in the discovery/evaluation context. Optional deeper research is an internal Level 2 extension: it requires a validated focused research brief produced by the Hermes agent and converts only verified, market-relevant findings into market-requirement evidence while reporting model inferences/unanswered questions separately. It is not live-verified and does not fetch sources itself; the CLI's `--level`/`--research-json` are internal orchestration/testing controls. Historical raw ingestion/backfill/reconciliation is deferred and not established as implemented; no ingestion code path has been run. It is also not authorized or executed. Authorization/execution requires the appropriate verified source export/backup/source manifest, backup/restore readiness, and separate approval. Historical 30-row Sheets backfill/sentinels is designed but not executed and requires separate Sheets authorization and a verified backup. Do not treat "not authorized" as "not implemented" or "not executable"; do not claim reconciliation without a verified source and completed evidence. Do not treat approved design as completed implementation. |

Connectivity and schema checks confirm that the application role can connect and that the schema/migration state is current; they do not validate a full pipeline or live integration behavior.

### Known limitations

- A full live discovery-to-evaluation-to-reporting pipeline has not been verified. Live PostgreSQL repository/ledger/pipeline runtime, live LLM/provider/URL/research calls, live Google Sheets writes/read-back, live Gmail sending/caps/reconciliation, and live uncertain external operations remain unverified.
- The column-14 final-only stage guard is not established as implemented or verified. Do not treat it as a completed safeguard.
- Historical raw ingestion/backfill/reconciliation, including four-population reconciliation, is deferred and not established as implemented; no ingestion code path has been run. It is also not authorized or executed. Historical raw work requires a verified source export/backup/source manifest, backup/restore readiness, and separate approval. The historical 30-row Sheets backfill/sentinels is designed but not executed and requires separate Sheets authorization and a verified backup. Historical/legacy data are separate from current operational work. Do not equate "not authorized" with "not implemented" or "not executable"; do not claim reconciliation without a verified source and completed evidence.
- Live Google Sheets and Gmail integrations are not verified end to end. Excel attachment creation is implemented; live attachment delivery is not verified.
- Resume Intelligence is one optional, user-facing capability. Its Level 1 evidence base is automatic and offline-tested, with actual resume access, provenance, DOCX/PDF/text extraction, and use in the discovery/evaluation context implemented and covered by offline tests. Optional deeper research is an internal extension implemented and offline-tested with a validated focused research brief, but it is not live-verified and does not fetch sources itself; the Hermes agent performs the research. Future editing/modification is not implemented. Resume Intelligence does not automatically run during a routine job-search, evaluation, or reporting session, and it does not modify the canonical profile or resume.
- Employer research is focused and proportionate; broad employee-review, speculative workplace-culture, and unrelated business-development research are not routine. Live fetch/provider behavior remains a live-verification gap.
- Evaluation is not a substitute for human review of ambiguous evidence, legal/eligibility questions, or application strategy. The system does not infer equivalence/flexibility without evidence; contrary flexibility is preserved, not conflated.
- Evaluation output must be validated against the schema; invalid L2 output is corrected once when policy permits, otherwise the opportunity remains `Not Evaluated`/Blocked.
- JobQuest does not automatically submit applications, contact recruiters/employers, or change the candidate's canonical profile or resume.

### What verification does not prove

- Opening a job URL does not prove applications are still being accepted.
- A successful Sheets synchronization does not prove that the complete workflow succeeded.
- A clean offline test suite does not prove that a live pipeline works.
- A documented design, unused configuration flag, or absence of tests does not prove that an executable workflow exists or works.

## Safety Boundaries

- Do not expose credentials, tokens, passwords, private identifiers, or secret file contents in chat, logs, documentation, or commits.
- Do not use rehearsal credentials or an administrator/`SET ROLE` connection as a substitute for application authentication.
- Do not modify migrations, runner code, SQL, credentials, or unrelated configuration without the required approval and backups.
- Do not run a full live pipeline or live external actions without explicit operator approval and the required backups/read-only checks.
- Do not send Gmail messages or take other external actions outside the approved recipient, caps, and authorization controls.
- Do not treat incomplete research, an unavailable source, or a blocked task as evidence of a negative result or as comprehensive coverage.
- Do not infer that an employer accepts alternative experience, that a URL is still accepting applications, or that a clean sync means the full workflow succeeded.
- Keep candidate information private; do not expose it to unrelated services or include it in commits, logs, or documentation.

## Source of Truth and Further Reading

- [docs/jobquest-v1-implementation-plan.md](docs/jobquest-v1-implementation-plan.md) — V1 design baseline and recorded approvals.
- [docs/jobquest-v1-implementation-status.md](docs/jobquest-v1-implementation-status.md) — implementation state, verification evidence, historical records, and outstanding gaps.
- [docs/jobquest-v1-runner.md](docs/jobquest-v1-runner.md) — standalone full-pipeline runner request schema, exit codes, handlers, proxy lifecycle, and limitations.
- [docs/cli-contract.md](docs/cli-contract.md) — JSON CLI contract, operations, provider credentials, Apify permissions, discovery results, and error/exit codes.
- [docs/source-adapter-contracts.md](docs/source-adapter-contracts.md) — common source adapter interface, Jooble/Adzuna/Naukri/Indeed capabilities, normalization, errors, retry/idempotency, and safeguards.
- [docs/jobquest-google-workspace-credentials.md](docs/jobquest-google-workspace-credentials.md) — project-owned Google OAuth/Sheets configuration and manual authorization.
- [docs/jobquest-v1-gmail-api.md](docs/jobquest-v1-gmail-api.md) — Gmail transport, ledger/caps, read-back/reconciliation, dry runs, and production wiring.
- [.agents/skills/jobquest/SKILL.md](.agents/skills/jobquest/SKILL.md) and `references/` — Hermes workflow manual and detailed domain/reporting/safety procedures.
- [.agents/skills/jobquest/references/resume-intelligence.md](.agents/skills/jobquest/references/resume-intelligence.md) — approved Resume Intelligence design and workflow.
- [config/examples/](config/examples/) — candidate, preferences, search-planner, and Sheets examples (templates, not operational secrets/data).
- [scripts/](scripts/) — authoritative implementation for planning, adapters, evaluation, screening, verification, reporting, persistence, migrations, and the runner.

The implementation and configuration are the source of truth. If a command or configuration key is not documented here, inspect the code and the relevant reference before using it; do not invent capabilities or credentials.
