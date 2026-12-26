# JobQuest

**JobQuest — Your AI Job & Career Consultant**

JobQuest is an on-demand, AI-assisted personal job consultant and career intelligence assistant. It combines personalized opportunity discovery, contextual experience assessment, employer intelligence and career decision support to help candidates identify relevant opportunities and make better-informed career decisions. It is designed for one candidate per installation, runs locally and on demand, and uses Hermes Agent for the AI runtime, model selection, agent orchestration and supported integrations. The candidate remains in control of career decisions, configuration and external actions.

JobQuest does not submit applications, contact recruiters or employers, make hiring decisions, or autonomously modify a candidate's resume or profile.

### First-time setup

Start with [SETUP.md](SETUP.md) for the complete installation, configuration, verification and first-run guide. It covers the approval-gated Hermes setup flow, PostgreSQL and Google Sheets configuration, candidate/resume placement, discovery providers, optional Excel/Gmail, reconciliation, troubleshooting and a readiness checklist.

> **Required vs optional:** PostgreSQL and Google Sheets are required for full operational readiness. Excel is optional and on demand. Gmail is optional, disabled by default, and requires explicit per-run approval. A standalone runner may omit Sheets for isolated evaluation/test only; that is not full operational readiness.

### Quick Start with Hermes

JobQuest is designed to work within the Hermes Agent environment. If Hermes is already installed, you can get started by cloning the repository and asking Hermes to help configure the project for your needs.

