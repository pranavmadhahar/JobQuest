# JobQuest

**AI-powered Personalized Job Search and Career Intelligence**

JobQuest is an on-demand, AI-assisted personal job consultant and career intelligence assistant designed to adapt to an individual candidate's experience, career goals, requirements and preferences. It goes beyond conventional job search by combining personalized opportunity discovery, contextual experience assessment and employer intelligence to help candidates identify relevant opportunities and make better-informed career decisions.

Its configurable approach allows candidates to tailor how opportunities are discovered, evaluated and presented according to their particular needs. Rather than relying on generic keyword matching or predefined criteria, JobQuest uses contextual assessment to consider the candidate's background alongside the actual expectations and requirements of each role.

JobQuest brings these capabilities together in a controlled workflow, leveraging the AI runtime, model selection and agent orchestration provided by **Hermes**.

Designed for one candidate per installation, JobQuest acts as a personalized career advisory assistant, keeping the candidate in control of career decisions, configuration and external actions.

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

**Resume access is also required.** The candidate's actual resume must be accessible through Google Drive so JobQuest can use it as a complementary evidence source alongside candidate.yaml. The YAML may contain additional context and preferences; it does not replace the resume. Google Drive access and the required authorization must be configured before this capability can be used.

#### External services and credentials

Normal operational use requires PostgreSQL. External integrations require their own configuration and credentials, depending on the capabilities you intend to activate:

- **Job discovery:** Jooble requires an API key. Naukri and Indeed use an Apify API token. Adzuna credentials are supported but its integration is disabled by default.
- **Google Drive (resume access):** Requires a Google Cloud project, the Google Drive API enabled, and project-owned Google OAuth credentials and authorization. The candidate's actual resume must be accessible through Google Drive so JobQuest can use it alongside the candidate configuration as a complementary source of candidate information.
- **Google Sheets:** Requires a Google Cloud project, the Google Sheets API enabled, and project-owned Google OAuth credentials and authorization.
- **Gmail:** Optional and disabled by default. It requires a separate project-owned Gmail OAuth configuration and authorization. Email delivery is explicitly requested and never runs automatically.

Keep API keys, OAuth credentials, tokens, database passwords and other secrets in the private local `.env` file or designated protected files. Never commit them to the repository or share them in chat.