1. Install and configure [Hermes Agent](https://hermesagent.com/docs/getting-started/installation) following its installation instructions.
2. Clone the JobQuest repository and enter the project directory:

   ```bash
   git clone https://github.com/pranavmadhahar/JobQuest.git
   cd JobQuest
   ```

3. Start Hermes from the JobQuest project directory:

   ```bash
   hermes
   ```

4. Ask Hermes to inspect the project, guide you through its setup requirements, initialize your local configuration and personalize JobQuest according to your career goals, experience, preferences and requirements.

#### Personalization and configuration

JobQuest uses two principal configuration files:

- **`candidate.yaml`** — describes the candidate's background, education, employment history, experience, skills and other relevant evidence.
- **`preferences.yaml`** — defines career goals, target roles, preferred locations, search preferences, matching requirements and other personalization settings.

Example configurations are provided under `config/examples/`. Hermes can help prepare the local configuration files and guide you through their customization.

**Resume access is required.** The canonical source is a local, gitignored resume file at `data/resume/current_resume.docx` (or another path configured in `candidate.resume.path`). `data/resume/example.resume.txt` is a generic public placeholder; it is not the actual resume. The actual resume must remain local and private. Google Drive/Docs remains an opt-in legacy path for existing configurations and still needs the shared Google Workspace authorization; it is not the canonical JobQuest Resume Intelligence source. The YAML may contain additional context and preferences; it does not replace the resume. See the Configuration section for the exact precedence and supported formats.

#### External services and credentials

Normal operational use requires PostgreSQL. External integrations require their own configuration and credentials, depending on the capabilities you intend to activate:

- **Job discovery:** Jooble requires an API key. Naukri and Indeed use an Apify API token. Adzuna credentials are supported, but Adzuna is not wired or enabled by default.
- **Local resume (canonical):** Place the user's own resume at `data/resume/current_resume.docx` or another configured path. `data/resume/example.resume.txt` is a generic public placeholder, not the actual resume. The directory should be mode 700 and the file mode 600. `/data/resume/` is not fully ignored: `.gitignore` excludes `data/resume/*` except the tracked generic example.
- **Google Drive/Docs (legacy/optional):** Requires a Google Cloud project, the Drive/Docs APIs enabled, and the shared Google OAuth credentials/authorization. Use it only for existing configurations that still retrieve the resume from Drive/Docs; local is the canonical source.
- **Google Sheets:** Requires a Google Cloud project, the Google Sheets API enabled, and project-owned Google OAuth credentials and authorization.
- **Gmail:** Optional and disabled by default. It requires a separate project-owned Gmail OAuth configuration and authorization. Email delivery is explicitly requested and never runs automatically.

Keep API keys, OAuth credentials, tokens, database passwords and other secrets in the private local `.env` file or designated protected files. Never commit them to the repository or share them in chat.

**Model selection and cost:** Hermes controls model selection. JobQuest does not select, configure or guarantee a model, and it does not guarantee free-tier or free usage. The default configuration avoids chargeable Apify Actor execution because `allow_apify_execution` defaults to false, but external service pricing and account limits may vary. Review provider pricing and usage policies before enabling optional services or authorizing chargeable operations. Do not authorize paid Apify Actor execution or other chargeable services without reviewing the associated costs.

See the [Installation and Configuration](#installation-and-configuration), [Google Workspace Credentials](docs/jobquest-google-workspace-credentials.md) and [Gmail API and Workflow](docs/jobquest-v1-gmail-api.md) documentation for detailed setup instructions.

Hermes can guide you through the setup process, explain configuration choices and help prepare the project for use. Review and approve configuration changes and external integrations before activating them.

#### Startup pre-run inspection

Before starting work that depends on an integration, do a short manual, read-only check:

- List the integrations the planned workflow needs (PostgreSQL, the job source(s), Sheets, Gmail only when sending, Resume Intelligence only when requested) and confirm each is configured for that workflow.
- For each credential, confirm the file exists, is readable only by the intended user (typically mode 0600), is bound to the configured OAuth client, and carries the scopes the integration requires. Sheets uses its project-owned token (`config/local/google-token.json` or the configured `JOBQUEST_GOOGLE_TOKEN_FILE`) with the Sheets-only scope. JobQuest Gmail uses its separate project-owned Gmail token and scopes. Do not substitute the Hermes global Google Workspace token for either.
- Allow the existing integration to refresh an expired access token through its stored refresh token. Do not edit tokens manually or initiate OAuth consent. If refresh or connectivity fails, stop and report that re-authorisation is required.
- Verify actual connectivity with a read-only check before starting dependent work (for Sheets, verify the configured workbook/headers; for Gmail, check authorization/read access without sending). A failed check is a stop condition, not a reason to fall back to another credential.
- Gmail checks must never send test emails. Actual report sending remains explicit, approval-gated, and subject to the existing enabled/per-run authorization and recipient/content controls.
- Check local resume availability only when Resume Intelligence is requested; the canonical local DOCX and its private directory permissions are the only resume prerequisites for that capability. Other workflows do not need the resume.
- Keep the inspection read-only; do not start discovery, assessment, or any write until the relevant integration check passes.

For manual installation, database setup, configuration details and verification procedures, see the sections below.

## Contents

- [First-time setup](#first-time-setup)
- [What JobQuest Does](#what-jobquest-does)
- [Architecture](#architecture)
- [Technology](#technology)
- [API Integrations and Extensibility](#api-integrations-and-extensibility)
- [Hermes operation](#hermes-operation)
- [Installation and Configuration](#installation-and-configuration)
- [Configuration](#configuration)
- [Usage](#usage)
- [Reporting and Gmail](#reporting-and-gmail)
- [Project Status and Limitations](#project-status-and-limitations)
- [Verification and source of truth](#verification-and-source-of-truth)
- [Safety and Candidate Control](#safety-and-candidate-control)
- [Documentation](#documentation)

## What JobQuest Does

**Primary capabilities:** Job Discovery and Resume Intelligence.

**Supporting capabilities:** Employer Intelligence and Career Decision Support, invoked when useful and not required stages of every normal run.

- **Personalized Job Discovery** — searches configured job sources using the candidate's experience, career goals, requirements and preferences to identify relevant opportunities. This is a primary capability.
- **Contextual Fit Assessment** — evaluates experience, responsibilities, qualifications, transferable capabilities and evidence of flexibility against the actual expectations of each role. This is the assessment stage that supports Job Discovery.
- **Resume Intelligence** — turns the actual resume, candidate profile and relevant research into evidence-based career insights and ATS compatibility guidance. This is a primary capability, but it is explicitly invoked and never automatic.
- **Employer Intelligence** — gathers relevant, evidence-based information about prospective employers, their work environments and role expectations. This is a supporting capability, not a required stage of every normal run.
- **Career Decision Support** — connects job assessments and employer research with the candidate's career priorities, helping identify opportunities, potential concerns and areas for further development. This is a supporting capability, invoked separately when useful and not a required stage of every normal run.
- **Consolidated Reporting and Tracking** — generates structured, comprehensive reports that bring together discovered opportunities, contextual fit assessments, employer intelligence, candidate-relevant insights and follow-up information in one place, with Google Sheets serving as the central tracking and reporting interface.
- **On-demand Gmail Reporting** — supports explicitly requested email delivery, subject to configuration and authorization.

*JobQuest does not submit applications, contact recruiters or employers, make hiring decisions, or autonomously modify a candidate's resume or profile. The candidate retains control over career decisions and external actions.*

### Resume Intelligence

Resume Intelligence turns a candidate's resume, experience and JobQuest research into actionable career insights. It combines the actual resume and structured candidate profile with relevant job descriptions, employer intelligence and current market evidence to reveal how the candidate's experience aligns with their chosen career field.

Its analysis focuses on four areas:

1. **Underrepresented Experience:** Uncover genuine skills, achievements and responsibilities that the resume fails to communicate effectively.
2. **Evidence Requiring Confirmation:** Identify missing, unclear or unverified information worth clarifying with the candidate.
3. **Transferable Strengths:** Reveal evidence-backed capabilities and adjacent specialisations that could open relevant career opportunities.
4. **Genuine Development Gaps:** Distinguish actual capability gaps from missing information or differences in terminology.

**ATS Compatibility** is assessed across all four areas, examining terminology alignment, achievement clarity, resume structure and formatting risks where the input permits. Recommendations remain evidence-based, without invented keywords, unsupported claims or misleading ATS scores.

The result is practical, evidence-backed guidance with clear reasoning and uncertainty. Resume Intelligence reuses existing JobQuest research and can incorporate additional focused market or employer research when requested.

It is a primary capability, but it is explicitly invoked, never automatic, and advisory: candidates retain control of all resume and profile changes. Resume content is required for resume evidence; structured profile data is supplementary and is never represented as resume evidence. If resume access is unavailable, that is reported as a limitation rather than filled with profile-only claims. Deeper market or employer research is an optional internal extension that requires a validated Hermes-produced brief; Level 1 remains available without it.

## Architecture

JobQuest is built around a clear separation of responsibilities between the Hermes agent environment and the JobQuest application.

| Component | Responsibility |
|---|---|
| **Hermes Agent** | AI runtime, model selection, agent execution, tool orchestration and supported integrations. |
| **JobQuest** | Career-specific workflows, job discovery, assessment logic, domain rules, persistence, reporting and validation. |
| **External services** | Configured job sources, PostgreSQL, Google Sheets and on-demand Gmail integration. |

Hermes owns the AI runtime and the selection of the configured model. JobQuest uses Hermes-supported invocation mechanisms rather than maintaining its own provider-specific model adapter or duplicating provider credentials and model configuration.

This keeps JobQuest focused on its career-intelligence responsibilities while allowing the underlying AI runtime to remain configurable through Hermes.

## Technology

The project uses:

- **Python** for application logic and workflow implementation.
- **Hermes Agent** for the AI runtime and agent orchestration, including model selection.
- **PostgreSQL** as the required operational persistence layer (PostgreSQL 17 is the supported/target version).
- **Google Sheets** for opportunity tracking and reporting.
- **Gmail** for explicitly requested email reporting.
- **Configured discovery providers**, including Jooble and Apify-backed job sources, subject to configuration and availability.
- **uv** for Python environment and dependency management.

JSON-backed storage is available for isolated offline and test workflows; it is not a replacement for PostgreSQL in normal operational use.

## API Integrations and Extensibility

JobQuest integrates multiple job sources through a modular adapter architecture. See the Supported Integrations table and rate-limit/execution safeguards under Configuration > Provider credentials and planner. New job sources can be added through the existing adapter contract; see `docs/source-adapter-contracts.md` for the implementation contract and adapter requirements.

## Hermes operation

JobQuest is used through the Hermes plugin and project skill, not by installing a separate runtime or duplicating the skill.

### Plugin and skill registration

The plugin manifest is `plugins/hermes/plugin.yaml`, registration code is `plugins/hermes/__init__.py`, and tool implementations are in `plugins/hermes/tools.py`. Check discovery and registration before changing anything:

```bash
hermes plugins doctor jobquest
hermes plugins list
```

Enable the plugin if your Hermes setup does not already have it:

```bash
hermes plugins enable jobquest
```

The project workflow manual is `.agents/skills/jobquest/SKILL.md`, with references under `.agents/skills/jobquest/references/`. Hermes loads project skills from the repository when working in the JobQuest project. If a new session does not load the project skill, trust the project root and verify the skill list/instructions in a fresh session:

```bash
hermes skills trust
```

Do not duplicate or fork the skill manually; use the repository copy and keep reference hashes consistent.

### Available JobQuest tools

The plugin exposes twelve tools across four capability groups:

| Capability group | Tools | Purpose |
|---|---|---|
| Job discovery | `jobquest_search`, `jobquest_resume`, `jobquest_expand` | Initial planning/execution, collecting eligible existing Apify runs, and adaptive expansion from saved state. |
| Resume Intelligence | `jobquest_prepare_resume`, `jobquest_submit_resume` | Prepare deterministic context and persist a Hermes-generated RI result with idempotency; neither calls a model. |
| Assessment | `jobquest_prepare_assessment`, `jobquest_submit_assessment`, `jobquest_submit_continuation_assessment`, `jobquest_assessment_status`, `jobquest_protect_historical_assessments`, `jobquest_finalize_assessment` | Prepare/persist assessments and continuation revisions, read status, protect historical assessments, and run the completion gate. |
| Database | `jobquest_database_health` | Read-only PostgreSQL connectivity/schema identity; never accepts or returns DSNs, passwords, or credential paths. |

The full inventory and operational details are in the [Hermes JobQuest Skill](.agents/skills/jobquest/SKILL.md). JobQuest does not invoke an LLM, proxy, or broker in these workflows; Hermes supplies all assessment reasoning and completions, while JobQuest validates and persists results, applies the one-correction bound, and records attempts in PostgreSQL.

Apify execution and collection are independent: `allow_apify_execution` defaults to `false`, so new Actor runs require explicit authorization; `allow_apify_collection` defaults to `true`, so collecting existing/running runs does not start a new run. The shared daily execution quota remains in force.

A complete prepare → L2 → preliminary → final submission is exercised against disposable PostgreSQL, including current-row supersession, ledger persistence, invalid-output correction, replay/idempotency, and advisory-lock behavior. The full offline suite passes with and without `HERMES_HOME`; see the [Final 20-Point Closure Reference](reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md) for the evidence matrix and remaining limits.

The Hermes plugin is packaged in the wheel and supports Git repository/subdirectory installation. For installed copies outside the checkout, set `JOBQUEST_PLUGIN_ROOT` to the repository root. The final closure reference records the plugin installation and tool-registration verification status.

The obsolete broker plugin and standalone-runner LLM/proxy execution path have been retired; use the single Hermes plugin and its prepare/submit tools described above.

## Installation and Configuration

JobQuest requires a configured Hermes Agent for normal use (JobQuest does not install Hermes), Python 3.14 or newer, and uv for dependency management. It is intended to run within a configured Hermes environment. PostgreSQL 17 is the supported/target version for operational use; JSON-backed storage is available only for isolated offline/test workflows and is not a replacement for PostgreSQL in normal operation. The connection/health code reports the server version rather than explicitly rejecting a non-17 server, so verify the actual server version separately when the target is not 17.

### Offline verification (no PostgreSQL or credentials)

From the project root:

```bash
uv sync --locked
uv run --locked pytest -q
```

`uv sync` installs the application and dependencies; it does not start PostgreSQL or require credentials. The offline suite is JSON-backed and uses synthetic fixtures/fakes; it makes no live provider, LLM, URL, research, Sheets, or Gmail calls and does not need a PostgreSQL server. Do not run `scripts.migrate --check` in this section; that is an operational check.

### Operational PostgreSQL verification (requires PostgreSQL 17 and the application role)

These checks require a PostgreSQL 17 server, the least-privilege `jobquest` role/database, and the connection settings below. They are not installation smoke tests and do not require a full live pipeline. They do not enable Gmail; Gmail remains disabled by default and is used only when explicitly requested.

#### Provision the role and database

As a PostgreSQL administrator, inspect whether the objects already exist. Create them only if absent; do not overwrite or reuse an existing production role/database.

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

Check first with `psql` as an administrator, for example `\du jobquest` and `\l jobquest`, or query `pg_roles`/`pg_database`. The locale values must be available on the server; `en_US.UTF-8` is only an example. Set the role password interactively (`\password jobquest`) rather than putting it in shell history. The application role must not be a superuser or have creation/bypass privileges.

#### Configure connection settings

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

`JOBQUEST_DATABASE_URL` is also supported and takes precedence when set. Keep the pgpass file mode `0600`, owned by the operator, and outside the repository. Do not commit passwords or pgpass contents. The migration runner does not load `.env` automatically; export the protected settings or pass them in the environment before running the migration commands.

#### Apply migrations

From the project root, after exporting the database settings:

```bash
uv run --locked python -m scripts.migrate --check
uv run --locked python -m scripts.migrate --dry-run
```

Apply pending migrations only after a backup and the required approval:

```bash
uv run --locked python -m scripts.migrate
```

The migration workflow is forward-only for normal operations: `0002`–`0010` have no down files, `0001` has a non-routine down that drops the schema objects, and `--downgrade` is destructive, requires `--confirm-destructive-downgrade`, applies one version at a time, needs a matching `<version>_down.sql`, and is unavailable for `0002`–`0010`. Do not use it for normal operations; prefer forward fixes or an approved restore. Each migration runs in one transaction, and a failed migration rolls back its SQL and `schema_migrations` record. Migration processes do not take the advisory lock; the pipeline runner takes one when it owns the PostgreSQL connection. Never run two migration processes concurrently. `--check` verifies applied versions and SHA-256 checksums and reports missing, changed or extra versions; `--dry-run` only prints pending work. After applying, rerun `--check` and inspect `schema_migrations` history/checksums; a clean `--check` must report `migration check: OK` and exit 0 when the schema is current. Migration/schema verification is not a full live pipeline validation. Run migrations one process at a time; if a controlled rollout requires a temporary, version-scoped migration directory outside the repository, retain it on failure for diagnosis and follow the approved recovery process.

Back up the target database before any migration or recovery (for example `pg_dump -Fc -d "$JOBQUEST_DB_NAME" -f jobquest-pre-migration.dump`), and test a restore into a disposable database with `pg_restore` and a fresh `migrate --check`, not over production. Include role/global objects if the recovery plan requires them, and follow an approved restore procedure. SETUP.md documents the detailed migration, checksum and recovery procedures.

#### Connectivity check

After migrations are applied, run this read-only check from the project root. It uses the application role from `JOBQUEST_DB_*` or `JOBQUEST_DATABASE_URL` and `PGPASSFILE`; it does not use an administrator connection or `SET ROLE`.

```bash
uv run --locked python - <<'PY'
from scripts.jobquest_db import assert_schema_version, close, connect, health_check

connection = connect()
try:
    schema_version = assert_schema_version(connection)
    result = health_check(connection)
    print({"schema_version": schema_version, **result})
finally:
    close(connection)
PY
```

Expected when the target database is current: a successful JSON object with `ok: true`, the authenticated `user`, `database`, `server_version`, `schema_migrations: true`, and `schema_version: "0010"`. A target below the repository head needs approved migrations through `0010` before it is treated as current. This is a read-only connectivity/schema check; it does not exercise repository/ledger writes or a full pipeline. It uses the application role from `JOBQUEST_DB_*` or `JOBQUEST_DATABASE_URL` and `PGPASSFILE`; do not use an administrator connection or `SET ROLE` as a substitute. If `assert_schema_version` fails, apply the approved migrations before treating the installation as operational.

Current schema/persistence architecture: PostgreSQL is authoritative for operational persistence. `run_pipeline` builds a shared `PostgresOpportunityRepository`, `PostgresRunCheckpointRepository` and `PostgresLLMCallLedger` with one owned connection. Migration `0004` adds per-attempt ledger columns and `DEFERRED`/`INVALID_OUTPUT` recovery states; migrations `0005`–`0009` add assessment work items/results, L2 DEFER evidence/L1 review columns, scope/provenance/identity reconciliation, the append-only run completion ledger, and append-only assessment scope revisions. Migration `0010` adds append-only Resume Intelligence result persistence and readback. Missing database configuration fails closed; JSON/in-memory repositories are rejected in PostgreSQL mode. JSON repositories and `JsonLLMCallLedger` remain explicit offline/test mode under `JOBQUEST_PERSISTENCE=json` and a stable `JOBQUEST_DATA_DIR`.

Configuration examples are provided in [`config/examples/`](config/examples/). Operational credentials and candidate-specific information belong in local configuration and environment files, not in the repository. For provider and Google Workspace authorization details, consult the documentation listed below.

## Configuration

### Candidate, preferences and local resume

Initialize private local configuration from the examples:

```bash
mkdir -p config/local
cp config/examples/candidate.example.yaml config/local/candidate.yaml
cp config/examples/preferences.example.yaml config/local/preferences.yaml
```

Both files are YAML mappings with `schema_version: 1`. `config/local/` is private and ignored by Git; do not commit candidate data, preferences, tokens or pgpass files. The examples are templates, not operational configurations.

For a local resume, set `candidate.resume.provider` to `local` (or `file`/`filesystem`). The canonical JobQuest Resume Intelligence source is `data/resume/current_resume.docx` (or another configured local path). `data/resume/example.resume.txt` is a generic public placeholder, not the actual resume. Place a local resume in a private `data/resume/` directory (mode 700; file mode 600). `/data/resume/` is not fully ignored: `.gitignore` excludes `data/resume/*` except the tracked generic example `data/resume/example.resume.txt`. The directory itself is not ignored; the placeholder is tracked.

The loader resolves the resume in this precedence order:

1. Non-empty `candidate.resume.text` wins first and is used as embedded profile text.
2. `candidate.resume.path` when non-empty.
3. Legacy `candidate.resume.file_path` when `path` is absent or empty.
4. `candidate.resume.file_id` as a local-path fallback when neither path is supplied. For a local provider, `file_id` is treated as a local path, not a Drive/Docs ID.

Supported formats are `.txt`, `.text`, `.md`, `.docx`, and text-based `.pdf`. Relative `path` and `file_path` values resolve against the JobQuest project root; relative `file_id` paths resolve against the project root; absolute paths are used as-is. The local DOCX is the canonical source and requires no Google OAuth. Google Drive/Docs remains an opt-in legacy source and requires the shared Google Workspace authorization.

Missing or unsupported files, scanned/image-only PDFs requiring OCR, and unavailable credentials fail closed. The project-owned Sheets token does not request Drive/Docs scopes, and the Google Gmail token is not used for Drive. Structured profile data is supplementary and is never represented as resume evidence.

### Provider credentials and planner

Provider credentials are environment-only. Never put them in a JSON request payload, documentation, Git, or logs. `.env.example` is a reference; the real `.env` is private.

**Supported Integrations:**

| Provider | Integration | Credential environment variable(s) | Notes |
|---|---|---|---|
| Jooble | Direct REST search API; one query and one location per request; pagination via page tokens. | `JOOBLE_API_KEY` | Synchronous. |
| Adzuna | Direct REST search API; one query and one location per request; pagination/continuation. | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Supported, but not wired or enabled by default; not live-verified. |
| Naukri | Apify Actor execution; multiple terms/locations where the Actor supports them. | `APIFY_API_TOKEN` (shared) | Asynchronous; new Actor execution requires explicit authorization. |
| Indeed | Apify Actor execution; multiple queries; single location per request. | `APIFY_API_TOKEN` (shared) | Asynchronous; new Actor execution requires explicit authorization. |

`allow_apify_execution` defaults to `false`; new Actor runs require explicit authorization. `allow_apify_collection` defaults to `true`; collecting existing/running runs does not start a new run or consume an additional execution slot. These permissions are independent; the shared daily execution quota remains in force. Provider quota/rate limits and paid or chargeable options are provider-controlled; trial or validation allowances are not permanent entitlements. The shared daily Apify execution quota is separate from the monthly compute allowance, which is a provider limit, not a JobQuest entitlement. Do not purchase capacity, enable paid proxies or upgrade a service without approval.

Indeed: maximum 10 queries per task, one location, and up to 50 results per search term. Naukri: `maxPages` defaults to 5 and is capped at 50. Apify: both Actor integrations use Apify Proxy; JobQuest enforces a local limit of one Actor run per day, which is not an Apify account quota or free-tier guarantee.

The active adaptive planner is derived from `config/local/preferences.yaml` by `scripts/planner_config_adapter.py`. `config/examples/search-planner.json` is a schema/reference example, not the active candidate configuration. Wired provider adapters determine source availability and capabilities, including query and location limits; all wired sources are enabled by the adapter. Preferences control role families, search terms, locations and matching policy. A source may be enabled but unavailable if credentials or prerequisites are missing; report that as a blocked/unavailable limitation, not a successful search. Adzuna is supported but not wired or enabled by default and is not live-verified. See `docs/cli-contract.md` and `docs/source-adapter-contracts.md`.

### Environment and secrets

`JOBQUEST_DB_*`, `JOBQUEST_DATABASE_URL`, `PGPASSFILE`, provider credentials and Google OAuth values are environment/secret inputs. `.env` is private and ignored; never commit it or print its contents. The JSON CLI/plugin loads `.env` itself. The operational runner and migration runner do not load `.env` automatically; export or pass the protected settings before running them. Keep tokens and pgpass files outside the repository with mode `0600` and use a protected secret manager if required.

## Usage

JobQuest is exposed through its Hermes plugin and is intended to be used on demand.

The normal workflow is:

1. Request a job search using the configured candidate profile and preferences.
2. Discover opportunities from the configured sources.
3. Assess relevant opportunities against the candidate's evidence and role expectations.
4. Gather employer information where it materially supports an assessment.
5. Review the resulting findings and reports.
6. Track opportunities through the configured reporting workflow.
7. Request Gmail delivery explicitly when required and enabled.
8. When useful, use Career Decision Support to connect findings to your next focus.

JobQuest does not run as a continuous background job-search service. External reporting actions remain subject to their configuration, permissions and safeguards.

**Primary and supporting capabilities:** Job Discovery and Resume Intelligence are primary. Employer Intelligence and Career Decision Support are supporting, invoked when useful and not required stages of every normal run. Resume Intelligence is primary but explicitly invoked, never automatic.

**Invocation boundaries:**

- Employer Intelligence is integrated into the assessment/enrichment workflow. There is no separate Employer Intelligence CLI; employer research is persisted through the JSON `employer_intelligence.persist` operation and used by the assessment/runner workflow.
- Career Decision Support is a supporting capability, invoked separately when useful. It is implemented as a read-only `career_decision_support.report` JSON CLI operation; it does not write database records, rerun discovery/L1/L2, rebuild Employer Intelligence, or change assessment outcomes.
- There is no separate Gmail send CLI. Gmail delivery is requested through the runner's per-run authorization and artifact path, not a separate send command.
- Resume Intelligence uses the `jobquest_prepare_resume` and `jobquest_submit_resume` plugin tools through Hermes; the standalone Python CLI is internal/orchestration/testing, not a normal user command.

### Operational detail

#### Discovery

The adaptive search planner turns candidate/preferences and the search-policy configuration into source-specific tasks. `scripts/adaptive_search_planner.py` is the authoritative planning implementation; it creates tasks but does not execute external searches. After execution, observations decide whether to expand coverage, try alternative terms, continue pagination or stop. Coverage is distinct from execution status: a completed task that returned no results is not evidence of adequate coverage. A source that is unavailable, unauthorized, quota-limited or not implemented is blocked/preserved and reported as a limitation. The full operational run uses the standalone runner with raw listings and explicit candidate/preferences/manifest/config/evidence.

#### Assessment

Evaluation uses the candidate's full profile evidence against explicit and inferred job requirements. It distinguishes mandatory, preferred and desirable requirements, assesses equivalent experience and transferable skills, considers career gaps in context, explains skill gaps and discloses uncertainty. A recommendation is decision support, not an application decision; a failed, pending or invalid evaluation is `Not Evaluated`/`Blocked`, not a completed `Defer`/`Retain`. Final ranking is deterministic from persisted final assessments. Final work requires the mandatory research/verification evidence defined by policy; optional omissions are recorded as limitations.

L1 is validation, not a terminal exclusion: a matched hard rule is evidence for L2, not a decision. L2 contextual screening then decides `RETAIN`/`EXCLUDE`/`DEFER`/`NOT_EVALUATED`; only `RETAIN` proceeds to detailed preliminary/final evaluation. Canonical outcomes are `SUITABLE`, `NOT_SUITABLE` (with rule/evidence), and `INSUFFICIENT_INFORMATION` (with missing information and its significance); pending, failed, blocked and unresolved states remain distinct. Finalization is the only authorized completion path, and a run cannot be `Completed` while unresolved assessment work remains.

D1 and D2 are resolved. Current status includes unresolved provisional identities and `identity_reconciliation:<id>` required submission IDs; missing company is assessable when title/URL/identity are resolvable, while missing identity remains unresolved and missing title/malformed input remains invalid. See [Assessment completion and operations](docs/assessment-completion-and-operations.md) for the complete invariant, recovery, dimensions and limitations.

#### Employer research

Employer Intelligence is a supporting capability, not a required stage of every normal run. Employer research is focused and proportionate. It is triggered when employer information or potential flexibility could materially affect an assessment. It prefers official employer sources and career pages, records supporting URLs, distinguishes the actual hiring company from an agency, job board or listing platform, and records sources, evidence and uncertainty. It does not routinely investigate broad employee reviews, unrelated business developments, general corporate strategy or speculative workplace culture. Employer flexibility evidence is assessed separately from candidate capability; the system does not infer that an employer accepts alternative experience without supporting evidence. There is no separate Employer Intelligence CLI; use the assessment/enrichment workflow or the JSON `employer_intelligence.persist` operation. Live fetch/provider behavior remains a live-verification gap.

#### Tracking and reporting

The pipeline produces decisions, evaluations, tracker rows, coverage counts and a Run History record. A clean Sheets synchronization is not workflow completion: `cmd_sync` writes `Completed`/`OK` only when the run record explicitly records workflow completeness; otherwise it writes `Partial`/`PARTIAL` with a note. Run History is a synchronization report, not a full workflow report. Normal runs use the configured spreadsheet and never create a replacement. See Reporting and Gmail for schemas, token separation, dry-run behavior and Gmail safeguards.

#### Resume Intelligence

Resume Intelligence is a primary capability, but it is one explicitly invoked, user-facing capability, not a routine part of a job-search, evaluation or reporting session. Its default Level 1 evidence base is the shared resume loader plus candidate/preferences, actual resume content, evaluated opportunities/job descriptions, available employer research and existing assessments. It produces an evidence-based analysis with ATS compatibility guidance and does not modify the resume or profile. Deeper market/employer research is an optional internal Level 2 extension that requires a validated Hermes-produced brief; it preserves Level 1 findings and provenance, does not modify the resume, and is never automatic. If resume access is unavailable, that is reported as a limitation and profile-only data is never substituted for resume evidence. The Python CLI's `--level` and `--research-json` are internal orchestration/testing controls, not user-facing options; live research/fetch and live Google Drive retrieval remain live-verification gaps.

#### Career Decision Support

Career Decision Support is a supporting capability, invoked separately when useful; it is not a required stage of every normal run. It connects the other capabilities. It helps the candidate understand where their experience is relevant, identify market-facing resume and skill gaps, decide which opportunities deserve attention, connect employer research with role suitability, and make informed decisions about where to focus. It does not independently provide every form of career coaching or training; it supports the candidate's own judgment and keeps consequential decisions with the candidate. It is not a substitute for professional, legal, financial or career-development advice.

Career Decision Support is implemented as a read-only `career_decision_support.report` JSON CLI operation. It assembles persisted candidate, assessment, opportunity and Employer Intelligence evidence for an existing run; it does not write database records, rerun discovery/L1/L2, rebuild Employer Intelligence, or change assessment outcomes. When all scoped assessments are `INSUFFICIENT_INFORMATION`, the report records that as an information-deficit/non-rejection outcome and makes no ranking, suitability score or application recommendation. It may optionally write a Markdown report when `write_report` is true.

## Reporting and Gmail

Reporting through Google Sheets is REQUIRED for full operational readiness. The standalone runner uses `reporting.sheets_config` to supply the Sheets configuration and `reporting.sheets_enabled` to control enablement; setting it to `false` disables Sheets. Without a Sheets configuration, Sheets is disabled by default for that runner. That isolated/test mode is not full operational readiness. A clean Sheets sync is not workflow completion. Gmail is a separate, explicitly enabled capability that runs only when requested by the user through an on-demand action; it is never automatic or background-driven.

### Google Sheets

The external tracker is the Google Sheets workbook `JobQuest Tracker` with `Tracker` and `Run History` worksheets. Production remains base 22-column Tracker / 20-column Run History. The implementation also supports additive v2 32/24 schemas for new or explicitly approved workbooks; do not migrate production to v2 without approval. Normal runs use the configured spreadsheet and never create a replacement; `create` is an explicit initialization/test path requiring confirmation.

The standalone runner accepts `reporting.sheets_config` to supply the Sheets configuration file and `reporting.sheets_enabled` to control enablement. Without `sheets_config`, Sheets is disabled by default; setting `sheets_enabled: false` explicitly disables it, even when a configuration file is supplied. That reduced/isolated mode is not full operational readiness. `google_sheets.enabled` is not a valid runner reporting field; the nested `google_sheets` object belongs to the Sheets configuration file.

Sheets uses project-owned Google OAuth credentials, not the global Hermes token. The token is project-local (`config/local/google-token.json` by default, mode `0600`, without the client secret) and uses the Sheets-only scope; Gmail/Drive/Docs scopes are not requested by the Sheets implementation. It is separate from any Gmail token; Gmail has its own project-owned client/token and no fallback to Sheets or global credentials. Manual authorization uses a Web OAuth client with `http://localhost:1` and the callback-code flow; see the Google Workspace document.

Sheets writes are append/update operations that preserve `Date Discovered`, `Application Status`, `Notes`, protected fields, and original URLs/verification status where required. Ambiguous matches are not merged; URL discrepancies are preserved and reported. `--dry-run` performs no Sheets writes; it still requires valid input JSON and is not a substitute for a controlled live sync. A clean sync is not completion: Run History records synchronization, not every task/research/verification/provider detail, and `Completed` means the sync was clean, not that the full workflow succeeded.

The optional Gmail attachment is generated from pipeline v2 32-column input rows and projected into the base 22-column Tracker schema. It is not a separate email schema; v2 assessment fields remain pipeline-internal and are omitted from the attachment. Every row must be URL-verified with a direct posting URL. The attachment is named `JobQuest_Report_<run_id>.xlsx`. Attachment creation is implemented; live attachment delivery is not verified and must not be claimed.

### Excel

Excel is **OPTIONAL, ON DEMAND**. Workbook generation is not a prerequisite for PostgreSQL or Google Sheets persistence and must not be a mandatory stage of every normal run. If Excel generation fails or is not requested, report the limitation; do not block normal workflow completion.

Supported Excel paths are the Gmail attachment workbook built by `scripts/gmail_workbook.py` (base 22-column Tracker, recommended rows only, `JobQuest_Report_<run_id>.xlsx`, generated in memory), an approved prebuilt v2 artifact with Tracker plus Run Summary under `reports/` (regular/non-symlink, ≤25 MiB, hash-matched, with at least one final URL-verified recommendation), and the page-2 D1 repair utility `scripts/page2_gap_mapping_fix.py`, which maps Tracker Key Gaps into AR Missing Information and writes a corrected workbook plus audit. SETUP.md §M documents the page-2 mechanics and recovery. There is no separate generic "export to Excel" CLI. Inspect workbooks/audits before use; regenerate/recover only through supported paths with backups. Excel is not a prerequisite for PostgreSQL or Sheets persistence.

### Gmail

Gmail is disabled by default and must remain explicitly on-demand. It is never automatic, scheduled, background-driven or a routine output of a run. Enabling it requires explicit operator authorization, a project-owned Gmail client/token separate from Sheets/global credentials, and the approved pilot configuration. There is no separate Gmail send CLI; delivery is requested through the runner's per-run authorization and artifact path.

`JOBQUEST_GMAIL_ENABLED` is a global kill switch and must remain false by default. A live send also requires the runner's explicit per-run `gmail_send_authorized: true`, an enabled Gmail state, and all recipient/sender/cap/duplicate/content policies. Per-run authorization is not inferred from a prior send or ledger; omission or false returns denied without a ledger intent or pilot attempt. Dry runs require the global switch but not per-run authorization, and write no ledger or state entries. Artifacts are validated before parsing and attached byte-for-byte, and mandatory read-back must return full attachment metadata before a live send is treated as confirmed; otherwise the run remains `Uncertain`. OAuth uses only the project-owned Gmail client/token and fails closed on client/redirect/token-type/scope mismatch without fallback to Sheets, global Hermes or environment credentials. See the Gmail API document for transport, ledger/caps and read-back/reconciliation.

The Approval 5 safeguards include:

- A configurable approved recipient (`JOBQUEST_GMAIL_APPROVED_RECIPIENT`), a pinned sender identity, and no aliases, CC, BCC or additional recipients. The recipient is required and validated when sending is enabled; missing or invalid values fail closed before a send.
- One report/run; maximum 3 live pilot attempts and 3 confirmed/reconciled reports.
- A denied third attempt consumes the third attempt and exhausts the pilot; a fourth attempt is rejected without sending.
- A confirmed/reconciled report consumes the report count; a dry run consumes neither count.
- Mandatory read-back by send ID/run ID/report hash/message ID before a live send is treated as confirmed; uncertain sends remain `Uncertain` and the run `Partial`, with reconciliation before any retry.
- Content/recipient/sensitivity validation; unexpected or sensitive content does not send without review.
- Gmail status is recorded separately in Run History; a successful Sheets sync is not Gmail success.

If Gmail is enabled but no authorized sender/config/approved recipient is available, the runner fails closed before a pipeline send. Repository defaults contain no Gmail credentials, approved recipient or activation. Local runtime state may still contain prior pilot activity; repository defaults alone do not establish the state of a local installation. See the Gmail API document for transport, ledger/caps and read-back/reconciliation.

## Project Status and Limitations

JobQuest is under active development. Implementation and verification status are maintained separately from this product overview.

Important distinctions:

- PostgreSQL is required for normal operational use. PostgreSQL 17 is the supported/target version; health checks report the server version rather than explicitly rejecting a non-17 server, so verify the actual server version separately.
- Full operational readiness requires PostgreSQL persistence and Google Sheets synchronisation; a standalone runner may omit Sheets for isolated evaluation/test only.
- Offline tests are designed to run without a live PostgreSQL service or external integration credentials. Live provider, database and Google Workspace behaviour must not be assumed verified merely because offline tests pass.
- Gmail is disabled by default and is only used when explicitly requested. It does not run automatically or in the background.
- Resume Intelligence is a primary, explicitly invoked capability with an offline-tested Level 1 evidence base; optional deeper research requires a Hermes-produced brief and is not live-verified. It must not be treated as automatic or as a full live workflow.
- Job discovery and assessment provide decision support, not guarantees of application eligibility, employer flexibility, interview selection or hiring outcomes.
- There is no OCR implementation; scanned/image-only PDFs with no extractable text fail closed.
- There is no separate generic Excel export CLI; Gmail attachment generation and the page-2 repair are the supported Excel paths.
- There is no separate Gmail send CLI and no separate Employer Intelligence CLI; use the runner/assessment/JSON operations.
- The downgrade CLI has an implementation defect (`--downgrade` argument handling) and current schema `0010` has no down migration. Do not use downgrade.
- The historical checkpoint snapshot retains a stale 18/Partial projection; authoritative records and Run History reflect the bounded final run. Do not use the stale checkpoint as current readiness.

### Latest closure evidence

The current operational closure is [Final 20-Point Closure Reference](reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md), which contains the original 20-point status table and latest run evidence.

The final live run `JQ-FINAL-20261225T193026Z` is Completed with ledger and reconciliation `COMPLETE`. It has 20 unique opportunities, 0 preserved/20 newly assessed, 20 terminal assessments (19 detailed FINAL plus 1 L2-only terminal), and all outcomes `INSUFFICIENT_INFORMATION`; no Suitable/Not Suitable classification was produced. Employer Intelligence has 20/20 completed rows, and a read-only Career Decision Support report covers all 20. A dedicated Resume Intelligence execution persisted and PostgreSQL readback was verified. An 8-sheet local workbook was generated/reloaded and validated. A reporting-only repair corrected and read back the final Run History row; no Tracker rewrite, checkpoint update, workflow rerun, Gmail send, or production change was made. The historical checkpoint retains its stale 18/Partial projection; authoritative records and the corrected Run History row reflect the final run. Gmail delivery was not executed and remains disabled by default. The run is one bounded 20-opportunity Jooble page, not comprehensive multi-source/multi-page coverage. The active Gateway's loaded tool set and normal configured database were not revalidated in this closure; production was not contacted.

Completed refers to the bounded workflow, persistence and reconciliation process. It does not mean that suitable job opportunities were identified or that all opportunities received a definitive suitability decision.

Separate Resume Intelligence detail from the 2026-12-25 live reconciliation (`reports/JobQuest_Live_Jooble_P3_20261225/final_reconciliation.md`, tracked): the dedicated Resume Intelligence Level 1 execution covered four current-scope opportunities, with 158 evidence records, 3 recommendations and 7 ATS findings. It was not rerun and does not cover all 20. PostgreSQL readback was verified. This was a separate Resume Intelligence execution and must not be interpreted as Resume Intelligence coverage of the 20-opportunity final run.

The 2026-12-25 closure record and `docs/jobquest-v1-implementation-status.md` are historical/untracked and are not included in this public release. Do not use them as current status.

## Verification and source of truth

The current operational closure is [Final 20-Point Closure Reference](reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md), which contains the original 20-point status table and latest run evidence. The closure report uses the original 20-point roadmap numbering; refer to its point numbers. The 2026-12-25 closure record and `docs/jobquest-v1-implementation-status.md` are historical/untracked and are not part of this public release.

The final-run facts above are recorded in the tracked closure reference. The 2026-12-25 live reconciliation is also tracked at `reports/JobQuest_Live_Jooble_P3_20261225/final_reconciliation.md`; it is the source for the dedicated Resume Intelligence coverage detail described above.

`scripts/` is the authoritative implementation for planning, adapters, evaluation, screening, verification, reporting, persistence, migrations and the runner. The implementation, approved design documents and configuration are the technical sources of truth. If a command or configuration key is not documented here or in the linked references, inspect the code and the relevant reference before using it; do not invent capabilities or credentials.

## Safety and Candidate Control

JobQuest is designed around explicit user control and candidate privacy.

- Treat candidate information, resume/profile data, credentials, tokens, pgpass files and secret file contents as private. Do not expose them in chat, logs, documentation, commits or unrelated services.
- Do not use rehearsal credentials, an administrator connection or `SET ROLE` as a substitute for application authentication. The application role must have only the least privileges required for its work.
- Do not modify migrations, runner code, SQL, credentials, tokens or unrelated configuration without the required approval, backup and review.
- Do not run a full live pipeline or live external actions without explicit operator approval and the required backups/read-only checks.
- Do not send Gmail messages or take other external actions outside the approved recipient, caps, authorization and read-back controls.
- Do not treat incomplete research, an unavailable source, a blocked task, a missing URL or a failed evaluation as a negative result or as comprehensive coverage. Do not infer that an employer accepts alternative experience, that a URL is still accepting applications, or that a clean sync means the full workflow succeeded.
- JobQuest is advisory and does not submit applications, contact recruiters/employers on the candidate's behalf, make hiring decisions, or automatically change a canonical profile or resume. It does not replace professional, legal, financial or career-development advice.
- Any future resume editing or profile modification requires candidate review and explicit approval; do not assume such a capability exists.

**Product boundaries**

JobQuest is a personal, on-demand, local job-search assistant, not a hosted production service, full application-management system or recruiter CRM. It supports one candidate profile per installation and is not a multi-tenant platform.

It does not create external accounts, alter candidate-managed records or profiles, or bypass provider authentication, quotas, rate limits, paid-Actor options or approval gates. Purchasing provider capacity or enabling chargeable services always requires explicit approval.

## Documentation

| Document | Purpose |
|---|---|
| [Setup Guide](SETUP.md) | Complete installation, configuration, verification and first-run guide, including the approval-gated Hermes setup flow and readiness checklist. |
| [V1 Implementation Plan](docs/jobquest-v1-implementation-plan.md) | Product and technical design baseline. |
| [Final 20-Point Closure Reference](reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md) | Final 20-point status matrix, verified evidence and outstanding limitations. |
| [Assessment Completion and Operations](docs/assessment-completion-and-operations.md) | Advanced technical operations reference: invariant, canonical outcomes, L1/L2, finalization gates, recovery, dimensions, and D1/D2. |
| [Runner Documentation](docs/jobquest-v1-runner.md) | Full-pipeline runner interface and execution details. |
| [CLI Contract](docs/cli-contract.md) | CLI operations, configuration and response contracts. |
| [Source Adapter Contracts](docs/source-adapter-contracts.md) | Job-source interfaces and provider behaviour. |
| [Google Workspace Credentials](docs/jobquest-google-workspace-credentials.md) | Google OAuth and Sheets configuration. |
| [Gmail API and Workflow](docs/jobquest-v1-gmail-api.md) | Gmail integration, safeguards and reporting workflow. |
| [Hermes JobQuest Skill](.agents/skills/jobquest/SKILL.md) | Agent workflow and operational guidance. |
| [Hermes JobQuest Skill references](.agents/skills/jobquest/references/) | Detailed configuration, discovery, evaluation, employer research, Resume Intelligence, reporting and safety procedures. |
| [Configuration Examples](config/examples/) | Example candidate, preference and integration configuration. |
| [Implementation scripts](scripts/) | Authoritative implementation for planning, adapters, evaluation, screening, verification, reporting, persistence, migrations and the runner. |

This README provides the product overview, installation and verification entry points, and links to detailed operational procedures; implementation evidence and outstanding limitations remain in the status documents. Historical/untracked closure and status documents are not linked here because they are not part of this public release.

## License

JobQuest is licensed under the [MIT License](LICENSE).