See the [Installation and Configuration](#installation-and-configuration), [Google Workspace Credentials](docs/jobquest-google-workspace-credentials.md) and [Gmail API and Workflow](docs/jobquest-v1-gmail-api.md) documentation for detailed setup instructions.

Hermes can guide you through the setup process, explain configuration choices and help prepare the project for use. Review and approve configuration changes and external integrations before activating them. Do not authorize paid Apify Actor execution or other chargeable services without reviewing the associated costs.

For manual installation, database setup, configuration details and verification procedures, see the sections below.

The current default configuration is designed to avoid chargeable usage: it does not automatically initiate paid Apify Actor runs, and uses the configured free-tier model. However, external service pricing and account limits may vary. Review provider pricing and usage policies before enabling optional services or authorizing chargeable operations.

## Contents

- [What JobQuest Does](#what-jobquest-does)
- [Architecture](#architecture)
- [Technology](#technology)
- [API Integrations and Extensibility](#api-integrations-and-extensibility)
- [AI-Assisted Development and Collaborative Engineering Methodology](#ai-assisted-development-and-collaborative-engineering-methodology)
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

- **Personalized Job Discovery** — searches configured job sources using the candidate's experience, career goals, requirements and preferences to identify relevant opportunities.
- **Contextual Fit Assessment** — evaluates experience, responsibilities, qualifications, transferable capabilities and evidence of flexibility against the actual expectations of each role.
- **Employer Intelligence** — gathers relevant, evidence-based information about prospective employers, their work environments and role expectations.
- **Career Decision Support** — connects job assessments and employer research with the candidate's career priorities, helping identify opportunities, potential concerns and areas for further development.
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

It is explicitly invoked, never automatic, and advisory: candidates retain control of all resume and profile changes. Resume content is required for resume evidence; structured profile data is supplementary and is never represented as resume evidence. If resume access is unavailable, that is reported as a limitation rather than filled with profile-only claims. Deeper market or employer research is an optional internal extension that requires a validated Hermes-produced brief; Level 1 remains available without it.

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
- **Hermes Agent** for the AI runtime and agent orchestration.
- **PostgreSQL** as the required operational persistence layer.
- **Google Sheets** for opportunity tracking and reporting.
- **Gmail** for explicitly requested email reporting.
- **Configured discovery providers**, including Jooble and Apify-backed job sources, subject to configuration and availability.
- **uv** for Python environment and dependency management.

JSON-backed storage is available for isolated offline and test workflows; it is not a replacement for PostgreSQL in normal operational use.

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

The plugin exposes ten tools: the three discovery-focused tools below, the two Resume Intelligence prepare/submit tools, and the five assessment tools (prepare, submit, status, protect historical assessments, and finalize).

- `jobquest_search` — plans and executes an initial discovery cycle, saves execution state/observations, and returns raw listings and summary counts.
- `jobquest_resume` — collects eligible previously started Apify runs; it does not start new runs or create new plans.
- `jobquest_expand` — creates and executes an adaptive expansion plan from saved execution state/observations.
- `jobquest_prepare_assessment` — prepares the complete deterministic assessment context and work items from a full raw batch plus candidate/preferences/manifest; it never calls a model.
- `jobquest_submit_assessment` — validates and persists Hermes-generated L2/preliminary/final submissions with per-opportunity idempotency and the one-correction bound; it returns structured correction requests and never calls a model.
- `jobquest_assessment_status` — read-only durable scope/work-item/canonical-result status, including remaining work and reconciliation.
- `jobquest_protect_historical_assessments` — explicitly protects valid pre-scope terminal assessments by exact assessment ID and reason.
- `jobquest_finalize_assessment` — runs the deterministic completion gate and writes the completion ledger/checkpoint only when all gates and committed-row readbacks pass.

Apify execution and collection are independent: `allow_apify_execution` defaults to `false`, so new Actor runs require explicit authorization; `allow_apify_collection` defaults to `true`, so collecting existing/running runs does not start a new run. The shared daily execution quota remains in force.

The supported Hermes integration lives at `plugins/hermes` and retains the three discovery tools (`jobquest_search`, `jobquest_resume`, `jobquest_expand`) plus the two Resume Intelligence tools and the five assessment tools (`jobquest_prepare_assessment`, `jobquest_submit_assessment`, `jobquest_assessment_status`, `jobquest_protect_historical_assessments`, `jobquest_finalize_assessment`). Hermes supplies all assessment reasoning and completions; JobQuest validates and persists results, applies the one-correction bound, and records attempts in PostgreSQL. JobQuest does not invoke an LLM, proxy, or broker in these workflows.

A complete prepare → L2 → preliminary → final submission is exercised against disposable PostgreSQL, including current-row supersession, ledger persistence, invalid-output correction, replay/idempotency, and advisory-lock behavior. The full offline suite passes with and without `HERMES_HOME`; see `docs/jobquest-v1-implementation-status.md` for the evidence matrix and remaining limits.

The Hermes plugin is packaged in the wheel and supports Git repository/subdirectory installation. The active default Hermes profile has an enabled `jobquest` symlink to this checkout; `hermes plugins list` reports it enabled and doctor registers all 10 tools with `JOBQUEST_PLUGIN_ROOT` set. The running gateway reports one active CLI session, so it was not restarted and loaded-tool state remains unverified. For installed copies outside the checkout, set `JOBQUEST_PLUGIN_ROOT` to the repository root. No live model/provider call, operational discovery, Sheets write or Gmail send was performed.

The obsolete broker plugin and standalone-runner LLM/proxy execution path have been retired; use the single Hermes plugin and its prepare/submit tools described above.

`PostgresOpportunityRepository.resolve_raw_listing` previously passed three extra values to an identity-review INSERT that had five placeholders, producing `psycopg.ProgrammingError: the query has 5 placeholders but 8 parameters were passed` for valid no-URL listings. The statement now supplies the review row, raw listing, first candidate, JSON evidence and creation timestamp in the five parameter positions, while URL-present resolution keeps its existing candidate/alias/source behavior. No listing is discarded or masked; ambiguous no-URL listings remain ambiguous and get an open review, repeated ingest keys reuse the raw/review, and a new ingest with the same conservative key gets its own review rather than a speculative merge. `tests/test_postgres_identity_no_url.py` covers URL-present linking/repeats and URL-absent ambiguity/repeats on PostgreSQL, including duplicate review behavior. The direct PostgreSQL suite and the new no-URL regression pass on disposable migrated databases.

### Hermes-supplied assessment and run recovery

Hermes Agent owns all reasoning, model execution, structured completion generation and corrections. JobQuest's `plugins/hermes` prepare/submit tools build deterministic context, validate Hermes output, persist assessments and ledger attempts, and return coverage/remaining work. The direct runner no longer starts a proxy or selects a model/provider; its handler interface is available only to callers that explicitly inject approved handlers or offline test doubles.

Operational persistence uses PostgreSQL migrations `0001`–`0008`. The repository head is `0008`; production is recorded at `0004` in the status snapshot. Applying `0005`–`0008` is a separate production migration requiring backup, approval, and verification. The disposable PostgreSQL integration suite verifies FINAL-row supersession, correction attempts in the `llm_calls` ledger, duplicate replay/idempotency, run advisory-lock contention/release, and the assessment work-item/reconciliation/protection/completion-ledger paths. The full suite passes `904 passed, 21 skipped, 2 xfailed` with the default active `HERMES_HOME` and an isolated `HERMES_HOME`; PostgreSQL integration tests are skipped without a DSN. The focused Commit 5 suite passes `11 passed, 1 skipped, 2 xfailed`; D1 is a strict xfail and D2 is a non-strict xfail. The full 1,108 submission test is opt-in and was not executed; default validation includes the 30 + 1,108 preparation/protection test and the 30 + 5 workflow/completion test. D1 and D2 remain open and are not fixed.

The active Hermes profile reports the existing JobQuest plugin symlink enabled; doctor registers all 10 tools, but the long-running gateway was not restarted because a restart would interrupt the active session. Google Sheets reauthorization and controlled reads/writes now pass using the existing installed client; the original 30 Tracker/1 Run History rows remain unchanged, with one labeled OAuth test Tracker row and the final C8 Tracker row 34/completed Run History row 6 plus historical partial row 4, yielding 33 Tracker/5 Run History data rows. Gmail live read-only access is verified (profile and labels), with no send. Remaining C8/C9 limits are recorded in `docs/jobquest-v1-implementation-status.md`: the bounded C8 workflow is complete with final evaluation id 3, while full-scope coverage/recovery limitations remain; the active gateway remains stale/unverified and was not restarted. Two live Hermes model calls and one Jooble request were made for bounded C8 validation; no paid Actor or Gmail message was used.

The current architecture/operations guide is [Assessment completion and operations](docs/assessment-completion-and-operations.md); the Commit 6 traceability matrix is [Commit 6 traceability matrix](docs/commit6_traceability_matrix.md).



## API Integrations and Extensibility

JobQuest integrates multiple job sources through a modular adapter architecture.

### Current Integrations

| Provider | Integration | Execution |
|---|---|---|
| Jooble | Direct REST API | Synchronous |
| Adzuna | Direct REST API | Synchronous |
| Naukri | Apify Actor | Asynchronous |
| Indeed | Apify Actor | Asynchronous |

REST adapters manage provider-specific pagination. Apify adapters separate Actor execution from result collection.

### Rate Limits and Execution Safeguards

JobQuest applies provider-specific limits and local safeguards rather than assuming unlimited API access.

- **Indeed:** Maximum 10 queries per task, one location, and up to 50 results per search term.
- **Naukri:** `maxPages` defaults to 5 and is capped at 50.
- **Apify:** Both Actor integrations use Apify Proxy. JobQuest also enforces a local limit of one Actor run per day; this is not an Apify account quota or free-tier guarantee.

Provider limits, JobQuest configuration limits, and local safeguards are distinct. Retry, backoff, and failure handling depend on the individual integration; Apify execution and collection are separate operations, not an automatic polling-and-retry workflow.

### Extending Integrations

New job sources can be added through the existing adapter contract. An integration should expose its capabilities, validate tasks, handle provider-specific authentication and execution, normalize results, and include tests for successful responses, limits, and failures.

See [`docs/source-adapter-contracts.md`](docs/source-adapter-contracts.md) for the implementation contract and adapter requirements.

## AI-Assisted Development and Collaborative Engineering Methodology

JobQuest was conceived, directed and developed through a collaborative AI-assisted engineering approach involving human product ownership, ChatGPT and Hermes Agent.

The project follows an iterative, human-directed methodology. Product decisions, technical planning, repository implementation and independent review are deliberately separated rather than delegated to an autonomous code-generation process.

### Roles and Responsibilities

- **Human — Product Owner and Technical Decision-Maker:** Defines the product vision, requirements and expected behaviour; makes architectural and technical decisions; evaluates trade-offs; authorizes implementation and consequential operations; and retains final responsibility for review and acceptance.
- **ChatGPT — Development Partner and Independent Reviewer:** Assists with product exploration, requirements refinement, architecture, technical planning and implementation instructions. It also critically reviews implementation results, code changes, documentation and test evidence.
- **Hermes Agent — Engineering and Repository Execution:** Inspects the actual repository, implements approved changes, creates and updates code, tests and documentation, performs authorized validation, and reports results and outstanding issues.

### Working Methodology

Development follows an iterative cycle:

1. **Discovery and requirements:** Explore the problem, establish objectives and define expected product behaviour.
2. **Technical planning:** Refine requirements, evaluate architectural options, identify constraints and agree on implementation scope.
3. **Repository inspection:** Hermes examines the existing codebase before implementation.
4. **Implementation:** Hermes executes the agreed work within the approved scope.
5. **Independent review:** ChatGPT examines the implementation, challenges assumptions and identifies technical, architectural or documentation issues.
6. **Refinement and validation:** Hermes addresses review findings and performs authorized tests and validation.
7. **Human acceptance:** Changes and supporting evidence are reviewed before approval and any authorized Git operations.

The cycle is iterative: implementation and validation findings can lead to revised requirements, design decisions and further development.

### Engineering Principles

The methodology emphasizes:

- Human-directed product development and final decision-making.
- Explicit separation of product ownership, technical review and implementation.
- Incremental, scoped changes rather than uncontrolled rewrites.
- Evidence-driven engineering and testable outcomes.
- Independent review and correction of implementation findings.
- Controlled authorization of consequential operations.

AI-assisted implementation is not presented as independent human authorship of every source-code change. The human contribution includes product conception, requirements, architecture decisions, technical direction, agent orchestration, review, testing oversight and acceptance. ChatGPT and Hermes assist with analysis, engineering and implementation.

This approach combines human judgment with AI-assisted development while maintaining accountability, transparency and control.

## Installation and Configuration

JobQuest requires a configured Hermes Agent for normal use (JobQuest does not install Hermes), Python 3.14 or newer, and uv for dependency management. It is intended to run within a configured Hermes environment. PostgreSQL 17 is mandatory for operational use. JSON-backed storage is available only for isolated offline/test workflows and is not a replacement for PostgreSQL in normal operation.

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

The migration workflow is designed to be forward-only for normal operations. `0002` through `0008` have no down files; `0001` has a down file that drops the schema objects and is not a routine rollback. `--downgrade` is destructive, requires `--confirm-destructive-downgrade`, applies one version at a time, and needs a matching `<version>_down.sql`; it is unavailable for `0002`–`0008`. Do not use it for normal operations. Prefer forward fixes or an approved restore. Back up the target database before any migration or recovery operation, test the restore into a disposable database when practical, and follow an approved recovery plan. Migration processes do not take the advisory lock; the pipeline runner takes one when it owns the PostgreSQL connection. Never run two migration processes concurrently. Each migration runs in one transaction, and a failed migration rolls back its SQL and `schema_migrations` record. `--check` verifies applied versions and SHA-256 checksums and reports missing, changed or extra versions; `--dry-run` only prints pending work. After applying, rerun `--check` and inspect `schema_migrations` history/checksums. Verify the target database state rather than assuming it; a clean `--check` must report `migration check: OK` and exit 0 when the schema is current. Migration/schema verification is not a full live pipeline validation.

For controlled one-at-a-time production execution, use a temporary, version-scoped migration directory outside the repository containing only the target `.sql` file (a symlink is sufficient), run the runner against that directory, verify history/checksum, then remove it. Do not edit `migrate.py` or SQL to work around this; retain the temporary directory on failure for diagnosis and follow the approved recovery process.

For a single-database backup, use `pg_dump -Fc` with the protected connection settings (for example `pg_dump -Fc -d "$JOBQUEST_DB_NAME" -f jobquest-pre-migration.dump`). Test a restore into a disposable database with `pg_restore` and a fresh `migrate --check`, not over production. Include role/global objects if the recovery plan requires them, and follow an approved restore procedure.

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

Expected when the target database is current: a successful JSON object with `ok: true`, the authenticated `user`, `database`, `server_version`, `schema_migrations: true`, and `schema_version: "0008"`. The production snapshot recorded in the status document is at `0004`; if the target is at an older approved version, apply the approved migrations through `0008` before treating it as current. This is a read-only connectivity/schema check; it does not exercise repository/ledger writes or a full pipeline. It uses the application role from `JOBQUEST_DB_*` or `JOBQUEST_DATABASE_URL` and `PGPASSFILE`; do not use an administrator connection or `SET ROLE` as a substitute. If `assert_schema_version` fails, apply the approved migrations before treating the installation as operational.

Current schema/persistence architecture: PostgreSQL is authoritative for operational persistence. `run_pipeline` builds a shared `PostgresOpportunityRepository`, `PostgresRunCheckpointRepository` and `PostgresLLMCallLedger` with one owned connection. Migration `0004` adds the per-attempt ledger columns and `DEFERRED`/`INVALID_OUTPUT` recovery states described above; migrations `0005`–`0008` add assessment work items/results, L2 DEFER evidence/L1 review columns, scope/provenance/identity reconciliation, and the append-only run completion ledger. Missing database configuration fails closed; JSON/in-memory repositories are rejected in PostgreSQL mode. JSON repositories and `JsonLLMCallLedger` remain explicit offline/test mode under `JOBQUEST_PERSISTENCE=json` and a stable `JOBQUEST_DATA_DIR`.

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

For a local resume, set `candidate.resume.provider` to `local` (or `file`/`filesystem`). The loader resolves the resume in this precedence order:

1. `candidate.resume.path` when non-empty.
2. Legacy `candidate.resume.file_path` when `path` is absent or empty.
3. `candidate.resume.file_id` as a local-path fallback when neither path is supplied.

These configurations allow candidates to personalize JobQuest's opportunity discovery, contextual assessment and related workflows according to their individual career goals, requirements and preferences.

Supported formats are DOCX, text-based PDF and plain text. Relative `path` and `file_path` values resolve against the process working directory; relative `file_id` paths resolve against the JobQuest project root. Absolute paths are recommended.

For Google Drive/Docs, use the Google Drive/Docs provider with a `file_id`; that retrieval uses the existing Hermes Google Workspace interface, not the project-owned Sheets token. Missing or unsupported files, scanned/image-only PDFs requiring OCR, and unavailable credentials fail closed. Structured profile data is supplementary and is never represented as resume evidence.

### Provider credentials and planner

Provider credentials are environment-only. Never put them in a JSON request payload, documentation, Git, or logs. `.env.example` is a reference; the real `.env` is private.

| Provider | Role | Credential environment variable(s) |
|---|---|---|
| Jooble | Direct REST search API; one query and one location per request; pagination via page tokens. | `JOOBLE_API_KEY` |
| Adzuna | Direct REST search API; one query and one location per request; pagination/continuation. | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |
| Naukri | Apify Actor execution; multiple terms/locations where the Actor supports them. | `APIFY_API_TOKEN` (shared) |
| Indeed | Apify Actor execution; Multiple queries; single location per request. | `APIFY_API_TOKEN` (shared) |

`allow_apify_execution` defaults to `false`; new Actor runs require explicit authorization. `allow_apify_collection` defaults to `true`; collecting existing/running runs does not start a new run or consume an additional execution slot. These permissions are independent; the shared daily execution quota remains in force. Provider quota/rate limits and paid or chargeable options are provider-controlled; trial or validation allowances are not permanent entitlements. The shared daily Apify execution quota is separate from the monthly compute allowance, which is a provider limit, not a JobQuest entitlement. Do not purchase capacity, enable paid proxies or upgrade a service without approval.

The active adaptive planner is derived from `config/local/preferences.yaml` by `scripts/planner_config_adapter.py`. `config/examples/search-planner.json` is a schema/reference example, not the active candidate configuration. Wired provider adapters determine source availability and capabilities, including query and location limits; all wired sources are enabled by the adapter. Preferences control role families, search terms, locations and matching policy. A source may be enabled but unavailable if credentials or prerequisites are missing; report that as a blocked/unavailable limitation, not a successful search. Adzuna is supported but not live-verified. See `docs/cli-contract.md` and `docs/source-adapter-contracts.md`.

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
8. Use Career Decision Support to connect findings to your next focus.

JobQuest does not run as a continuous background job-search service. External reporting actions remain subject to their configuration, permissions and safeguards.

### Operational detail

#### Discovery

The adaptive search planner turns candidate/preferences and the search-policy configuration into source-specific tasks. `scripts/adaptive_search_planner.py` is the authoritative planning implementation; it creates tasks but does not execute external searches. After execution, observations decide whether to expand coverage, try alternative terms, continue pagination or stop. Coverage is distinct from execution status: a completed task that returned no results is not evidence of adequate coverage. A source that is unavailable, unauthorized, quota-limited or not implemented is blocked/preserved and reported as a limitation. The full operational run uses the standalone runner with raw listings and explicit candidate/preferences/manifest/config/evidence.

#### Assessment

Evaluation uses the candidate's full profile evidence against explicit and inferred job requirements. It distinguishes mandatory, preferred and desirable requirements, assesses equivalent experience and transferable skills, considers career gaps in context, explains skill gaps and discloses uncertainty. A recommendation is decision support, not an application decision; a failed, pending or invalid evaluation is `Not Evaluated`/`Blocked`, not a completed `Defer`/`Retain`. Final ranking is deterministic from persisted final assessments. Final work requires the mandatory research/verification evidence defined by policy; optional omissions are recorded as limitations. L1 is validation, not a terminal exclusion: a matched hard rule is evidence for L2, not a decision. L2 contextual screening then decides `RETAIN`/`EXCLUDE`/`DEFER`/`NOT_EVALUATED`; only `RETAIN` proceeds to detailed preliminary/final evaluation. Canonical outcomes are `SUITABLE`, `NOT_SUITABLE` (with rule/evidence), and `INSUFFICIENT_INFORMATION` (with missing information and its significance); pending, failed, blocked and unresolved states remain distinct. Finalization is the only authorized completion path, and a run cannot be `Completed` while unresolved assessment work remains. D1 (remaining count without opportunity ID for an unresolved provisional identity) and D2 (missing-company scope rejection) are open defects. The historical 30 + 1,108 procedure covers 1,138 URL-unique records: 30 protected assessments and 1,108 remaining new assessments. See [Assessment completion and operations](docs/assessment-completion-and-operations.md).

#### Employer research

Employer research is focused and proportionate. It is triggered when employer information or potential flexibility could materially affect an assessment. It prefers official employer sources and career pages, records supporting URLs, distinguishes the actual hiring company from an agency, job board or listing platform, and records sources, evidence and uncertainty. It does not routinely investigate broad employee reviews, unrelated business developments, general corporate strategy or speculative workplace culture. Employer flexibility evidence is assessed separately from candidate capability; the system does not infer that an employer accepts alternative experience without supporting evidence. Live fetch/provider behavior remains a live-verification gap.

#### Tracking and reporting

The pipeline produces decisions, evaluations, tracker rows, coverage counts and a Run History record. A clean Sheets synchronization is not workflow completion: `cmd_sync` writes `Completed`/`OK` only when the run record explicitly records workflow completeness; otherwise it writes `Partial`/`PARTIAL` with a note. Run History is a synchronization report, not a full workflow report. Normal runs use the configured spreadsheet and never create a replacement. See Reporting and Gmail for schemas, token separation, dry-run behavior and Gmail safeguards.

#### Resume Intelligence

Resume Intelligence is one optional, user-facing capability, not a routine part of a job-search, evaluation or reporting session. Its default Level 1 evidence base is the shared resume loader plus candidate/preferences, actual resume content, evaluated opportunities/job descriptions, available employer research and existing assessments. It produces an evidence-based analysis with ATS compatibility guidance and does not modify the resume or profile. Deeper market/employer research is an optional internal Level 2 extension that requires a validated Hermes-produced brief; it preserves Level 1 findings and provenance, does not modify the resume, and is never automatic. If resume access is unavailable, that is reported as a limitation and profile-only data is never substituted for resume evidence. The Python CLI's `--level` and `--research-json` are internal orchestration/testing controls, not user-facing options; live research/fetch and live Google Drive retrieval remain live-verification gaps.

#### Career Decision Support

Career Decision Support connects the other capabilities. It helps the candidate understand where their experience is relevant, identify market-facing resume and skill gaps, decide which opportunities deserve attention, connect employer research with role suitability, and make informed decisions about where to focus. It does not independently provide every form of career coaching or training; it supports the candidate's own judgment and keeps consequential decisions with the candidate. It is not a substitute for professional, legal, financial or career-development advice.

## Reporting and Gmail

Reporting is optional and configuration-gated. The standalone runner uses `reporting.sheets_config` to supply the Sheets configuration and `reporting.sheets_enabled` to control enablement; setting it to `false` disables Sheets. Without a Sheets configuration, Sheets remains disabled by default. A clean Sheets sync is not workflow completion. Gmail is a separate, explicitly enabled capability that runs only when requested by the user through an on-demand action; it is never automatic or background-driven.

### Google Sheets

The external tracker is the Google Sheets workbook `JobQuest Tracker` with `Tracker` and `Run History` worksheets. Production remains base 22-column Tracker / 20-column Run History. The implementation also supports additive v2 32/24 schemas for new or explicitly approved workbooks; do not migrate production to v2 without approval. Normal runs use the configured spreadsheet and never create a replacement; `create` is an explicit initialization/test path requiring confirmation.

Sheets is optional for normal JobQuest operation. The standalone runner accepts `reporting.sheets_config` to supply the Sheets configuration file and `reporting.sheets_enabled` to control enablement. Without `sheets_config`, Sheets is disabled by default; setting `sheets_enabled: false` explicitly disables it, even when a configuration file is supplied. `google_sheets.enabled` is not a valid runner reporting field; the nested `google_sheets` object belongs to the Sheets configuration file.

Sheets uses project-owned Google OAuth credentials, not the global Hermes token. The token is project-local (`config/local/google-token.json` by default, mode `0600`, without the client secret) and uses the Sheets-only scope; Gmail/Drive/Docs scopes are not requested by the Sheets implementation. It is separate from any Gmail token; Gmail has its own project-owned client/token and no fallback to Sheets or global credentials. Manual authorization uses a Web OAuth client with `http://localhost:1` and the callback-code flow; see the Google Workspace document.

Sheets writes are append/update operations that preserve `Date Discovered`, `Application Status`, `Notes`, protected fields, and original URLs/verification status where required. Ambiguous matches are not merged; URL discrepancies are preserved and reported. `--dry-run` performs no Sheets writes; it still requires valid input JSON and is not a substitute for a controlled live sync. A clean sync is not completion: Run History records synchronization, not every task/research/verification/provider detail, and `Completed` means the sync was clean, not that the full workflow succeeded.

The optional Gmail attachment is generated from pipeline v2 32-column input rows and projected into the base 22-column Tracker schema. It is not a separate email schema; v2 assessment fields remain pipeline-internal and are omitted from the attachment. Every row must be URL-verified with a direct posting URL. The attachment is named `JobQuest_Report_<run_id>.xlsx`. Attachment creation is implemented; live attachment delivery is not verified and must not be claimed.

### Gmail

Gmail is disabled by default and must remain explicitly on-demand. It is never automatic, scheduled, background-driven or a routine output of a run. Enabling it requires explicit operator authorization, a project-owned Gmail client/token separate from Sheets/global credentials, and the approved pilot configuration.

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

- PostgreSQL is required for normal operational use.
- Offline tests are designed to run without a live PostgreSQL service or external integration credentials.
- Live provider, database and Google Workspace behaviour must not be assumed verified merely because offline tests pass.
- Gmail is disabled by default and is only used when explicitly requested. It does not run automatically or in the background.
- Resume Intelligence is an on-demand capability with an offline-tested Level 1 evidence base; optional deeper research requires a Hermes-produced brief and is not live-verified. It must not be treated as automatic or as a full live workflow.
- Job discovery and assessment provide decision support, not guarantees of application eligibility, employer flexibility, interview selection or hiring outcomes.

See the [V1 implementation status](docs/jobquest-v1-implementation-status.md) for recorded implementation evidence, verification results and outstanding limitations.

## Verification and source of truth

The canonical implementation and verification record is [V1 implementation status](docs/jobquest-v1-implementation-status.md). It is maintained separately from this product overview and is more authoritative than this README for current status, evidence and limitations. Historical live verification, the production PostgreSQL state, pending live validation and outstanding limitations are recorded there; this README does not restate a historical snapshot.

Live-verification limitations: no full live discovery-to-evaluation-to-reporting pipeline has been verified. Live PostgreSQL repository/ledger/pipeline runtime, live LLM/provider/URL/research calls, live Google Sheets writes/read-back, live Gmail sending/caps/reconciliation, live uncertain external operations, employer-research/URL fetch behavior and the full end-to-end workflow remain unverified. A clean offline suite or schema/connectivity check does not prove live integration. Resume Intelligence's optional deeper research and Google Drive retrieval are also not live-verified.

`scripts/` is the authoritative implementation for planning, adapters, evaluation, screening, verification, reporting, persistence, migrations and the runner. The implementation, approved design documents and configuration are the technical sources of truth. If a command or configuration key is not documented here or in the linked references, inspect the code and the relevant reference before using it; do not invent capabilities or credentials.

## Safety and Candidate Control

JobQuest is designed around explicit user control and candidate privacy.

- Treat candidate information, resume/profile data, credentials, tokens, pgpass files and secret file contents as private. Do not expose them in chat, logs, documentation, commits or unrelated services.
- Do not use rehearsal credentials, an administrator connection or `SET ROLE` as a substitute for application authentication. The application role must have only the least privileges required for its work.
- Do not modify migrations, runner code, SQL, credentials, tokens or unrelated configuration without the required approval, backup and review.
- Do not run a full live pipeline or live external actions without explicit operator approval and the required backups/read-only checks.
- Do not send Gmail messages or take other external actions outside the approved recipient, caps, authorization and read-back controls. Gmail must remain on-demand; it is never automatic, scheduled, background-driven or a routine run output.
- Do not treat incomplete research, an unavailable source, a blocked task, a missing URL or a failed evaluation as a negative result or as comprehensive coverage. Do not infer that an employer accepts alternative experience, that a URL is still accepting applications, or that a clean sync means the full workflow succeeded.
- Keep candidate information private; do not include it in commits, logs or documentation, and do not expose it to unrelated services.
- JobQuest is advisory and does not submit applications, contact recruiters/employers on the candidate's behalf, make hiring decisions, or automatically change a canonical profile or resume. It does not replace professional, legal, financial or career-development advice.
- Any future resume editing or profile modification requires candidate review and explicit approval; do not assume such a capability exists.

**Product boundaries**

JobQuest is a personal, on-demand job-search assistant, not a full application-management system or recruiter CRM. It supports one candidate profile per installation and is not a multi-tenant platform.

It does not create external accounts, alter candidate-managed records or profiles, or bypass provider authentication, quotas, rate limits, paid-Actor options or approval gates. Purchasing provider capacity or enabling chargeable services always requires explicit approval.

## Documentation

| Document | Purpose |
|---|---|
| [V1 Implementation Plan](docs/jobquest-v1-implementation-plan.md) | Product and technical design baseline. |
| [V1 Implementation Status](docs/jobquest-v1-implementation-status.md) | Implementation state, verification evidence and outstanding work; historical closure snapshots. |
| [Assessment Completion and Operations](docs/assessment-completion-and-operations.md) | Current architecture/operations guide: invariant, canonical outcomes, L1/L2, finalization gates, historical 30 + 1,108 procedure, recovery, dimensions, and D1/D2. |
| [Commit 6 Traceability Matrix](docs/commit6_traceability_matrix.md) | Commit 6 changed files, requirement-to-document/test mapping, validation results, and defect status. |
| [Runner Documentation](docs/jobquest-v1-runner.md) | Full-pipeline runner interface and execution details. |
| [CLI Contract](docs/cli-contract.md) | CLI operations, configuration and response contracts. |
| [Source Adapter Contracts](docs/source-adapter-contracts.md) | Job-source interfaces and provider behaviour. |
| [Google Workspace Credentials](docs/jobquest-google-workspace-credentials.md) | Google OAuth and Sheets configuration. |
| [Gmail API and Workflow](docs/jobquest-v1-gmail-api.md) | Gmail integration, safeguards and reporting workflow. |
| [Hermes JobQuest Skill](.agents/skills/jobquest/SKILL.md) | Agent workflow and operational guidance. |
| [Hermes JobQuest Skill references](.agents/skills/jobquest/references/) | Detailed configuration, discovery, evaluation, employer research, Resume Intelligence, reporting and safety procedures. |
| [Configuration Examples](config/examples/) | Example candidate, preference and integration configuration. |
| [Implementation scripts](scripts/) | Authoritative implementation for planning, adapters, evaluation, screening, verification, reporting, persistence, migrations and the runner. |

The implementation, approved design documents and configuration are the technical sources of truth. This README provides the product overview, installation and verification entry points, and links to detailed operational procedures; implementation evidence and outstanding limitations remain in the status documents.

## License

JobQuest is licensed under the [MIT License](LICENSE).
