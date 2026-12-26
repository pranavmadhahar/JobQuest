# JobQuest — Setup and First-Run Guide

**JobQuest — Your AI Job & Career Consultant**

This guide takes a new user from a fresh machine, repository and PostgreSQL/Google Sheets environment through a configured, verified first successful JobQuest run. It covers installation, configuration, the required PostgreSQL and Google Sheets integrations, candidate profile and private resume, discovery providers, assessment outcomes, supporting workflows, optional Excel and Gmail, reconciliation, troubleshooting and safe change management.

The guide is written for a **personal, on-demand, single-candidate installation**. JobQuest is not a hosted service, multi-tenant platform or continuous background job-search service. Normal operation does not require Hermes Gateway. The workflow is advisory: JobQuest does not submit applications, contact recruiters or employers, make hiring decisions, or autonomously modify a candidate's resume or profile.

## What this guide is, and is not

**It is:**
- An installation, configuration, verification and first-run manual derived from the implementation in this repository.
- An approval-gated workflow for installing and configuring JobQuest with your own PostgreSQL database, Google Sheets and private resume.
- A guide to the supported commands, configuration keys, environment variables and operational boundaries.

**It is not:**
- A promise that every provider, credential or external service is live-verified.
- An unattended or automatic setup/run process.
- A reason to disable approval gates, use an administrator connection, or bypass quotas, rate limits or recipient controls.
- A place for actual resume content, candidate-specific data, OAuth client secrets, refresh tokens, database passwords or private configuration.

**Verification legend used in this guide:**

| Label | Meaning |
|---|---|
| **Implemented** | The code or configuration path exists and is described by the implementation. |
| **Offline-tested** | Covered by offline tests or `--help`/read-only checks that do not require external services. |
| **Live-verified** | Actually performed in a real environment with the relevant external service, credentials and approvals. |
| **Not live-verified** | The path is implemented but was not exercised against a live external service in this validation. Do not assume it works from this label alone. |

The validation performed while writing this manual was read-only for repository inspection and documentation. It did not perform Google OAuth, Google Sheets access/writes, Gmail sending, discovery, database writes or a live pipeline. Any of those actions require the relevant approval and credentials.

## Required and optional integrations

| Component | Classification | Purpose |
|---|---|---|
| PostgreSQL | **REQUIRED** | Primary durable application database for operational persistence. |
| Google Sheets | **REQUIRED** | Normal workflow synchronisation and reporting/tracking. A normal successful run must verify PostgreSQL persistence and Google Sheets synchronisation. |
| Excel | **OPTIONAL, ON DEMAND** | Local workbook and report generation. Not a prerequisite for normal workflow completion. |
| Gmail | **OPTIONAL, ON DEMAND** | Email delivery of approved reports and attachments. Disabled by default; requires explicit per-run approval. |

Operational rules:
- PostgreSQL and Google Sheets are both required for full operational readiness.
- If Google Sheets authentication or synchronisation fails, report the blocker and do not declare full operational readiness.
- A standalone runner may be run without Sheets for isolated evaluation/test purposes. That is a reduced/offline-style mode, not full operational readiness.
- Excel generation must not be a mandatory stage of every normal run.
- Gmail must remain disabled by default. Configuring Gmail does not authorise automatic sending. Live sending requires explicit user approval for the relevant run.
- Neither Excel nor Gmail should block normal workflow completion when not requested.

**Do not classify Google Sheets as optional or Excel as mandatory anywhere in this guide.**

## Approval gates

The following actions require explicit approval before execution:
- Creating or altering a production PostgreSQL role/database, applying migrations, or restoring over a database.
- Installing or enabling the Hermes plugin or project skill if they are not already present.
- Starting Google OAuth consent or reauthorization.
- Synchronising to a real Google Sheet, creating or initialising a spreadsheet, or changing an existing workbook.
- Enabling Gmail, sending a dry-run-adjacent live message, or approving a recipient/attachment for delivery.
- Authorising paid Apify Actor execution or other chargeable provider capacity.
- Committing, pushing or changing remotes in a publication or release workflow.

Approval is per action/run and is not inferred from configuration, a prior send, a ledger entry, a saved state file or an earlier successful run.

## How to use this guide

1. Read the whole guide before changing credentials or running live workflows.
2. Work through sections in order; later steps depend on earlier ones.
3. Treat each checkpoint as a gate. Do not proceed past a failed check by falling back to another credential or by assuming the failure is harmless.
4. Keep secrets outside the repository, at mode `0600`, and never print them in chat, logs or commits.
5. Ask Hermes to read this file in the JobQuest project context and follow its checklist. Hermes should inspect the actual machine and implementation rather than rely on this guide alone where behaviour may have changed.
6. Stop and report a blocker when a required integration fails. Do not declare full operational readiness without verified PostgreSQL persistence and Google Sheets synchronisation.

If you are maintaining this publication rather than installing JobQuest, the dedicated section near the end records the publication, README, validation and Git boundaries. End users do not need to perform publication commits.

## Contents

- [A. Introduction and architecture](#a-introduction-and-architecture)
- [B. System prerequisites and environment inspection](#b-system-prerequisites-and-environment-inspection)
- [C. Obtaining and installing JobQuest](#c-obtaining-and-installing-jobquest)
- [D. PostgreSQL installation and configuration](#d-postgresql-installation-and-configuration)
- [E. Hermes installation and integration](#e-hermes-installation-and-integration)
- [F. Candidate profile and job-search preferences](#f-candidate-profile-and-job-search-preferences)
- [G. Resume placement — mandatory setup requirement](#g-resume-placement--mandatory-setup-requirement)
- [H. Job discovery providers and assessment](#h-job-discovery-providers-and-assessment)
- [I. Resume Intelligence](#i-resume-intelligence)
- [J. Employer Intelligence](#j-employer-intelligence)
- [K. Career Decision Support](#k-career-decision-support)
- [L. Google Sheets integration — REQUIRED](#l-google-sheets-integration--required)
- [M. Excel integration — OPTIONAL, ON DEMAND](#m-excel-integration--optional-on-demand)
- [N. Gmail integration — OPTIONAL, ON DEMAND](#n-gmail-integration--optional-on-demand)
- [O. First successful end-to-end JobQuest run](#o-first-successful-end-to-end-jobquest-run)
- [P. Troubleshooting and recovery](#p-troubleshooting-and-recovery)
- [Q. Safe change management, backups and release operations](#q-safe-change-management-backups-and-release-operations)
- [R. Quality, maintenance and configuration reference](#r-quality-maintenance-and-configuration-reference)
- [S. Command reference and documentation](#s-command-reference-and-documentation)
- [Dedicated section — Hermes setup flow, approval gates, quality gate, README integration, validation, publication/Git boundaries and stop condition](#dedicated-section--hermes-setup-flow-approval-gates-quality-gate-readme-integration-validation-publicationgit-boundaries-and-stop-condition)

---

## A. Introduction and architecture

JobQuest combines personalized job discovery, contextual experience assessment, employer intelligence and career decision support. The primary workflows are Job Discovery and Resume Intelligence. Employer Intelligence and Career Decision Support are supporting capabilities: Employer Intelligence is triggered when employer information or flexibility could materially affect an assessment, and Career Decision Support is a read-only report that assembles persisted evidence for an existing run.

The application is split into:

- **JobQuest application code** (`scripts/`): planning, source adapters, screening/evaluation, verification, persistence, reporting, Resume Intelligence, migration and the standalone runner.
- **Hermes native plugin** (`plugins/hermes/`): registers twelve tools and bridges them to the local JSON CLI. It does not call a model itself.
- **Project skill** (`.agents/skills/jobquest/`): workflow instructions and reference guidance for Hermes. It is not runtime code and does not duplicate the application.
- **Persistence and external services**: PostgreSQL for authoritative operational state, Google Sheets for normal tracking/reporting, and optional Excel/Gmail for on-demand outputs.

| Component | Responsibility |
|---|---|
| Hermes Agent | AI runtime, model selection, agent execution, tool orchestration and supported integrations. |
| JobQuest | Career-specific workflows, discovery, assessment logic, domain rules, persistence, reporting and validation. |
| External services | Configured job sources, PostgreSQL, Google Sheets and on-demand Gmail/Excel outputs. |

Hermes owns the AI runtime and model selection. JobQuest uses Hermes-supported invocation mechanisms rather than maintaining its own provider-specific model adapter or duplicating provider credentials and model configuration. JobQuest does not invoke an LLM, proxy or broker in its workflows. If resume access is unavailable, JobQuest reports a limitation and never substitutes profile-only fields for resume evidence.

Operational boundaries:
- One candidate profile per installation; not multi-tenant.
- On-demand, not a continuous background job-search service.
- No external account creation, application submission, recruiter/employer contact or autonomous profile/resume modification.
- No production deployment, multi-candidate service or exhaustive multi-source/multi-page coverage claim.
- Provider limits, JobQuest limits and local safeguards are distinct; retry/backoff/failure handling depends on the integration.
- A clean Sheets sync is a synchronisation result, not proof that the full workflow completed.
- All actual resume, profile, credential and token data is private; keep it outside the repository and out of chat/logs/commits.

---

## B. System prerequisites and environment inspection

### Supported platforms and versions

- **Operating system:** Linux (the supported/verified platform for this validation) and, where Hermes, Python, PostgreSQL and the application dependencies are installed, macOS is expected to work. Windows is not documented or verified here. Use a Linux-like environment with a normal POSIX shell for the commands in this guide.
- **Python:** 3.14 or newer (`pyproject.toml` requires `>=3.14`). This validation used Python 3.14.9.
- **Package/process manager:** `uv` (this validation used `uv 0.12.22`). Use `uv sync --locked` and `uv run --locked` so the lockfile and dependency resolution are respected.
- **PostgreSQL:** PostgreSQL 17 is the documented operational version. The application uses a least-privilege login role/database. A PostgreSQL 17 server must be running and reachable.
- **Hermes Agent:** A Hermes installation that supports native plugins and project skills. JobQuest does not install Hermes. Verify with `hermes --version`; use the version documented by the official Hermes installation. The plugin bridges to the local CLI and does not require Gateway.
- **Git:** required to obtain the public repository. A Git client is also needed for normal version control if you choose to track changes.
- **PostgreSQL client tools:** `psql`, `pg_dump` and `pg_restore` are useful for connectivity checks, backups and recovery. They are not part of the application runtime.
- **Other utilities:** a POSIX shell, `mkdir`, `cp`, `chmod`, `tar`/`pg_restore` where needed, and a browser for manual OAuth consent. `jq` is optional for inspecting JSON responses.
- **Disk:** space for the application environment, PostgreSQL data, dumps/backups, generated reports/workbooks and local runtime state. Provider quotas, Google Drive/Sheets storage and message storage are controlled by the respective services.
- **Internet access:** required for provider APIs, Google OAuth/Sheets, Gmail (when enabled), Hermes/model inference and package installation where the environment is not already populated. Some operations can run offline with synthetic fixtures/fakes, but a normal operational workflow needs connectivity.
- **Permissions:** the operator must be able to create a dedicated PostgreSQL role/database or have an administrator do so, write to the JobQuest checkout/local configuration, and read/write the private resume directory. Do not run the application as a superuser or grant unnecessary privileges.
- **Firewall/network:** outbound access to the configured provider endpoints, Google OAuth/Sheets endpoints and, if enabled, Gmail endpoints. Local PostgreSQL is normally reachable over TCP or the local Unix socket. If a corporate proxy/firewall blocks OAuth or provider calls, that is a blocker, not a reason to bypass authentication.

### Inspect the machine before changing anything

From a shell, inspect versions and service availability without starting a live workflow:

```bash
python3 --version
uv --version
git --version
psql --version
pg_dump --version
pg_restore --version
pg_isready
hermes --version
```

`pg_isready` checks whether a PostgreSQL server is accepting connections; it does not prove the application role/database exists or that migrations are current. On systemd Linux, `systemctl status postgresql` may show the service state; on Debian/Ubuntu, `pg_lsclusters` can show cluster/port/version details. Do not assume the `postgres` server binary is on `PATH`; PostgreSQL clients and the server may be installed separately, and the server may be reachable via the local socket.

Inspect the project's declared Python/version and CLI contract without printing secrets:

```bash
cd /path/to/JobQuest
python3 --version
uv --version
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -c \
  'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])'
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -c \
  'from scripts.jobquest_cli import CLI_VERSION; print(CLI_VERSION)'
```

The `jobquest` console script is a JSON RPC endpoint: it reads one JSON request from stdin and emits one JSON response. It has no supported `--help`/`--version` interface. Use the standalone runner or Sheets CLI `--help` for command help:

```bash
uv run --locked python -m scripts.jobquest_run --help
uv run --locked python -m scripts.jobquest_sheets --help
```

A safe import/availability smoke test is:

```bash
uv run --locked python -c \
  'import scripts.jobquest_cli, scripts.jobquest_db, scripts.resume_access; print("imports ok")'
```

`uv sync --locked` installs the application and dependencies; it does not start PostgreSQL or require credentials. The offline suite is JSON-backed and uses synthetic fixtures/fakes; it makes no live provider, LLM, URL, research, Sheets or Gmail calls and does not need a PostgreSQL server. Do not run `scripts.migrate --check` in that offline section; it is an operational check.

### Mandatory vs optional setup inputs

- **Mandatory:** PostgreSQL 17 server and a dedicated least-privilege role/database; Python 3.14+; `uv`; JobQuest checkout; local `config/local/candidate.yaml` and `config/local/preferences.yaml`; the canonical private resume; a project-owned Google Cloud project with OAuth/Sheets configuration and a valid existing spreadsheet for normal operation.
- **Optional/on demand:** Excel workbook generation; Gmail delivery; Google Drive/Docs legacy resume retrieval; additional discovery providers or research dimensions if explicitly enabled; paid Apify capacity or proxies if explicitly approved.

Provider credentials are environment-only. Never put them in a JSON request payload, documentation, Git or logs. `.env.example` is a reference; the real `.env` is private. The JSON CLI/plugin loads `.env` itself. The operational runner and migration runner do not load `.env` automatically; export or pass protected settings before running them. Keep tokens and pgpass files outside the repository with mode `0600`.

---

## C. Obtaining and installing JobQuest

### Obtain the public repository

Clone the public repository:

```bash
git clone https://github.com/pranavmadhahar/JobQuest.git
cd JobQuest
```

The publication copy used for this manual is a sanitized publication repository with `SETUP.md` and a README setup link; the public repository is the source for a normal user install. Do not edit the original upstream repository or publish private resume/credential data.

Inspect the top-level layout before installing. Expected entries include:

- `README.md`, `pyproject.toml`, `uv.lock`, `.env.example`, `LICENSE`
- `scripts/` for application code, CLI/migration/runner modules and integrations
- `config/examples/` for candidate, preference and Sheets examples
- `config/local/` for private configuration (usually absent in a fresh clone; create it locally)
- `data/resume/` for the private resume (usually absent except the generic public placeholder)
- `plugins/hermes/` for the native plugin
- `.agents/skills/jobquest/` for the project skill and references
- `migrations/` for `0001`–`0010`
- `tests/` for offline/unit/integration tests
- `docs/` for contracts and operational guides
- `reports/` for historical/artifact reports, when present

Do not copy the actual resume, candidate profile, OAuth client secret, token or pgpass into the checkout or commit them. Use private local paths outside the repository where the implementation supports that, or place them in ignored local directories with restrictive permissions.

### Create the environment and verify availability

From the project root:

```bash
uv sync --locked
```

This installs the application and dependencies from the lockfile. Then run the offline smoke checks:

```bash
uv run --locked python -m scripts.jobquest_run --help
uv run --locked python -m scripts.jobquest_sheets --help
uv run --locked python -c \
  'import scripts.jobquest_cli, scripts.jobquest_db, scripts.resume_access; print("imports ok")'
```

If `uv sync --locked` reports a lockfile mismatch, do not silently edit the lockfile. Compare the lockfile with the published revision, restore it from a trusted copy, or ask for a review. If dependencies cannot resolve because of network/proxy restrictions, report the blocker. Avoid installing dependencies into a system Python with `pip`; use `uv` and the project environment.

The CLI has no `--help`. A malformed or unsupported JSON request exits `2`, an unsupported operation exits `3`, and an unexpected internal error exits `5` in the JSON CLI. The standalone runner uses `--request-json <file>` or stdin; see section S for the request shape. Do not use the `jobquest` console script with `--help` or a conversational request.

### Common installation failures

| Symptom | Likely cause | Safe recovery |
|---|---|---|
| `uv: command not found` | `uv` not installed or not on `PATH`. | Install `uv` per its official documentation, reopen the shell, retry `uv --version`. |
| Python version too old | `pyproject.toml` requires 3.14+. | Install/use Python 3.14+; do not downgrade the project requirement. |
| Lockfile mismatch or unresolved dependency | Lockfile changed/incomplete, network/proxy issue. | Use a trusted lockfile, run `uv sync --locked`, report the exact error. Do not hand-edit dependencies without review. |
| Import error for `scripts.*` | Running from outside the project root or without `PYTHONPATH`/package context. | Run from the repository root, or use `uv run`/the documented module invocation. |
| `psycopg`/driver binary error | Platform wheel/network issue. | Re-run `uv sync --locked`; inspect the platform/arch and dependency error; report if unresolved. |
| `git clone` fails | URL/auth/network/proxy. | Verify the URL, credentials and network; use a trusted mirror only with approval. |
| `.venv` created but stale | Environment not synchronized. | `uv sync --locked` again; do not use a system interpreter. |

---

## D. PostgreSQL installation and configuration

### Install and start PostgreSQL 17

Linux (Debian/Ubuntu) example:

```bash
sudo apt update
sudo apt install postgresql-17
sudo systemctl enable --now postgresql
pg_isready
```

macOS example with Homebrew (where supported):

```bash
brew install postgresql@17
brew services start postgresql@17
pg_isready
```

Use the server version and configuration your platform requires. PostgreSQL 17 is the documented operational version. If `pg_isready` fails, start/enable the service, verify the socket/port, and inspect the platform service logs. Do not assume the server binary is on `PATH`; use `psql`/`pg_isready` and the platform service manager.

### Create a dedicated least-privilege role and database

Use a PostgreSQL administrator only to create the role/database. Inspect first; create only if absent. Do not overwrite or reuse an existing production role/database.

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

Set the role password interactively with `\password jobquest` rather than putting it in shell history. The application role must not be a superuser and must not have creation/bypass privileges. The role owns or has only the privileges required by the migrations. Do not use an administrator connection or `SET ROLE` as a substitute for application authentication.

For a fresh installation, create a new independent database (for example, `jobquest` or a project-specific name) and configure the application role/database for it. Do not rely on a development machine's existing database or an unrelated pre-existing schema. If an existing JobQuest database is reused, inspect `schema_migrations` first and apply only approved pending migrations; do not recreate or downgrade it as a convenience.

### Configure connection settings

There is no database YAML/JSON configuration. `scripts.jobquest_db.load_database_settings()` reads environment variables:

- `JOBQUEST_DATABASE_URL`: preferred DSN. When nonempty, it takes precedence over discrete `JOBQUEST_DB_*` values.
- `JOBQUEST_DB_HOST` and `JOBQUEST_DB_NAME`: required for the discrete form.
- `JOBQUEST_DB_PORT`: defaults to `5432` and must parse as an integer.
- `JOBQUEST_DB_USER` and `JOBQUEST_DB_PASSWORD`: optional discrete user/password.
- `PGPASSFILE`: a protected pgpass file used by libpq/PostgreSQL connection behavior. Keep it outside the repository, mode `0600`, owned by the operator.
- `JOBQUEST_PERSISTENCE`: defaults to `postgres` in the pipeline; only `postgres` is operational. `json` is explicit offline/test mode with a stable `JOBQUEST_DATA_DIR`.
- `JOBQUEST_PLUGIN_ROOT`: plugin bridge setting when the plugin is installed outside the checkout; it points to the JobQuest repository root, not the plugin subdirectory.
- `JOBQUEST_PG_FILE`: plugin bridge/session setting for an absolute, readable pgpass file. The bridge maps it to `PGPASSFILE` for the CLI child process.

`.env` is loaded by the JSON CLI/plugin itself, after process environment values (existing environment values win). Its parser is intentionally simple: blank/comment/no-`=` lines are ignored, the first `=` splits the line, and whitespace/matching outer quotes are trimmed. It is not a full dotenv implementation. The standalone runner and migration runner do not load `.env`; export or pass settings before invoking them.

The plugin bridge requires session-bound `JOBQUEST_DATABASE_URL` and an absolute, readable regular-file `JOBQUEST_PG_FILE`. It refuses to run without them. The JSON CLI `database.health` operation has additional strict requirements: a nonempty DSN, an absolute existing `PGPASSFILE`, no JSON persistence, a database name, and DSNs without password/passfile/service/servicefile options. It does not use discrete settings. The plugin does not accept or return DSNs, passwords or credential paths through its tool.

Example operator environment (values are placeholders; do not commit real secrets):

```dotenv
JOBQUEST_DB_HOST=127.0.0.1
JOBQUEST_DB_PORT=5432
JOBQUEST_DB_NAME=jobquest
JOBQUEST_DB_USER=jobquest
# Optional discrete password, or use a protected pgpass file:
# JOBQUEST_DB_PASSWORD=...
PGPASSFILE=/path/to/your-protected.pgpass
JOBQUEST_PERSISTENCE=postgres
```

For the plugin/Hermes session, set `JOBQUEST_DATABASE_URL` and `JOBQUEST_PG_FILE` in the Hermes process/session environment (or the equivalent Hermes environment configuration) to the actual DSN and an absolute pgpass path. If the plugin is installed outside the JobQuest checkout, also set `JOBQUEST_PLUGIN_ROOT` to the repository root. A pgpass file must be absolute, readable and a regular file; the bridge refuses otherwise.

### Apply migrations 0001–0010

Migrations are applied in lexical filename order, skipping `_down.sql`, and recorded in `schema_migrations` with version, filename, SHA-256, applied time and database user. Each migration SQL and its history insert run in one transaction; a failure rolls back that migration. Earlier migrations in the same invocation may already have committed.

Current migrations:

| File | Main schema change |
|---|---|
| `0001_init.sql` | Initial schema: listings/opportunities and identity, screening/evaluation, employers/research, URL verification, LLM calls, runs/audit, reference packs and related tables. |
| `0002_linked_opportunity_fk.sql` | Ensures the raw-listing → opportunity FK exists and is validated; invalid existing rows fail the migration. |
| `0003_screening_superseded_by_nullable.sql` | Enforces current-vs-superseded screening row invariants; removes defaults/NOT NULL and obsolete sequences, after data guards. |
| `0004_llm_call_attempts_and_deferred.sql` | Adds LLM provider/logical-call/attempt/error/retry fields and `DEFERRED`/`INVALID_OUTPUT` statuses. |
| `0005_complete_assessment_work_items_and_results.sql` | Adds assessment work items/results, run protections and reconciliations, with constraints/triggers. |
| `0006_l2_defer_evidence_and_l1_review.sql` | Adds review/evidence/reason fields and corresponding screening constraints/backfills. |
| `0007_assessment_reconciliation_scope.sql` | Adds raw-listing scope provenance and additional assessment stages/statuses. |
| `0008_run_completion_ledger.sql` | Adds constrained completion ledger for completed scopes. |
| `0009_assessment_scope_revisions.sql` | Adds scope revision snapshots plus active revision heads. |
| `0010_resume_intelligence_results.sql` | Adds hashed Resume Intelligence result persistence; DB trigger rejects update/delete. |

Before applying:

```bash
uv run --locked python -m scripts.migrate --check
uv run --locked python -m scripts.migrate --dry-run
```

`--check` reports missing, changed or extra versions and returns `2` on mismatch. `--dry-run` reports pending migrations without applying them. Both still connect to PostgreSQL. Apply only after a backup and the required approval:

```bash
uv run --locked python -m scripts.migrate
```

Apply returns `0` on success, `2` for extra/changed versions, and `5` for caught DB/filesystem migration errors. After applying, rerun `--check` and inspect `schema_migrations` history/checksums. A clean check must report `migration check: OK` and exit `0` when the schema is current. Migration/schema verification is not a full live pipeline validation.

Migration notes:
- Only `0001_down.sql` exists. It drops the initial schema tables and `schema_migrations` with `CASCADE`, and removes all V1 data. `0002`–`0010` are forward-only.
- There is a further implementation defect in the downgrade CLI path: `--downgrade` reads a nonexistent argument and the current schema `0010` has no available down migration. Do not use downgrade. Prefer an approved forward fix or a tested restore.
- The migration runner takes no advisory lock. Run it manually serialized; never run concurrent migration processes. The pipeline's separate per-run advisory lock does not guard migrations.
- Data guards can fail, notably `0002` FK validation and `0003` screening consistency checks. The transaction rolls back that migration; inspect the failing condition before any remediation. Do not edit an applied migration or manually change checksum rows to force a pass.
- For controlled one-at-a-time production execution, use a temporary version-scoped migration directory outside the repository containing only the target `.sql` file (a symlink is sufficient), run the runner against that directory, verify history/checksum, then remove it. Retain the temporary directory on failure for diagnosis and follow the approved recovery process.

### Verify schema, connectivity and permissions

Run the read-only connectivity/schema check from the project root with the application role, not an administrator:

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

Expected when the target database is current: a successful JSON object with `ok: true`, the authenticated `user`, `database`, `server_version`, `schema_migrations: true`, and `schema_version: "0010"`. The application role's least privilege is part of the check: do not use an administrator connection or `SET ROLE` as a substitute. If `assert_schema_version` fails, apply the approved migrations before treating the installation as operational.

You can inspect migration history and identity with `psql` using the protected connection environment:

```bash
psql -X "$JOBQUEST_DATABASE_URL" -c \
  'SELECT version, name, checksum, applied_at, applied_by
   FROM public.schema_migrations ORDER BY version;'
psql -X "$JOBQUEST_DATABASE_URL" -c \
  'SELECT version(), current_database(), current_user;'
```

The expected current application schema is `0010` (`SCHEMA_VERSION = "0010"`); `assert_schema_version()` requires an exact match. The project documents PostgreSQL 17 as required, but the connection/health code reports the server version rather than explicitly rejecting a non-17 server. Verify connectivity, database name, user and privileges with `psql` and `has_database_privilege`/`has_table_privilege` as appropriate. A clean `database.health` response does not exercise repository/ledger writes or a full pipeline.

Backup and recovery are covered in section Q. In short: take a protected custom-format dump before any approved migration/recovery, inspect it with `pg_restore --list`, test restoration into a separate disposable database, and never restore over production or use `--clean` without explicit authorization. A single `pg_dump` does not back up PostgreSQL roles/global objects; handle those separately if the approved recovery plan requires them.

---

## E. Hermes installation and integration

### Install and verify Hermes

JobQuest does not install Hermes. Install Hermes Agent following its official installation instructions, then verify the runtime and plugin/skill support:

```bash
hermes --version
hermes plugins --help
hermes skills --help
```

Use a Hermes version that supports native plugins and project skills. The plugin bridge imports a private Hermes session-environment module (`agent.session_client_env.bound_client_env`); validation may warn that this private API can change between Hermes releases. That warning does not mean the plugin is broken, but a Hermes upgrade should be followed by `hermes plugins validate`/`doctor` and a read-only tool check.

No Hermes Gateway configuration is required for normal JobQuest operation. The plugin bridges to the local JobQuest CLI. Gateway is not a prerequisite and should not be enabled or configured merely to run JobQuest. If a specific optional feature requires it, treat that as a separate, explicitly supported use case.

### Obtain the plugin and skill

In a source checkout, the plugin is at `plugins/hermes/` and the project skill is at `.agents/skills/jobquest/SKILL.md`, with references under `.agents/skills/jobquest/references/`. No manual copy or separate skill installation is needed for a checkout; the skill is loaded from the repository when working in the JobQuest project.

For an installed plugin outside the checkout, set `JOBQUEST_PLUGIN_ROOT` in the plugin host environment to the JobQuest repository root. The bridge checks for `scripts/jobquest_cli.py`, then runs `uv run jobquest` with that root as its working directory. The variable must point to the engine checkout, not the plugin subdirectory. A bad value fails closed rather than importing from the wrong location.

### Validate, install and enable the plugin

Validate the plugin directory read-only:

```bash
hermes plugins validate /path/to/JobQuest/plugins/hermes
hermes plugins doctor /path/to/JobQuest/plugins/hermes
hermes plugins list --plain
```

Expected: validation passes manifest parsing, isolated registration and declared-tool matching; doctor reports runtime discovery/manifest/import/registration; the plugin declares twelve tools and zero hooks. `hermes plugins doctor` accepts a plugin path or installed ID. `hermes plugins validate` does not validate the JobQuest reference manifest.

For a user-approved local install from this checkout:

```bash
hermes plugins install /path/to/JobQuest/plugins/hermes --no-enable
hermes plugins enable jobquest
```

The `--no-enable` install stays disabled; enable only after the required approval. If your Hermes version supports a Git/subdirectory install instead, use `hermes plugins install --help` for the exact supported syntax for your version and the plugin subdirectory. Do not assume a package inclusion in the wheel is evidence that Hermes has installed or enabled the plugin; verify with `hermes plugins list`/doctor after installation.

After enabling, verify registration and tool count:

```bash
hermes plugins list
hermes plugins doctor jobquest
```

`hermes plugins doctor` reports 12 tools and 0 hooks for this manifest. `hermes plugins capabilities` reports capability grants/permissions, not the tool declaration count; use it only for that purpose.

The plugin manifest is `plugins/hermes/plugin.yaml`; registration is `plugins/hermes/__init__.py`; implementations are `plugins/hermes/tools.py`; input schemas are `plugins/hermes/schemas.py`. The registered tools are:

| Tool | Purpose |
|---|---|
| `jobquest_search` | Plans and executes an initial discovery cycle, saves execution state/observations, returns raw listings and summary counts. |
| `jobquest_resume` | Collects eligible previously started Apify runs; does not start new runs or create plans. |
| `jobquest_expand` | Creates and executes an adaptive expansion plan from saved execution state/observations. |
| `jobquest_prepare_resume` | Prepares deterministic Resume Intelligence context and the Hermes evidence contract; never calls a model. |
| `jobquest_submit_resume` | Validates and persists a Hermes-generated Resume Intelligence result with idempotency and the one-correction bound; never calls a model. |
| `jobquest_prepare_assessment` | Prepares deterministic assessment context/work items from a full raw batch plus candidate/preferences/manifest; never calls a model. |
| `jobquest_submit_assessment` | Validates and persists Hermes-generated L2/preliminary/final submissions with per-opportunity idempotency and the one-correction bound; returns structured correction requests; never calls a model. |
| `jobquest_submit_continuation_assessment` | Validates/persists L2 submissions against an explicitly approved continuation scope revision without re-import, identity resolution, L1 rerun or model calls. |
| `jobquest_assessment_status` | Read-only durable scope/work-item/canonical-result status, remaining work and reconciliation. |
| `jobquest_database_health` | Read-only PostgreSQL connectivity/schema identity through the CLI bridge; never accepts/returns DSNs, passwords or credential paths. |
| `jobquest_protect_historical_assessments` | Explicitly protects valid pre-scope terminal assessments by exact assessment ID and reason. |
| `jobquest_finalize_assessment` | Runs the deterministic completion gate and writes the completion ledger/checkpoint only when all gates and committed-row readbacks pass. |

Apify execution and collection are independent: `allow_apify_execution` defaults to `false`, so new Actor runs require explicit authorization; `allow_apify_collection` defaults to `true`, so collecting existing/running runs does not start a new run. The shared daily execution quota remains in force.

### Trust and activate the project skill

The project skill is already present in the checkout. If a fresh session does not load it, trust the project root and verify the skill list in a fresh session:

```bash
hermes skills trust /path/to/JobQuest
hermes skills list --source local
```

From the project root, `hermes skills trust` defaults to the enclosing checkout. `/jobquest` invokes the skill; a bare `/jobquest` only initializes it, asks which workflow is wanted, and stops. It does not authorize a workflow. During that activation-only turn, do not read candidate configuration, preferences, resumes, tracker data, run state, invoke tools/scripts/providers/integrations, or begin discovery/assessment/writes/Sheets/Gmail/Excel/report generation.

When the user's request already identifies a workflow and task, proceed within that requested scope. Pause only at an existing approval gate or when a material detail is missing/ambiguous. Gmail remains disabled by default and requires its existing explicit per-run authorization; configured status alone is not authorization.

### Configure the database environment bridge

For the plugin/Hermes session, expose the two session-bound settings in the Hermes process/session environment:

```dotenv
JOBQUEST_DATABASE_URL=postgresql://jobquest@127.0.0.1:5432/jobquest
JOBQUEST_PG_FILE=/path/to/your-protected.pgpass
```

`JOBQUEST_DATABASE_URL` must be nonempty. `JOBQUEST_PG_FILE` must be an absolute path to a readable regular file; the bridge maps it to `PGPASSFILE` for the CLI child process and refuses to run if either is missing/invalid. Do not put a password in the JSON tool payload; the bridge does not accept or return DSNs/passwords/credential paths through its tool. If the plugin is outside the checkout, set `JOBQUEST_PLUGIN_ROOT` to the repository root as well.

For standalone CLI/runner/migration use, export the settings in the process environment or use discrete `JOBQUEST_DB_*` values plus `PGPASSFILE`. The JSON CLI/plugin loads `.env` itself; the runner and migration runner do not. Do not rely on `.env` for `scripts.jobquest_run.py` or `scripts.migrate`.

### Verify plugin/skill and reference-pack integrity

Read-only verification:

```bash
hermes plugins validate /path/to/JobQuest/plugins/hermes
hermes plugins doctor /path/to/JobQuest/plugins/hermes
hermes skills list --source local
```

Reference-pack and manifest hashes can be validated read-only with the project's reference-pack module. The manifest contains the stage file entries; `build_reference_pack` validates mandatory hashes and builds a stage packet, failing closed on missing/changed content. A typical check is:

```bash
uv run --locked python - <<'PY'
from scripts.reference_pack import build_reference_pack, validate_manifest
from pathlib import Path

root = Path("/path/to/JobQuest")
manifest = root / "references" / "manifest.yaml"
print("manifest_errors:", validate_manifest(manifest))
pack = build_reference_pack(manifest, "l1", root=root)
print("stage_validated:", pack.validated())
print("sections:", len(pack.sections))
PY
```

The exact returned attributes may vary by version; the authoritative check is that the manifest validates and the stage packet reports no errors. `hermes plugins validate` does not validate the JobQuest reference manifest. Do not edit reference files or manifest hashes to force a pass.

### Distinguish application, plugin and skill

- **Application:** the Python package/scripts, PostgreSQL persistence, migrations, runner, integrations and reporting.
- **Native plugin:** the Hermes tool registration and bridge; it supplies tools but does not call a model or own the application logic.
- **Skill:** the workflow/manual and references loaded by Hermes; it is not runtime code and does not duplicate the application.

The plugin and skill are packaged in the wheel/repository and support Git repository/subdirectory installation. For installed copies outside the checkout, `JOBQUEST_PLUGIN_ROOT` must be set. The obsolete broker plugin and standalone-runner LLM/proxy execution path are retired; use the single Hermes plugin and its prepare/submit tools.

---

## F. Candidate profile and job-search preferences

### Create private local configuration

In a fresh clone, `config/local/` is absent. Create it from the examples:

```bash
mkdir -p config/local
cp config/examples/candidate.example.yaml config/local/candidate.yaml
cp config/examples/preferences.example.yaml config/local/preferences.yaml
```

`config/local/` is private and ignored by Git. Do not commit candidate data, preferences, tokens or pgpass files. The examples are templates, not operational configurations. Do not silently replace private candidate configuration with example values.

Candidate template keys include:

- `schema_version: 1` and `candidate.name`.
- `candidate.resume`: `text` (optional embedded text), `provider`, `path`, legacy `file_path`, `file_id`/`id`, `format`.
- `candidate.background.education[]`: `qualification`, `field_of_study`, `institution`, `start_date`, `end_date`.
- `candidate.background.professional_history[]`: `organization`, `role`, `industry`, `function`, `employment_type`, `start_date`, `end_date`, `responsibilities[]`, `achievements[]`.
- `candidate.background.career_gaps[]`: `start_date`, `end_date`, `reason`, `activities[]`, `additional_context`.
- `candidate.technical_capabilities.skills[]`, `projects[]`, `certifications[]`.
- `candidate.supplementary_information`: internships, achievements, transferable skills, additional experience.
- `candidate.career_interests`: industries, domains, roles.
- `candidate.additional_context`.

Preferences template keys include:

- `schema_version: 1`.
- `job_search.target_roles[]`, `excluded_roles[]`; `skills.required/preferred/excluded`; `locations.preferred/excluded`; `work_arrangements.remote/hybrid/onsite`; `employment_types[]`; `experience.minimum_years/maximum_years/include_fresher_roles/include_experienced_roles/assess_equivalent_experience`; `industries.preferred/excluded`; `compensation.minimum/maximum/currency`; `additional_requirements[]`.
- `discovery.configured_search.enabled`; `resume_driven.enabled/discover_adjacent_roles/discover_unfamiliar_titles/identify_transferable_skills`; `market_research.enabled/research_employer_demand/identify_recurring_skill_requirements/identify_emerging_opportunities`; `career_exploration.enabled/interests[]/possible_directions[]/industries_to_explore[]/consider_career_transitions/identify_development_opportunities/discover_unconventional_roles/additional_context`.
- `evaluation` evidence/relevance/uncertainty/distinction flags, nested `job_description_analysis`/`fallback`, `candidate_matching`, and `suitability` flags.
- `reporting` inclusion flags, `job_evaluation_sources` flags, and `explain` flags.

Sheets connection details belong in `config/local/sheets.json`, not preferences. The standalone runner's `reporting.sheets_config`/`reporting.sheets_enabled` are request fields, not preference keys.

### Validate configuration

The file loader requires YAML mappings and `schema_version: 1`. The planner adapter additionally requires `job_search` and `discovery` mappings, `discovery.configured_search.enabled: true`, and non-empty `job_search.target_roles` and `job_search.locations.preferred`. The example's empty target-role/location lists are placeholders, not ready-to-run configured-search values. Candidate and preferences are not silently replaced with examples.

There is no standalone general-purpose candidate/resume validator CLI identified. A YAML parse/schema_version check is a smoke test, not a full validator. The authoritative validation is the Resume Intelligence/assessment prepare flow, which fails closed on missing required fields and does not silently substitute examples. A simple smoke check is:

```bash
uv run --locked python - <<'PY'
import yaml
for path in ("config/local/candidate.yaml", "config/local/preferences.yaml"):
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    print(path, data.get("schema_version"), sorted(data))
PY
```

If the loader reports missing mappings or an old schema, correct the local file; do not overwrite it with the example automatically. Conflicting factual candidate data should be clarified, not silently resolved.

### Precedence and privacy

Actual resume content is primary career evidence; candidate YAML supplements it. Preferences define active search settings and exclusions. Current user instructions may temporarily override preferences. Broad `candidate.career_interests` do not override active preferences. Keep `config/local/` private: mode `700` for the directory, `600` for files where the platform permits, no group/other access, and no commits. Do not include candidate data in reports, logs, chat or commits. Back up private configuration before changing it; restore from the backup if a change breaks the workflow.

---

## G. Resume placement — mandatory setup requirement

### Canonical path and placeholder

The canonical Resume Intelligence source is `data/resume/current_resume.docx`. This is confirmed by `scripts/resume_access.py` docstrings/error paths, `config/examples/candidate.example.yaml` (`path: data/resume/current_resume.docx`), the JobQuest skill, and the resume-intelligence references. Relative paths resolve against the JobQuest project root; absolute paths are used as-is. `data/resume/example.resume.txt` is a generic public placeholder and may be tracked by Git; it is not a substitute for the user's actual resume. The actual resume must never be copied into the publication repository, committed, or included in reports.

### Place the user's own resume

Do not use a rehearsal/generic file as the actual resume. With the user's own file, from the project root:

```bash
mkdir -p data/resume
chmod 700 data/resume

# Replace the source path with the user's own file. Do not paste resume content here.
cp /path/to/your-own-resume.docx data/resume/current_resume.docx
chmod 600 data/resume/current_resume.docx
```

The directory should be mode `700`; the file mode `600`, owned by the operator, with no group/other access where the platform permits. The implementation creates a resume cache with directory mode `700` and cache-file mode `600`, but it does not enforce or change permissions on the configured source file; the operator must set them. Local paths must exist and be regular files.

Supported local formats: `.txt`, `.text`, `.md`, `.docx`, and text-based `.pdf`. Google Drive/Docs is an opt-in legacy source using `file_id`/`id` and shared Google Workspace authorization; it is not the canonical local path. There is no OCR implementation; scanned/image-only PDFs with no extractable text fail closed. No raw file-size/page limit is enforced in `resume_access.py`; downstream prompt assembly truncates resume text at 40,000 characters, job descriptions at 30,000, and candidate/preferences/evaluation fields individually at 120,000. Keep the file practical and verify extraction rather than assuming a size limit.

### Configure the resume

In `config/local/candidate.yaml`, use:

```yaml
candidate:
  resume:
    provider: local
    path: data/resume/current_resume.docx
```

For a local source, non-empty embedded `candidate.resume.text` wins; otherwise `path` wins over legacy `file_path`, then `file_id`/`id` can be a local-path fallback. Local providers are `local`, `file`, `filesystem`, or empty. Drive/Docs providers (`google_drive`, `google_doc`, `google_docs`) use `file_id`/`id`; local paths are ignored for them. The implementation also accepts `resume.id`, which the examples do not document. Use the canonical `path` for the local file; do not use a Drive file ID for a local resume.

### Validate resume access

There is no separate general-purpose resume validation CLI. The supported validation is the Resume Intelligence prepare flow or the `load_resume_file()` API. A read-only extraction check:

```bash
uv run --locked python - <<'PY'
from scripts.resume_access import load_resume_file

result = load_resume_file("data/resume/current_resume.docx")
print(result.status)
print(result.input_format)
print(result.identity.name if result.identity else None)
print(result.text_length if hasattr(result, "text_length") else "see result fields")
PY
```

The exact result object fields depend on the version. A successful extraction reports an extracted/successful status and a non-empty text length; missing, unreadable, unsupported, empty, corrupted, encrypted or unextractable inputs return an error/status and fail closed. Resume Intelligence requires actual extractable content and never substitutes candidate profile fields. Normal discovery can continue with an explicit `UNAVAILABLE` resume status, but it must not treat profile fields as resume evidence. The offline test suite exercises `load_resume_file` with synthetic DOCX/text inputs; live OCR/live Drive retrieval is not verified here.

Full operational readiness requires successful access to the actual resume. A technically isolated discovery operation can continue when resume access returns `UNAVAILABLE`, but that is a degraded fallback, not a fully configured normal JobQuest workflow. Profile-only information is never an acceptable replacement for actual resume evidence; it may supplement the record but cannot stand in for it.

### Troubleshooting resume placement

| Symptom | Check | Safe recovery |
|---|---|---|
| File not found | Path is relative to the project root or absolute; file exists. | Use the correct path; ensure `data/resume/current_resume.docx` or a configured alternative exists. |
| Unsupported format | Extension/MIME and actual content. | Save/export as `.txt`, `.text`, `.md`, `.docx` or a text-based PDF. Do not rename a non-PDF/DOCX. |
| Empty/unreadable/corrupted | File opens, is non-empty, and text extraction succeeds. | Re-export from the source application; avoid encrypted/locked files; retry after a clean export. |
| Scanned/image-only PDF | PDF has no extractable text. | OCR is not implemented; produce a text-based PDF or a supported text/DOCX source. Do not expect the loader to OCR. |
| Permission denied | File/directory modes, ownership, container mount. | Owner-read access and mode `600`/directory `700` where appropriate; do not grant group/other access to the actual resume. |
| Drive/Docs failure | Legacy provider, file ID, shared Google Workspace authorization/scopes. | Use the canonical local path where possible; otherwise complete the legacy Google authorization and verify the file ID. Do not fall back to the Sheets token for Drive/Docs. |
| Resume Intelligence says unavailable | Resume access/status or missing extractable content. | Fix the resume path/format, re-run extraction, and retry. Do not treat profile-only data as resume evidence. |

### Protect the actual resume

`.gitignore` excludes `data/resume/*` except the generic `data/resume/example.resume.txt` placeholder, and ignores `config/local/`. Keep the actual resume local/ignored. Do not copy it into `SETUP.md`, README, tests, reports, commits or chat. Review any remaining `current_resume.docx` reference: generic loader paths and setup examples are technically correct; they must not contain or expose actual resume content.

---

## H. Job discovery providers and assessment

### Supported providers and mandatory/optional configuration

The adapter set includes Jooble, Adzuna, Naukri and Indeed. A workflow needs at least one available source; you do not need all four. A source may be enabled but unavailable if credentials or prerequisites are missing; report that as blocked/unavailable, not a successful search. Adzuna is supported but not live-verified in the project's recorded evidence.

| Provider | Integration | Credentials / prerequisites | Notes |
|---|---|---|---|
| Jooble | Direct REST API | `JOOBLE_API_KEY` | One query and one location per request; pagination via page tokens. |
| Adzuna | Direct REST API | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | One query/location per request; pagination/continuation. Supported, not live-verified. |
| Naukri | Apify Actor | `APIFY_API_TOKEN` (shared) | New Actor execution requires explicit authorization; collection of existing/running runs does not start a new run. |
| Indeed | Apify Actor | `APIFY_API_TOKEN` (shared) | Multiple queries; single location per request; new Actor execution requires explicit authorization. |

Provider credentials are environment-only. Never put them in a JSON request payload, documentation, Git or logs. `.env` is loaded by the JSON CLI/plugin itself; the standalone runner and migration runner do not load `.env`. The operational runner and migration runner require exported/process settings.

`allow_apify_execution` defaults to `false`; new Actor runs require explicit authorization. `allow_apify_collection` defaults to `true`; collecting existing/running runs does not start a new run or consume an additional execution slot. These are independent, and the shared daily execution quota remains in force. Provider quota/rate limits and paid/chargeable options are provider-controlled; trial/validation allowances are not permanent entitlements. The shared daily Apify execution quota is separate from the monthly compute allowance, which is a provider limit, not a JobQuest entitlement. Do not purchase capacity, enable paid proxies or upgrade a service without approval. Indeed: maximum 10 queries per task, one location, up to 50 results per search term. Naukri: `maxPages` defaults to 5 and is capped at 50. Apify: both Actor integrations use Apify Proxy; JobQuest enforces a local limit of one Actor run per day, which is not an Apify account quota or free-tier guarantee.

### Planning versus execution

`scripts/adaptive_search_planner.py` builds the initial/expansion plan; it does not execute external searches. The active adaptive planner is derived from `config/local/preferences.yaml` by `scripts/planner_config_adapter.py`. `config/examples/search-planner.json` is a schema/reference example, not the active candidate configuration. Wired provider adapters determine source availability and capabilities, including query/location limits; all wired sources are enabled by the adapter. Preferences control role families, search terms, locations and matching policy.

The Hermes plugin tools `jobquest_search` and `jobquest_expand` execute planning/execution and save execution state/observations. `jobquest_resume` collects eligible previously started Apify runs; it does not start new runs or create plans. The standalone runner `scripts/jobquest_run.py` executes one pipeline request and does **not** perform discovery; it consumes discovery output/raw listings and explicit candidate/preferences/manifest/config/evidence. Do not expect `jobquest_run.py` to search for jobs.

The planner creates executable search tasks, not discovered opportunities. Preserve task IDs and execution state so pending work can resume without unnecessarily repeating completed work. Dispatch each planned task through its source adapter; respect source-specific query/location batching, pagination, quotas, access restrictions and resource limits. Collect and normalize results; measure discovery coverage and relevant-job yield separately; expand when observations indicate a coverage gap/low yield subject to policy; paginate only when supported/enabled; stop or pause when coverage is adequate, yield is low, a source is exhausted or a resource boundary is reached. Preserve pending tasks and report incomplete coverage rather than treating resource exhaustion as success. Do not invent numeric coverage/yield thresholds.

All eligible new or materially changed opportunities must proceed to the common evaluation workflow before shortlisting or exclusion. A completed task that returned no results is not evidence of adequate coverage. A source that is unavailable, unauthorized, quota-limited or not implemented is blocked/preserved and reported as a limitation.

### Assessment layers and final outcomes

- **L1 validation/screening:** validates opportunity/identity/required data and applies hard rules. L1 is not a terminal exclusion. A matched hard rule is evidence for L2, not a decision.
- **L2 contextual screening:** decides `RETAIN`/`EXCLUDE`/`DEFER`/`NOT_EVALUATED`. Only `RETAIN` proceeds to detailed preliminary/final evaluation. `DEFER` requires missing information and its significance; `NOT_EVALUATED` is distinct from `DEFER`.
- **Detailed evaluation:** compares the candidate's full background against explicit/inferred requirements; assesses mandatory/preferred/desirable requirements, equivalent experience, transferable skills, career gaps in context, skill gaps, employer flexibility and uncertainty. A recommendation is decision support, not an application decision.
- **Final outcomes:** `SUITABLE`, `NOT_SUITABLE` (with rule/evidence), and `INSUFFICIENT_INFORMATION` (with missing information and its significance). Pending, failed, blocked and unresolved states remain distinct. A failed/pending/invalid evaluation is `Not Evaluated`/`Blocked`, not a completed `Defer`/`Retain`.
- **Finalization:** `jobquest_finalize_assessment` runs the deterministic completion gate and writes the completion ledger/checkpoint only when all gates and committed-row readbacks pass. A run cannot be `Completed` while unresolved assessment work remains. `jobquest_assessment_status` is read-only and reports durable scope/work-item/canonical-result status, remaining work and reconciliation.
- **Completion ledger/reconciliation:** migrations `0005`–`0009` add assessment work items/results, L2 DEFER evidence/L1 review columns, scope/provenance/identity reconciliation, the append-only run completion ledger, and append-only assessment scope revisions. `0008` adds the constrained completion ledger; `0009` adds scope revision snapshots/active heads. Migration `0010` adds append-only Resume Intelligence result persistence/readback.
- **Idempotency/retries:** per-opportunity and run-level idempotency keys, one-correction bounds, ledger attempts, deferred/invalid-output recovery, advisory lock per run ID when the runner owns a PostgreSQL connection. Retry only after inspecting the prior result; do not blindly repeat consequential writes. A clean Sheets sync is not workflow completion; `cmd_sync` reports `Completed`/`OK` only when the run record explicitly records workflow completeness, otherwise `Partial`/`PARTIAL`. Run History is a synchronization report, not a full workflow report.

Persistence tables include `raw_listings`, `opportunities`, `screening_l1_results`, `screening_l2_results`, `detailed_evaluations`, `assessment_work_items`, `assessment_results`, `run_protections`, `run_reconciliations`, `run_completion_ledgers`, `assessment_scope_revisions`, and `resume_intelligence_results`. Exact columns/constraints are in the migrations; do not assume a table/column exists without inspecting it.

### Invoking discovery and assessment

Natural-language requests to Hermes can invoke the plugin tools. Example: "Search entry-level Python remote roles in Bengaluru using my profile and preferences, then assess the opportunities." The agent uses `jobquest_search`/`jobquest_expand` for discovery and `jobquest_prepare_assessment`/`jobquest_submit_assessment` (plus continuation/finalize/status as needed) for assessment. The standalone runner can execute a pipeline request with `python scripts/jobquest_run.py --request-json request.json` or stdin, but it does not discover. The JSON CLI exposes operations such as `planner.initial`, `planner.expand`, `discovery.execute`, `assessment.prepare`, `assessment.submit`, `assessment.submit_continuation`, `assessment.status`, `assessment.finalize`, and `database.health`; it is a JSON RPC endpoint, not a conversational CLI.

Inspect results with `jobquest_assessment_status`, the JSON CLI `assessment.status`, PostgreSQL queries for the run/assessment tables, Run History/Tracker, and the generated reports. The final historical closure report records a bounded 20-opportunity run with 20 terminal/19 detailed assessments, ledger/reconciliation `COMPLETE`, and all outcomes `INSUFFICIENT_INFORMATION`; that is historical evidence, not a claim about your configuration. Verify your own run's ledger/reconciliation and committed-row readbacks before treating it as complete.

---

## I. Resume Intelligence

### What it is and when it runs

Resume Intelligence is one optional, user-facing capability, not a routine part of a job-search, evaluation or reporting session. It analyzes the actual resume plus candidate/preferences, evaluated opportunities/job descriptions, available employer research and existing assessments to produce evidence-based career insights and ATS compatibility guidance. It does not modify the resume or profile. It is explicitly invoked and advisory; candidates retain control of all resume/profile changes.

The default Level 1 evidence base is the shared resume loader plus candidate/preferences, actual resume content, evaluated opportunities/job descriptions, available employer research and existing assessments. Level 2 is an optional internal research extension that requires a validated Hermes-produced focused market/employer research brief; it preserves Level 1 findings and provenance and is never automatic. If resume access is unavailable, that is reported as a limitation and profile-only data is never substituted for resume evidence. If all scoped assessments are `INSUFFICIENT_INFORMATION`, Career Decision Support also reports an information-deficit/non-rejection outcome with no ranking/score/application recommendation.

The Python CLI's `--level` and `--research-json` are internal orchestration/testing controls, not user-facing options. Live research/fetch and live Google Drive retrieval remain live-verification gaps. Resume Intelligence does not invoke an LLM/proxy itself; JobQuest validates/persists results and Hermes supplies reasoning where used.

### Invocation methods

Primary user flow: ask Hermes for Resume Intelligence in the JobQuest project. The agent uses `jobquest_prepare_resume` to build deterministic context/evidence and `jobquest_submit_resume` to validate/persist the Hermes-generated result with idempotency and the one-correction bound. The tools never call a model.

Standalone/internal flow (not a normal user command): `scripts/resume_intelligence_integration.py` is a read-only isolated analysis. Its options include:

```bash
uv run --locked python scripts/resume_intelligence_integration.py \
  --candidate config/local/candidate.yaml \
  --preferences config/local/preferences.yaml \
  --run-id <existing-run-id> \
  --postgres \
  --level 1 \
  --completion-json <hermes-completion.json> \
  --out /path/to/report.md \
  --json-out /path/to/result.json
```

- `--candidate` is required.
- `--preferences` defaults to `config/local/preferences.yaml`.
- `--resume-path` overrides the local plain-text/DOCX/text-PDF resume export (must be supported by the shared extractor).
- `--opportunities-json` supplies a JSON array of evaluated job descriptions; `--run-id` reuses an existing run's current/final evaluations. Use `--postgres` to read the run checkpoint/opportunities from PostgreSQL; `--json-data-dir` selects JSON data for `--run-id` (default `$JOBQUEST_DATA_DIR` or `.jobquest`).
- `--current-assessments` loads current `assessment_results` and Employer Intelligence context for `--run-id` instead of requiring finalized checkpoint evaluations.
- `--career-decision-support-json` reuses a validated Career Decision Support report JSON context instead of rebuilding it.
- `--target-role`/`--adjacent-specialisation` supply optional focus inputs.
- `--level 1` uses existing evidence only; `--level 2` requires a validated `--research-json` focused research brief produced by the existing Hermes research/verification workflow.
- `--out` writes Markdown; `--json-out` writes the full JSON result.
- `--completion-json` is an explicit Hermes-supplied completion JSON and is required for direct CLI execution because JobQuest must not default to a proxy/model.

The standalone CLI is internal/orchestration/testing; the normal user flow is natural language plus the plugin tools. Direct CLI execution requires explicit completion JSON; there is no default proxy/model. It is read-only with respect to the resume/profile and does not modify the resume.

### Persistence and inspection

Migration `0010` adds append-only Resume Intelligence result persistence and a database trigger that rejects update/delete. Persistence includes hashed results/executions and readback through the `resume.readback` JSON operation and the `resume.prepare`/`resume.submit` plugin tools. Operational persistence is PostgreSQL; offline/JSON mode uses a stable data directory (`$JOBQUEST_DATA_DIR` or `.jobquest`) with `resume_intelligence/<run_id>` state. Idempotency and the one-correction bound apply; do not blindly resubmit after a prior result. Inspect results through the plugin/JSON readback, the generated Markdown/JSON output, and PostgreSQL readback when `--postgres`/operational persistence is used. A clean persistence readback is not evidence that the resume content itself is complete or accurate; it proves the recorded result is readable.

### Validation and troubleshooting

Check resume access/format first (section G), then the evidence/payload contract, then Hermes completion schema, then persistence/readback. Common issues: missing/unreadable resume; unsupported/empty/corrupted file; scanned PDF without text (OCR not implemented); missing opportunities/run context; missing validated Level 2 research brief; invalid/incomplete completion JSON; idempotency/one-correction rejection; PostgreSQL unavailable or schema not current. The flow fails closed and reports missing information/limitations. It must not substitute profile-only data for resume evidence or invent findings. Offline tests cover synthetic DOCX/text inputs, evidence/output schemas, idempotency/one-correction and PostgreSQL readback; live OCR, live research/fetch and live Google Drive retrieval are not verified here.

---

## J. Employer Intelligence

### What it is and when it runs

Employer Intelligence gathers focused, evidence-based information about prospective employers, their work environments and role expectations. It is triggered when employer information or potential flexibility could materially affect an assessment. It is not a routine investigation of every listing. It prefers official employer sources and career pages, records supporting URLs, distinguishes the actual hiring company from an agency/job board/listing platform, and records sources, evidence and uncertainty. It does not routinely investigate broad employee reviews, unrelated business developments, general corporate strategy or speculative workplace culture. Employer flexibility evidence is assessed separately from candidate capability; the system does not infer that an employer accepts alternative experience without supporting evidence. Live fetch/provider behavior remains a live-verification gap; offline tests use fakes/fixtures.

### Invocation and persistence

Employer research is integrated into the assessment/enrichment workflow and the run's persisted evidence. The JSON CLI exposes `employer_intelligence.persist` to persist generated employer research for a run; there is no separate standalone employer-intelligence CLI (`scripts/employer_intelligence.py` is a library/module, not a command with `--help`). The plugin/assessment workflow is the normal path; the standalone runner can execute a pipeline request that includes employer research when configured/approved. Use `jobquest_assessment_status`/`assessment.status`, the run/assessment tables and reports to inspect results. `employer_intelligence.persist` persists generated research; it does not replace assessment/finalization gates. Persistence is in PostgreSQL (`employers`, `opportunity_employers`, `employer_research`, assessment/reconciliation/ledger tables) and in reports; exact columns/constraints are in the migrations.

### Limitations and verification

Do not claim live employer research from offline tests. Employer research is not exhaustive; missing sources/uncertainty are disclosed, and no evidence is fabricated. An employer's flexibility is not inferred without supporting evidence. Live fetch/provider behavior, provider availability and any paid/chargeable employer research options require explicit approval and remain live-verification gaps. Employer Intelligence is supporting capability, not a required stage of every normal run.

---

## K. Career Decision Support

### What it is and when it runs

Career Decision Support connects the other capabilities. It helps the candidate understand where experience is relevant, identify market-facing resume/skill gaps, decide which opportunities deserve attention, connect employer research with role suitability, and make informed decisions about where to focus. It does not independently provide every form of career coaching or training; it supports the candidate's own judgment and keeps consequential decisions with the candidate. It is not a substitute for professional, legal, financial or career-development advice.

It is implemented as a read-only `career_decision_support.report` JSON CLI operation. It assembles persisted candidate, assessment, opportunity and Employer Intelligence evidence for an existing run; it does not write database records, rerun discovery/L1/L2, rebuild Employer Intelligence, or change assessment outcomes. When all scoped assessments are `INSUFFICIENT_INFORMATION`, the report records that as an information-deficit/non-rejection outcome and makes no ranking, suitability score or application recommendation. It may optionally write a Markdown report when `write_report` is true. It is a supporting capability, invoked separately when useful; it is not a required stage of every normal run.

### Invocation and inspection

Use Hermes natural language or the JSON CLI operation `career_decision_support.report`. The payload includes `run_id` and optional `opportunity_ids`, `write_report` and `report_path`; verify the exact contract in `docs/developer/cli-contract.md` before use. Inspect the JSON/Markdown report and the persisted evidence it cites. If the report is information-gated, treat that as a limitation/non-rejection, not a rejection or a ranking. Do not use it to make an application decision; it does not submit applications or contact employers.

---

## L. Google Sheets integration — REQUIRED

Google Sheets is required for full operational readiness. Normal workflow synchronisation and reporting/tracking must use the configured spreadsheet and be verified. A standalone runner may run without Sheets for isolated evaluation/test, but that is a reduced mode, not full operational readiness. Do not describe Sheets as optional.

### L.1 Google Cloud project, OAuth consent and scopes

Use a dedicated Google Cloud project for JobQuest (not a personal/global Hermes credential). In that project:

- Enable the Google Sheets API. Do not enable unrelated APIs unless a specific documented legacy feature requires them.
- Configure the OAuth consent screen. For a personal/external project, use External and add the Google account(s) that will use the app as test users while the app is in testing. For a Workspace/internal app, use the appropriate internal/user configuration.
- Create an OAuth 2.0 Client ID of type **Web application**. The documented manual flow uses redirect URI `http://localhost:1` and the authorization-code/callback flow. Web-client credentials are required for that manual flow; a different client type may not support it.
- Request only the Sheets scope: `https://www.googleapis.com/auth/spreadsheets`. Gmail/Drive/Docs scopes are not requested by the Sheets implementation.
- Keep the client ID/secret in protected local configuration/environment, never in the repository, JSON payloads, logs or chat. The token file must not contain the client secret and should be mode `0600`.
- Do not use a global Hermes Google Workspace token or another project's token. Sheets uses project-owned OAuth credentials only.

### L.2 Token creation and reauthorization

There is no OAuth CLI. The documented manual workflow uses Python APIs from `scripts/google_workspace.py`:

1. Load the project-owned Google configuration (client ID/secret, redirect URI, client type, optional token path; default token `config/local/google-token.json`).
2. Call `prepare_manual_authorization(config)` to build the authorization URL/state; do not initiate OAuth from import/tests.
3. Complete consent in a browser as the intended test/user account, then copy the authorization code/state.
4. Call `exchange_manual_authorization_code(config, code)` to exchange the code, validate the token response, and write the token atomically with mode `0600`.
5. If the token is missing/expired/revoked, has no refresh token, is bound to the wrong client, or has unexpected scopes, reauthorize manually with the same flow. Do not fall back to Sheets/Gmail/global credentials or edit the token manually.

The token should contain the Sheets-only scope and be usable for refresh. If refresh or connectivity fails, stop and report that reauthorization is required. A failed check is a stop condition, not a reason to bypass authentication. Offline tests exercise OAuth configuration/token handling with fakes; live consent/exchange/refresh is not live-verified in this validation.

### L.3 Spreadsheet creation and selection

Use one persistent `JobQuest Tracker` workbook with `Tracker` and `Run History` worksheets. Normal `verify`, `upsert`, `run-history` and `sync` commands use the configured existing spreadsheet and refuse missing/invalid/inaccessible IDs; they never create a replacement. `create` is the only spreadsheet-creation path and requires `--title` plus `--confirm-create-new-spreadsheet`; `init` writes headers/formatting to an existing/empty worksheet and supports base/v2 variants. Both are explicit initialization/test paths that perform external writes and require approval. The example spreadsheet ID in `config/examples/sheets.example.json` is blank and is not operational configuration. Do not create a replacement spreadsheet for a normal run.

### L.4 JobQuest Google Sheets configuration and enablement

Create `config/local/sheets.json` from the example, with the existing spreadsheet ID and worksheet names:

```json
{
  "google_sheets": {
    "spreadsheet_id": "<existing spreadsheet ID>",
    "tracker_sheet": "Tracker",
    "run_history_sheet": "Run History"
  }
}
```

`config/local/` is private and ignored by Git; `config/examples/sheets.example.json` is tracked. The `google_sheets` object is the credential/worksheet schema in the Sheets config file. The standalone runner also accepts `reporting.sheets_config` (path to this config) and `reporting.sheets_enabled` (request enablement); `google_sheets.enabled` is not a valid runner reporting field. Without a Sheets config, Sheets is disabled by default for that runner; setting `sheets_enabled: false` explicitly disables it even when a config is supplied. A full operational run must enable Sheets and verify synchronisation; the runner's ability to omit it is not a readiness classification. Normal runs use the configured existing spreadsheet and never create a replacement.

### L.5 Connectivity/authentication checks

Read-only connectivity/structure check:

```bash
uv run --locked python scripts/jobquest_sheets.py verify
```

This contacts Google Sheets, authenticates with the project-owned token, verifies the configured spreadsheet/worksheet schemas and prints `verify: OK` on success. It also reports Tracker/Run History schema and data-row counts. It is not an offline check; `--expect-empty` is only for an approved empty test workbook. A dry-run sync still authenticates and reads the remote spreadsheet:

```bash
uv run --locked python scripts/jobquest_sheets.py sync --dry-run \
  opportunities.json run_record.json
```

The dry run skips Sheets writes and the Run History append, but it is not a substitute for a controlled live sync. If `verify` fails with 401/403/404/410, auth/scope/ID/worksheet issues are likely; stop and resolve them. Do not create a replacement spreadsheet as a workaround.

### L.6 Normal synchronization and append/update semantics

Normal sync:

```bash
uv run --locked python scripts/jobquest_sheets.py sync \
  opportunities.json run_record.json
```

`sync` upserts Tracker rows and appends one Run History record, with run-ID checks to avoid duplicate history. `upsert` does not write Run History. `run-history` explicitly appends a run record. A complete record already present for that ID makes sync a no-op; an incomplete conflicting record can update Tracker but does not append duplicate history. If Tracker changes succeed but Run History append fails, sync attempts a guarded `Partial` history record; if sync fails earlier, it attempts a `Failed` record. Recovery may fail too, in which case it reports that history was not recorded. `update_run_history_row` exists for recovery, but the direct `run-history` CLI operation appends.

Supported schemas: base Tracker 22 columns / Run History 20 columns, plus additive v2 32/24 schemas. Both worksheets must match the same variant. Production remains base 22/20 unless explicitly approved; do not migrate production to v2 without approval.

Rows match by Job ID, source posting ID or normalized URL; ambiguous matches are skipped and reported. Company/title/location fallback is limited to legacy rows with no identifiers. New opportunities append. Matched rows update owned fields only: base writes `A:L` and `N:T`, preserving `Date Discovered` (M), `Application Status` (U), and `Notes` (V). Existing URLs and their verification status are retained if an incoming URL differs; the discrepancy is reported. Source lists are unioned. A clean spreadsheet write is not workflow completion; `cmd_sync` reports `Completed`/`OK` only when the run record explicitly records workflow completeness, otherwise `Partial`/`PARTIAL` with a note. Exit codes distinguish clean/completed from partial and error cases (0, 2, 1 respectively). No application-level row/item cap was found in the Sheets sync code.

### L.7 Matched-row update behavior

- Update only JobQuest-owned ranges; preserve `Date Discovered`, `Application Status`, `Notes`, protected fields, and original URLs/verification status where required.
- Do not overwrite user-managed fields or change an existing row's URL silently. If the incoming URL differs, retain the existing URL/verification status and report the discrepancy.
- Ambiguous matches are not merged; they are skipped and reported. Legacy company/title/location fallback is limited to rows with no identifiers.
- Source lists are unioned; do not lose prior source provenance.
- A matched-row update should be idempotent for the same run/opportunity; do not duplicate rows. Verify before/after counts and the specific updated ranges.

### L.8 New-row append behavior

New opportunities append a new Tracker row with the required fields: Job URL, Suitability, Confidence, URL Verification Status, and the other Tracker columns. New rows typically use `Application Status: Not Reviewed` and blank `Notes` until the workflow/user updates them. The sync reports new/updated counts. A new row should not overwrite an existing row by fuzzy matching; ambiguous matches are skipped. Verify the new row appears once, with the expected values, and that the Run History record reflects the new/updated counts.

### L.9 Run History and synchronization status verification

`sync` appends one Run History record; `run-history` explicitly appends one. Run History is a synchronization report, not a full workflow report. Check the Run Status (`Completed`/`OK` only with explicit workflow completeness; otherwise `Partial`/`PARTIAL`), Jobs Discovered/Evaluated, outcome counts, New/Previously Known counts, Google Sheets Status (`OK`), Gmail Status (`Disabled` or its actual state), Errors/Limitations, and the summary. Read back the row and compare it with the run record/PostgreSQL/assessment status. A clean sync is not completion; the completion ledger/reconciliation is separate. The Run History schema is 20 columns base/24 v2; it does not invent a separate "Further Review" column beyond the schema.

### L.10 Error handling, retries and recovery

- Missing/invalid/inaccessible spreadsheet: stop; never create a replacement automatically. Resolve the ID/access/scope or use an approved `create`/`init` path with explicit confirmation.
- 401/403: OAuth/scope/token/account issue; reauthorize manually with the project-owned flow. Do not fall back to another credential.
- 404/410: spreadsheet/worksheet not found or no longer accessible; verify the ID/sheet names and permissions. Do not assume a replacement is needed until you have checked the configured workbook.
- Partial writes: if Tracker succeeds but Run History fails, inspect the Run History row and use the guarded recovery/`update_run_history_row` path. Do not blindly repeat consequential writes; use dry-run/inspection and idempotency.
- If sync fails earlier, a guarded `Failed` history record may be attempted; recovery may fail too, in which case the tool reports that history was not recorded. Do not delete/overwrite user-managed fields or history to force success.
- After a failure, inspect the tool output, Run History/Tracker, authentication state and run record. Retry only after understanding the failure and checking for prior partial writes. Google Sheets has version history/recovery for accidental edits, but JobQuest should not rely on it as routine backup; keep protected backups/exports where the approved recovery plan requires them.
- A dry run is non-mutating for Sheets writes/Run History but still contacts Sheets. A failed dry run may still reveal auth/read errors; do not treat it as a live success.

### L.11 Verifying expected workflow data in Sheets

After a controlled live sync, inspect the actual workbook:

- Open `Tracker`: verify the expected opportunities are present, no duplicate rows for the same canonical URL/Job ID, required fields populated, and user-managed fields (`Date Discovered`, `Application Status`, `Notes`) preserved. Check new/updated counts against the run record.
- Open `Run History`: verify one record for the run (no duplicate), status/counts/summary, and that the sync status matches the actual write result. A complete record already present should make sync a no-op.
- Compare the workbook counts/content with the run record, PostgreSQL assessment/run records, and `jobquest_assessment_status`. Verify the completion ledger/reconciliation separately; a clean sync is not full workflow completion.
- Use `verify` for structure and a controlled `sync --dry-run` before a live sync. After the live sync, read back the specific rows/history rather than relying only on the tool's exit code.
- If the workbook contains unexpected extra rows/variants (v2 vs base), verify both worksheets use the same schema and that the run's intended schema is correct; do not migrate production to v2 without approval.

### L.12 Limitations and live-verification gaps

Sheets authentication/token exchange/refresh, live access, writes, and append/update semantics are implemented and offline-tested with fakes, but were not live-verified in this manual's validation. Do not claim live Sheets success from offline tests. If Sheets auth/sync fails, report the blocker and do not declare full operational readiness. The standalone runner's ability to disable Sheets does not make Sheets optional for full operational readiness. No application-level row/item cap was found; provider/Google quotas and rate limits still apply.

---

## M. Excel integration — OPTIONAL, ON DEMAND

Excel is optional and on demand. Workbook generation is not a prerequisite for PostgreSQL or Google Sheets persistence and must not be a mandatory stage of every normal run. If Excel generation fails or is not requested, report the limitation; do not block normal workflow completion or declare it a reason to skip required PostgreSQL/Sheets verification.

### Workbook generation capability

The implementation supports these Excel-related paths:

- **Gmail report attachment workbook:** `scripts/gmail_workbook.py::build_gmail_attachment()` builds an `.xlsx` in memory during the live Gmail-send path. It contains a `Tracker` sheet with the base 22-column header, recommended rows only, a frozen header row, and requires every row to have a direct URL marked `verified`. The filename is `JobQuest_Report_<sanitized-run-id>.xlsx`. It does not write a local artifact file. The v2 32-column assessment fields are pipeline-internal and are projected away.
- **Approved prebuilt artifact:** `reporting.gmail_artifact` can supply a prebuilt `.xlsx` with exactly `path`, `sha256`, and `run_id`. It must resolve under `reports/`, be a regular non-symlink file no larger than 25 MiB, match the approved SHA256, and contain `Tracker` with the exact v2 32-column schema plus `Run Summary` with matching Run ID and generation timestamp. It must include at least one final, URL-verified recommendation. Valid artifacts are attached byte-for-byte. This is distinct from the generated email attachment, which has a base 22-column `Tracker` sheet only.
- **Page-2 D1 repair:** `scripts/maintenance/page2_gap_mapping_fix.py` repairs the page-2 workbook's `Tracker Key Gaps` → `AR Missing Information` mapping in the `Assessment Reconciliation` sheet. It copies the original workbook and writes only that mapping, keyed by opportunity ID; it does not change assessment logic, add sheets, or modify other cells. It requires an audit output path and explicit source and destination workbook paths, plus an optional overwrite control. The public repository does not include the historical run workbook as a default input.

There is no separate generic "export to Excel" CLI in the publication. Do not claim one. If a user wants a standalone workbook, use the supported Gmail attachment/approved-artifact path or the specific page-2 repair path; otherwise produce the report through the workflow that generated it.

### Supported invocation and contents

The Gmail attachment is generated by the Gmail report path when an authorized report includes the workbook attachment; it is not a standalone email schema. The approved artifact is supplied with exactly `path`, `sha256`, and `run_id`; the artifact must be under `reports/`, non-symlink, ≤25 MiB, hash-matched, and contain the exact v2 `Tracker` (32 columns) plus `Run Summary`/Run ID/timestamp and at least one final URL-verified recommendation. The page-2 repair command is:

```bash
uv run --locked python scripts/maintenance/page2_gap_mapping_fix.py \
  --source /path/to/original-page2.xlsx \
  --destination /path/to/corrected-page2.xlsx \
  --audit /path/to/gap-mapping-audit.json \
  [--overwrite]
```

`--source` is the original page-2 workbook (read-only), `--destination` is the new corrected workbook path, `--audit` is the machine-readable audit output path, and `--overwrite` allows replacing an existing destination/audit artifact. The tool's default source/destination behavior depends on the arguments; always provide explicit paths for a repair. Inspect the corrected workbook and audit before using the artifact. Do not overwrite the validated original without a new destination/backup.

Workbook/report contents: the Gmail attachment has a base 22-column `Tracker` with recommended rows only; the approved artifact has the v2 32-column `Tracker` plus `Run Summary`; the page-2 repair preserves the page-2 workbook's sheets and corrects the `Assessment Reconciliation` Missing Information mapping from Tracker Key Gaps. The final validated historical workbook is an 8-sheet, 20-row local workbook (see the closure report); it is historical evidence, not a template for a new run.

### Artifact storage, inspection and regeneration

Artifacts are stored under `reports/` (or another approved artifact location) and are not the authoritative PostgreSQL/Sheets state. The Gmail attachment is generated in memory during the live send path and is not written to a local artifact file; if the user needs a copy, save it explicitly. The page-2 repair writes a corrected workbook and a machine-readable audit. Inspect generated workbooks by opening them in Excel/LibreOffice or with `openpyxl` (read-only), checking sheet names, dimensions, headers, row counts, key fields, and the audit; for the approved artifact, verify the exact 32-column schema, Run Summary/Run ID/timestamp, hash, and at least one final URL-verified recommendation. Regenerate/recover only through the supported path: a new approved report/attachment, a page-2 repair with a new destination/audit, or a restore/version-history recovery where available. Do not overwrite the validated original without a new destination/backup, and do not use Excel generation as a substitute for PostgreSQL persistence or Sheets synchronization.

---

## N. Gmail integration — OPTIONAL, ON DEMAND

Gmail is optional, on demand and disabled by default. It is never automatic, scheduled, background-driven or a routine output of a run. Configuring Gmail does not authorise automatic sending. A live send requires explicit user approval for the relevant run. If Gmail is not enabled or not approved, normal workflow completion must not depend on it.

### N.1 Prerequisites and credential separation

Gmail uses a separate project-owned Gmail client/token, not the Sheets token and not a global Hermes token. Required scopes: `gmail.send` and `gmail.readonly`. The authenticated sender is checked against a pinned expected account via Gmail profile lookup. Relevant settings:

- `JOBQUEST_GMAIL_CLIENT_SECRETS` (default `config/local/gmail-client-secret.json`)
- `JOBQUEST_GMAIL_TOKEN_FILE` (default `config/local/gmail-token.json`)
- `JOBQUEST_GMAIL_EXPECTED_ACCOUNT` (pinned sender)
- `JOBQUEST_GMAIL_APPROVED_RECIPIENT` (single approved recipient)
- `JOBQUEST_GMAIL_ENABLED` (global kill switch; default false)

There is no Gmail CLI. The standalone runner accepts a JSON request via `python scripts/jobquest_run.py --request-json request.json` or stdin. The request uses `reporting.gmail_enabled`, `reporting.gmail_state_path`, `reporting.gmail_run_number`, `reporting.gmail_send_authorized`, and optionally `reporting.gmail_artifact` (exactly `path`, `sha256`, `run_id`). Defaults for request enablement and per-run authorization are false. The JSON CLI exposes the dry-run path through `reporting.gmail_dry_run` with a state path and positive run number. The library/Gmail implementation includes reauthorization and ledger/state code; there is no general Gmail send CLI.

Repository defaults contain no Gmail credentials, approved recipient or activation. A local installation may have an enabled state file, but that state alone does not activate Gmail for a request.

### N.2 Activation gates and default-disabled behavior

A live send requires all gates:

- Global `JOBQUEST_GMAIL_ENABLED=true`.
- Request `reporting.gmail_enabled: true`.
- Enabled state file at `reporting.gmail_state_path`.
- Positive `reporting.gmail_run_number`.
- Explicit per-run `reporting.gmail_send_authorized: true`.
- Valid separate Gmail credentials/content/recipient/sender/cap/duplicate/read-back checks.

The combined behavior:

| Global `JOBQUEST_GMAIL_ENABLED` | Request/state Gmail enabled | Per-run authorization | Live result |
|---|---|---|---|
| false/unset | any | any | Denied: Gmail not enabled; no ledger intent/pilot attempt |
| true | false or state disabled | any | Denied: Gmail not enabled or state disabled; no ledger intent/pilot attempt |
| true | true | false/omitted | Denied: per-run authorization required; no ledger intent/pilot attempt |
| true | true | true | Live path allowed, subject to all other policies |

Unauthorized requests create no ledger intent and consume no pilot attempt. Denials for caps/duplicates/invalid recipients/content/artifact validation are governed by their own policies; a denied live attempt that reaches the sender/consumption policy can still consume an attempt. A dry run is not a live attempt. Dry runs require the global kill switch but not per-run authorization, and write no ledger/state/ledger intent or counts. A dry run with no final recommendations returns `NotRequired`; a blocked dry run returns `Denied`.

The per-run authorization is not inferred from a prior send, ledger entry, state file or report. Omission/false returns denied without a ledger intent or pilot attempt. The approved run prompt must make the decision explicitly for the run.

### N.3 Recipients, sender, caps and limits

- Recipient is a single configured approved address only; the state recipient must match. CC/BCC, aliases and additional recipients are rejected by the transport/report validation.
- Sender identity is pinned; the adapter calls `users.getProfile` and rejects a missing/unverified/mismatched authenticated address. The message `From` is set to the verified profile address.
- Hard caps: **3 live pilot attempts** and **3 confirmed/reconciled reports**. A live attempt consumes an attempt even when the provider denies it, the request is rejected, or the outcome is uncertain. A confirmed/reconciled report consumes the report count; a `NotRequired` run consumes an attempt but not a report. The third live attempt permanently exhausts/disables the pilot, including when that attempt is denied; a fourth attempt is rejected before any send and does not consume another attempt. Dry runs consume neither count. A ledger `blocked` event records a rejection but is not an attempt.
- The ledger is local append-only, hash-chained JSONL with a sibling `fcntl.flock` lock, stored beside the state file. It records confirmed send count/pilot count, duplicate run IDs, send/message IDs, uncertain intents and read-back reconciliation. Caps are not trusted from editable state values; only the third confirmed report, third live pilot run, or explicit deactivation disables Gmail. A temporary denial does not disable Gmail.

### N.4 Dry-run versus live delivery and attachments

A dry run builds/validates the report (or validates an approved artifact) without sending, creating a ledger intent, incrementing authorization/pilot counts, changing state, or writing the ledger. It exposes whether a send would be allowed and the reasons for review. A standard report is built from the pipeline result and projected to the base 22-column Tracker schema; an approved artifact is an explicit prebuilt `.xlsx` with exactly `path`, `sha256`, `run_id`. Passing both is denied before any intent.

The Gmail attachment workbook is generated in memory by `scripts/gmail_workbook.py::build_gmail_attachment()`: base 22-column `Tracker`, recommended rows only, frozen header, every row URL-verified with a direct URL, filename `JobQuest_Report_<sanitized-run-id>.xlsx`. An approved prebuilt artifact must be under `reports/`, regular/non-symlink, ≤25 MiB, hash-matched, contain the exact v2 32-column `Tracker` plus `Run Summary`/Run ID/timestamp, and include at least one final URL-verified recommendation; it is attached byte-for-byte. The two workbook formats are distinct: generated attachment = base 22-column Tracker only; approved artifact = v2 32-column Tracker + Run Summary. The artifact must contain at least one final `Recommended` opportunity and must pass report/attachment validation.

### N.5 Read-back, uncertain results and delivery failure recovery

Send intent is persisted before transport. A transport exception or incomplete/mismatched read-back leaves the result `Uncertain`; it must not be resent as a new run. Read-back must correlate send ID, run ID, report hash, message ID, and (for artifact sends) attachment metadata. A valid match is reconciled and recorded; the run/report becomes confirmed, and the ledger increments the confirmed count. Without a matching read-back, the run remains `Uncertain` and the JobQuest run `Partial`; it must not be retried as a new send. Crash-after-intent recovery: a prior `IntentPersisted` entry is not a successful send; with read-back that finds the message, reconcile it; without a matching read-back, it remains blocked/uncertain and requires manual reconciliation. Never delete the ledger entry or resend the same run ID to force completion.

If Gmail is enabled but no authorized sender/config/approved recipient is available, the runner fails closed before a pipeline send. If token expiry/revocation/client/redirect/scope mismatch occurs, reauthorize manually with the project-owned Gmail flow; do not fall back to Sheets/global/environment credentials. If delivery is uncertain, do not resend blindly; reconcile by send ID/run ID/report hash/message ID, then reapprove if the approved procedure requires a new run. Gmail status is recorded separately in Run History; a successful Sheets sync is not Gmail success.

### N.6 When Gmail is not required

Do not enable or use Gmail merely to complete a normal run. The first successful full operational run must demonstrate PostgreSQL persistence and Google Sheets synchronisation; Gmail/Excel are optional. If Gmail delivery is requested, follow the explicit approval/dry-run/live gates above. If Gmail is disabled or unauthorized, report that delivery was not performed; do not treat it as a workflow failure unless the user explicitly required it.

---

## O. First successful end-to-end JobQuest run

This section is a realistic first-run sequence, not an automated deployment. Stop at any approval gate or failed required check. The first successful full operational run must demonstrate PostgreSQL persistence and Google Sheets synchronisation. Excel and Gmail must not be mandatory stages. A run that only completes discovery, or only completes assessment, or only syncs Sheets, is not a full-workflow completion claim.

### O.1 Pre-run readiness checkpoints

1. **Hermes/project context:** from the JobQuest root, start `hermes`; trust the project skill (`hermes skills trust` or `hermes skills trust /path/to/JobQuest`); verify `hermes plugins validate`/`doctor` and `hermes plugins list`. Confirm `JOBQUEST_PLUGIN_ROOT` if the plugin is outside the checkout.
2. **Database:** PostgreSQL 17 running; dedicated role/database; migrations through `0010`; `scripts.migrate --check` clean; the read-only `database.health`/schema check returns `ok: true`, `schema_version: "0010"`.
3. **Candidate/preferences:** `config/local/candidate.yaml` and `config/local/preferences.yaml` exist, parse, `schema_version: 1`, and the planner requirements are met (`discovery.configured_search.enabled: true`, non-empty target roles/locations for a configured search). Do not use the examples as the actual profile.
4. **Resume:** actual resume access is required for the core workflow. `data/resume/current_resume.docx` (or configured alternative) exists, is private, and extracts successfully; an isolated discovery operation may continue with an explicit `UNAVAILABLE` status as a degraded fallback, but full operational readiness is not met until actual resume access succeeds. Resume Intelligence is separately invoked and also requires actual resume content.
5. **Sheets:** `config/local/sheets.json` points to the existing `JobQuest Tracker` workbook with `Tracker`/`Run History`; `scripts/jobquest_sheets.py verify` succeeds; a controlled `sync --dry-run` uses valid input and does not require a replacement spreadsheet.
6. **Providers:** at least one configured source is available with required credentials; Apify new-run execution is explicitly authorized if used; no paid capacity/proxy/upgrade without approval.
7. **Optional Excel/Gmail:** Excel is skipped unless requested; Gmail is skipped unless explicitly enabled/approved. Do not enable Gmail just to complete the run.
8. **Backups/approval:** back up PostgreSQL before any migration/recovery; obtain explicit approval for migrations, OAuth/Sheets writes, Gmail enablement/send, or chargeable provider actions.

### O.2 Start Hermes and invoke the workflow

From the project root:

```bash
cd /path/to/JobQuest
hermes
```

Ask Hermes to read `SETUP.md` and follow the checklist. A `/jobquest` invocation without a workflow only initializes the skill and asks what the user wants; it does not authorize a workflow. When the request identifies a workflow, proceed within scope and pause only at approval gates.

Example discovery request:

> "Search entry-level Python remote roles in Bengaluru using my candidate profile and preferences. Use the configured sources, avoid paid Actor execution unless I explicitly approve it, and tell me which sources were available and which were blocked."

Expected: Hermes uses the adaptive planner and `jobquest_search`/`jobquest_expand` (or the equivalent supported path), saves execution state/observations, reports coverage/yield, blocked/unavailable sources, and returns raw listings/summary. It should not start paid Apify Actor execution without approval. Confirm opportunity persistence in PostgreSQL: the discovery tool saves execution state/observations; the standalone runner persists opportunities/checkpoints. Use `database.health`, PostgreSQL queries for `raw_listings`/`opportunities`/run/checkpoint tables, and the tool output. Do not rely on raw JSON alone for operational persistence.

Example assessment request:

> "Assess the discovered opportunities against my profile and preferences. Prepare the deterministic context, submit the L2/preliminary/final results, and finalize only when all gates and committed-row readbacks pass."

Expected: `jobquest_prepare_assessment` builds context/work items; `jobquest_submit_assessment` persists L2/preliminary/final submissions with idempotency/one-correction; `jobquest_submit_continuation_assessment` handles an approved continuation revision; `jobquest_finalize_assessment` runs the completion gate and writes the ledger/checkpoint only when all gates pass. Inspect `jobquest_assessment_status`/`assessment.status` for remaining work/reconciliation. A run with unresolved work, failed/blocked items, or missing committed-row readbacks is not `Completed`.

Example finalization/reporting request:

> "Finalize the assessment and synchronise the report to the configured JobQuest Tracker workbook, then verify the Run History row and tell me whether the full workflow is complete."

Expected: finalization writes the completion ledger/checkpoint only when gates/readbacks pass; `sync` upserts Tracker and appends Run History. A clean sync is not full completion; `Completed`/`OK` requires explicit workflow completeness. Verify the run/assessment counts, ledger/reconciliation, committed-row readbacks, Tracker rows, and Run History. If the run record is incomplete, the sync should report `Partial`/`PARTIAL`; do not claim completion.

Example Resume Intelligence request (optional, separate):

> "Run Resume Intelligence on my resume and the evaluated opportunities and give me evidence-based career insights and ATS guidance."

Expected: `jobquest_prepare_resume` builds context; `jobquest_submit_resume` validates/persists the Hermes result with idempotency/one-correction; inspect the report/JSON/PostgreSQL readback. If resume access is unavailable, it reports a limitation and does not substitute profile-only data.

Example Employer Intelligence/CDS request (supporting, optional):

> "Add focused employer research where it materially affects the assessment, then produce a read-only Career Decision Support report for this run."

Expected: employer research is integrated/persisted through the assessment workflow/`employer_intelligence.persist`; CDS is a read-only report assembling persisted evidence and does not rerun/rebuild/change outcomes. If all assessments are `INSUFFICIENT_INFORMATION`, CDS reports an information-deficit/non-rejection outcome with no ranking/score/application recommendation.

### O.3 Optional Excel and Gmail after the required run

If the user asks for Excel, use the supported Gmail attachment/approved-artifact path or the page-2 repair path; otherwise skip. Excel generation must not block the required PostgreSQL/Sheets verification. If the user asks for Gmail, first run a dry run (global switch enabled, no per-run authorization required) and review whether a send would be allowed; then, only with explicit per-run approval, enable/use the separate Gmail credentials/state and send to the single approved recipient. Observe the 3-attempt/3-report caps, recipient/sender/content/read-back checks, and `Uncertain`/reconciliation behavior. Do not send a test email; do not treat a dry run as a live send. Gmail delivery is not a mandatory stage; if it is not performed, report that clearly rather than claiming delivery.

### O.4 Verify final completion and reconciliation

After the run:

- `jobquest_assessment_status`/`assessment.status`: terminal counts, remaining work, reconciliation, committed-row readbacks. Pending/failed/blocked/unresolved items must be zero for a completed run.
- Completion ledger/reconciliation: `COMPLETE` only when the deterministic gate and committed-row readbacks pass. A run cannot be `Completed` while unresolved assessment work remains.
- PostgreSQL: run/checkpoint status, current assessment results, detailed evaluations, ledger/reconciliation, and scope revisions. Use read-only queries and the application role; do not use an administrator connection or `SET ROLE`.
- Sheets: `verify` structure, controlled dry-run, live sync, Tracker row counts/duplicates/user-managed fields, and one Run History record for the run. Compare with the run record/PostgreSQL. A clean sync is not completion.
- Reports/artifacts: generated report/workbook/Excel artifact contents, hashes, Run Summary/Run ID/timestamp, and any page-2 repair audit. Excel is optional; Gmail is optional.
- Final outcome: report `SUITABLE`/`NOT_SUITABLE`/`INSUFFICIENT_INFORMATION` per assessment and aggregate counts; do not turn pending/failed/blocked into a negative result. If all outcomes are `INSUFFICIENT_INFORMATION`, that is an information-deficit/non-rejection outcome, not a rejection or ranking.
- If anything is missing or a required integration fails, report the blocker and do not declare full operational readiness. A partial run is a partial run; do not overwrite history or force completion.

The historical closure report records a bounded 20-opportunity run with 20 terminal/19 detailed assessments, ledger/reconciliation `COMPLETE`, and all outcomes `INSUFFICIENT_INFORMATION`; its Gmail was not sent and its reporting repair was historical. Use it as an example of a completed assessment/reporting workflow, not as a claim that your first run will have the same results or that Gmail/Excel are required.

---

## P. Troubleshooting and recovery

Use this as a diagnostic guide, not a licence to bypass authentication, quotas or approval gates. In general: inspect the exact error/status, check the relevant configuration/token/permission, use a read-only check or dry run where possible, take/verify a backup before any recovery write, and stop/report if the cause is unclear. Do not delete history, edit applied migrations or checksum rows, overwrite validated artifacts, or force a completion status.

| Area | Symptom / likely cause | Safe inspection and recovery |
|---|---|---|
| Python/uv/dependency | `uv: command not found`; Python <3.14; lockfile mismatch; unresolved dependency; import error for `scripts.*`. | Check `uv --version`, `python3 --version`, run from the project root, use `uv sync --locked`; use `uv run --locked ...`/package context. Do not pip-install into system Python or hand-edit the lockfile without review. |
| PostgreSQL service/connection | `pg_isready` fails; `Unable to connect to PostgreSQL`; wrong host/port/database/user; auth failure. | Start/enable the PostgreSQL service; check `pg_isready`, `systemctl status postgresql`/`pg_lsclusters`, host/port/socket, database/role, `psql` as the app role, pgpass path/mode. Check firewall/proxy. Restore from a tested backup if recovery is needed; do not reset/overwrite data without approval. |
| PostgreSQL permissions | Permission denied for tables/schemas; role lacks privileges; connection limit reached. | Inspect `current_user`, `has_database_privilege`/`has_table_privilege`, role attributes, `pg_database.datconnlimit`. Grant only the least privileges required; do not use a superuser or `SET ROLE` as a substitute. If the connection limit is reached, stop/close idle sessions only under an approved plan. |
| Migration state/checksum | `migration check: OK` missing; missing/changed/extra versions; checksum mismatch; pending migrations; migration data guard failure. | Run `--check` and `--dry-run`; inspect `schema_migrations`; take/verify a backup; do not edit applied migrations/checksum rows. For a changed/extra version, compare trusted copies and escalate. Data guard failures roll back the current migration; inspect the condition. Never run concurrent migrations. |
| Downgrade/destructive recovery | `--downgrade` unavailable for `0002`–`0010`; CLI argument defect; `0001_down` drops schema/data. | Do not use downgrade for normal operations. Prefer an approved forward fix or a tested restore from a backup. If restoring, test into a disposable database first; do not restore over production or use `--clean` without authorization. |
| Hermes/plugin installation | Plugin not listed/enabled; validation failure; tool count mismatch; `JOBQUEST_PLUGIN_ROOT` error; private-API warning. | Run `hermes plugins validate`/`doctor`/`list`; check the plugin path and `JOBQUEST_PLUGIN_ROOT` (repository root, not plugin subdir); reinstall/enable only with approval. Re-validate after a Hermes upgrade. The private session-env import may change between Hermes releases; if it breaks, follow Hermes/plugin compatibility guidance. |
| Skill not loading | Fresh session lacks project skill; `/jobquest` only initializes. | Trust the project root (`hermes skills trust`), verify `hermes skills list --source local`, start a fresh session in the project. A bare `/jobquest` does not authorize a workflow; provide an explicit workflow/task. |
| Candidate/preferences | YAML parse error; wrong `schema_version`; missing `job_search`/`discovery`; empty target roles/locations; planner adapter rejects config. | Correct the local file; do not overwrite with examples automatically. `schema_version: 1`; required mappings/keys; non-empty target roles/locations for a configured search. Use the prepare flow for authoritative validation; clarify conflicting facts rather than silently resolving them. |
| Resume | File not found; unsupported/empty/corrupted file; scanned PDF; permission denied; Resume Intelligence says unavailable. | Check path relative to project root or absolute, file existence/type, modes/ownership, supported format/text extraction. Re-export cleanly; OCR is not implemented. Restore the canonical private path. Do not substitute profile-only data. |
| Sheets OAuth/token | 401/403/404/410; token missing/expired/revoked; wrong client/redirect/scopes; refresh failure. | Re-run the manual project-owned OAuth flow with the Web client/`http://localhost:1`; verify token scope/0600/client binding; check spreadsheet ID/worksheet names. Do not fall back to Sheets/Gmail/global credentials or create a replacement automatically. If the failure persists, stop and report the blocker. |
| Sheets sync partial/error | Tracker updated but Run History failed; duplicate/ambiguous rows; unexpected v2/base mismatch; sync reports `Partial`/`PARTIAL`. | Inspect the tool output, Tracker/Run History, run ID/record, and auth state. Use the guarded recovery/`update_run_history_row` path or dry-run/inspection; do not blindly repeat consequential writes or delete history. Verify schema variant and user-managed fields. A clean sync is not completion. |
| Excel/artifact | Page-2 repair fails on headers/rows/merged cells; artifact hash/size/schema mismatch; attachment has no URL-verified rows; generic export not found. | Use explicit source/destination/audit paths; inspect the workbook sheets/headers/rows; for approved artifacts verify `reports/` path, regular/non-symlink, ≤25 MiB, SHA256, v2 32-column Tracker + Run Summary/Run ID/timestamp, and a final URL-verified recommendation. There is no generic export CLI; do not claim one. Back up the original before overwriting. |
| Gmail disabled/denied | `JOBQUEST_GMAIL_ENABLED` false; request/state disabled; per-run authorization false/omitted; invalid recipient/sender; cap/duplicate/content/artifact denial. | Check the four gates and the exact request/state/recipient. Unauthorized requests consume no intent/attempt; cap denials may consume an attempt. Do not infer authorization from a prior send/ledger/state. Reauthorize only with the approved flow; do not fall back to Sheets/global credentials. |
| Gmail uncertain/retry | Transport exception; missing/mismatched read-back; uncertain send; ledger blocked event; fourth attempt rejected. | Do not resend as a new run. Reconcile by send ID/run ID/report hash/message ID/attachment metadata. If no match, keep `Uncertain`/`Partial` and require manual reconciliation/reapproval. Never delete the ledger entry or resend the same run ID to force completion. The third attempt exhausts the pilot; a fourth is blocked. |
| Discovery/providers | No results; source blocked/unauthorized/quota-limited; Apify new run denied; paid execution/approval missing; coverage/yield low. | Check credentials/prerequisites, `allow_apify_execution`/collection flags, quotas/rate limits, and source capabilities. A completed no-result task is not adequate coverage. Expand/stop/pause per policy; report blocked sources/limitations. Do not purchase capacity/enable paid proxies/upgrade without approval. |
| Assessment finalization/reconciliation | Run not `Completed`; unresolved/remaining work; ledger/reconciliation not `COMPLETE`; missing committed-row readback; idempotency/one-correction rejection; continuation scope mismatch. | Inspect `jobquest_assessment_status`/`assessment.status`, run/checkpoint, work items/results, ledger/reconciliation, and committed-row readbacks. Resolve the specific missing work/readback; do not force status. Retry only after inspecting the prior result. A clean Sheets sync is not completion. |
| Reports/artifacts/page-2/checksum | Broken report link; wrong workbook row/sheet/schema; checksum sidecar mismatch; page-2 gap mapping incomplete; historical checkpoint stale. | Use the current report/artifact paths; verify hashes/schema/row counts; inspect the page-2 audit and corrected workbook. Do not treat historical checkpoints or old status documents as current readiness. Recalculate checksums from the final published files; do not alter historical reports/checksums without approval. |

### Safe recovery sequence

1. Stop and preserve evidence: exact error, command, run ID, timestamp, affected sheets/tables/artifacts, and any partial writes.
2. Check whether the failure is a read-only/config/auth issue or a partial write. Use `--dry-run`, `verify`, status/read-only queries, and file inspection before any write.
3. Take/verify a backup (PostgreSQL `pg_dump -Fc`, protected file/artifact copy) and, for a restore, test into a disposable database/workbook first.
4. Resolve the specific cause with approved changes; do not bypass authentication, quotas, caps, recipient controls or completion gates.
5. Re-run the smallest safe check (connectivity, structure, dry run, focused test) before rerunning the consequential step.
6. Verify final state with the read-back/status/checksum checks; report partial vs complete and any remaining blocker. Do not overwrite history or force success.
7. Record the resolution and any manual reconciliation in the approved run/report; do not claim live success from offline tests.

---

## Q. Safe change management, backups and release operations

### Backups and recovery

- Before any approved migration, schema change, restore or destructive operation, take a protected custom-format PostgreSQL dump outside the repository, using pgpass/secret management rather than a password in shell history. Example: `pg_dump -Fc -d "$JOBQUEST_DB_NAME" -f /protected/path/jobquest-pre-migration.dump`; inspect with `pg_restore --list`. Test restore into a separate disposable database with a fresh `migrate --check`, not over production. Do not use `--clean` without explicit authorization.
- A single `pg_dump` does not back up PostgreSQL roles/global objects; include them if the approved recovery plan requires them. Back up private configuration, tokens/pgpass (by copying with protected permissions, not by printing contents), reports/workbooks, and any local runtime state needed for recovery.
- Keep backups outside the repository with restrictive permissions; do not commit dumps, tokens, pgpass files, credentials or private resume/config. Test restores and document the recovery owner/approval.
- After a failed migration, rely on per-migration rollback, inspect `--check`/history, and use an approved forward fix or tested restore. Do not edit applied migrations or manually change checksum rows to force a pass.
- For Gmail uncertain/blocked outcomes, preserve the ledger/state and reconcile; do not delete ledger entries or resend the same run ID to force completion.

### Change management

- Treat application code, migrations, SQL, credentials, tokens, private configuration and validated artifacts as change-controlled. Do not modify them without the required approval, backup and review.
- Run migrations manually serialized; the migration runner has no advisory lock. The pipeline's per-run advisory lock does not guard migrations. Never run concurrent migration processes.
- `0002`–`0010` are forward-only; `0001_down` is destructive. Do not use `--downgrade` for normal operations. Prefer approved forward fixes or a tested restore.
- Keep candidate/preference/resume data private; do not commit or expose it. Back up private configuration before changes and restore from the backup if a change breaks the workflow.
- Review provider quotas/rate limits, paid/chargeable options, Apify execution/collection authorization, Google scopes/accounts, and Gmail recipient/sender/cap/duplicate/read-back controls before enabling anything.
- After changes, run the relevant offline/static checks and, for operational changes, the read-only connectivity/schema and controlled Sheets checks. Do not claim live integration verification from offline tests.

### Release operations

- Use versioned, reviewed changes and explicit approval for commits/tags/releases. The publication workflow preserves the existing commit groups and adds documentation separately; do not amend, rebase, reset, clean or force-push without separate authorization. Do not configure/modify GitHub remotes or push without approval.
- Preserve the original repository and its history; do not modify it as part of a publication/cleanup task. Keep uncommitted work intact unless explicitly directed otherwise.
- Verify the final file inventory, hashes/checksums, commit group contents, and that no excluded/audit artifacts or private data were reintroduced. Verify the original repository HEAD/working tree/manifest remain unchanged.
- For a release, include the setup manual, README link/update, known limitations, verification evidence (offline vs live), and a rollback/restore plan. Do not present a historical run or offline test as live-verified operational readiness.

---

## R. Quality, maintenance and configuration reference

### Quality gate

From the project root, after a clean checkout/installation:

```bash
uv sync --locked
uv run --locked pytest -q
uv run --locked pyright
uv run --locked python -m compileall -q scripts plugins tests
```

Expected: the offline suite passes (exact pass/skip counts depend on the revision and environment; the historical closure report records 1166 passed/35 skipped, while the current cleanup validation recorded 1166 passed/36 skipped in 297.70 seconds). Do not treat a green offline suite as live OAuth/Sheets/Gmail/database-write/discovery/pipeline verification. The offline suite uses synthetic fixtures/fakes and makes no live external calls.

Read-only integration/static checks:

```bash
hermes plugins validate /path/to/JobQuest/plugins/hermes
hermes plugins doctor /path/to/JobQuest/plugins/hermes
hermes plugins list --plain
```

Expected: plugin validation passes; doctor reports runtime discovery/manifest/import/registration with 12 tools and 0 hooks; the private session-env import warning is a compatibility note, not automatically a failure. Reference-pack/manifest validation should report no errors and a valid stage packet; `hermes plugins validate` does not validate the JobQuest reference manifest. Verify local Markdown links and commands against the implementation/help; check that no actual resume content, credentials, tokens, pgpass contents or private absolute paths are present. A setup manual that contains a secret or actual resume content is invalid regardless of test results.

Do not run live OAuth/Sheets/Gmail/discovery/database-write operations during the documentation validation unless separately approved. If you do, label them as live-verified with the exact environment/time/approval, not as inferred from offline tests.

### Configuration reference

| File/setting | Key purpose | Notes |
|---|---|---|
| `config/local/candidate.yaml` | Candidate profile: `schema_version: 1`, `candidate.name`, `candidate.resume` (`text`/`provider`/`path`/`file_path`/`file_id`/`id`/`format`), background education/professional history/career gaps, technical capabilities/skills/projects/certifications, supplementary information, career interests, additional context. | Private/ignored; examples are templates; actual resume content is primary evidence; profile data is supplementary. |
| `config/local/preferences.yaml` | `schema_version: 1`, `job_search` (roles, skills, locations, work arrangements, employment types, experience, industries, compensation, additional requirements), `discovery` (configured search, resume-driven, market research, career exploration), `evaluation`, `reporting` flags. | Required mappings/non-empty target roles/locations for a configured search; examples are placeholders. |
| `config/local/sheets.json` | `google_sheets.spreadsheet_id`, `tracker_sheet: "Tracker"`, `run_history_sheet: "Run History"`. | Private/ignored; blank example ID is not operational; normal runs use the existing spreadsheet, never create a replacement. |
| `.env`/environment | `JOBQUEST_DB_*`/`JOBQUEST_DATABASE_URL`/`PGPASSFILE`, `JOBQUEST_PERSISTENCE`, `JOBQUEST_PLUGIN_ROOT`, `JOBQUEST_PG_FILE`, Google OAuth/Gmail variables, provider API keys, Apify flags. | The JSON CLI/plugin loads `.env`; runner/migrate do not. Existing environment wins. Secrets are private/0600/outside the repo. |
| `config/examples/candidate.example.yaml`, `preferences.example.yaml`, `sheets.example.json` | Schema/templates. | Templates, not operational configurations. |
| `data/resume/current_resume.docx` | Canonical local resume. | Private 700/600; supported `.txt`/`.text`/`.md`/`.docx`/text-based PDF; no OCR; scanned PDFs fail closed. |
| `migrations/0001_*.sql`–`0010_*.sql` | Schema versions/order. | `0001` has a destructive down; `0002`–`0010` forward-only; no advisory lock; per-migration transaction; checksums in `schema_migrations`. |
| `plugins/hermes/plugin.yaml`, `__init__.py`, `tools.py`, `schemas.py` | Native plugin manifest/registration/bridge/schemas; 12 tools. | `JOBQUEST_PLUGIN_ROOT` for installed copies; `JOBQUEST_DATABASE_URL`/`JOBQUEST_PG_FILE` session bridge; no Gateway required. |
| `.agents/skills/jobquest/SKILL.md` and `references/` | Project skill/operational guidance. | `/jobquest` alone initializes/asks; it does not authorize a workflow. Trust the project root. |
| `reports/`, `.jobquest/` | Historical/artifact reports and local runtime/offline state. | `.jobquest/` is local/ignored in normal use; operational state is PostgreSQL. Artifacts are not authoritative over PostgreSQL/Sheets. |

### Maintenance

- Check migrations/`schema_migrations` after schema changes; keep `0001`–`0010` present and checksums consistent. Do not edit applied migrations or history. Use approved forward fixes or tested restores; do not use downgrade.
- Re-validate OAuth/token/client/redirect/scopes after Google client or Hermes changes; reauthorize manually if the token is missing/expired/revoked or the binding is wrong. Do not fall back to another credential.
- Verify Sheets spreadsheet/worksheet/schema variants after any template/workbook change; production remains base 22/20 unless explicitly approved. Do not migrate production to v2 without approval.
- Monitor provider quotas/rate limits, Apify execution/collection flags, paid/chargeable options, and Google/Gmail caps/ledger counts. Do not purchase capacity/enable paid proxies/upgrade without approval.
- Rotate/revoke credentials and tokens when personnel/access changes; keep 0600 permissions and outside the repository. Preserve least privilege and connection limits.
- Validate report/workbook/artifact schemas, hashes, Run Summary/Run ID/timestamp, and page-2 audits before delivery/use. Regenerate only through supported paths; back up originals.
- Keep the actual resume private and out of commits/reports/logs. Review any `current_resume.docx` reference for generic correctness without exposing content.
- Track version compatibility (Python 3.14+, PostgreSQL 17, Hermes/plugin/skill versions). Re-run plugin/skill validation and reference manifest checks after upgrades.

### Known limitations / documentation discrepancies

- The implementation is authoritative over historical/superseded documents. `docs/developer/jobquest-v1-runner.md` documents migrations `0001`–`0010` and schema `0010`; `docs/developer/cli-contract.md` enumerates all 16 current operations, including `database.health`, assessment, Resume Intelligence, and Employer Intelligence persistence; `.agents/skills/jobquest/references/configuration.md` lists the 12 registered tools. README status text has historically recorded production at `0004` and says it was not freshly checked; that is a historical snapshot, not current readiness.
- No live OAuth/Sheets/Gmail/DB-write/discovery/pipeline verification was performed in this manual's validation. Offline tests use fakes/fixtures. Do not claim live success from them. Adzuna is supported but not live-verified. Live OCR/live research/fetch/live Google Drive retrieval are gaps.
- There is no OCR implementation; scanned/image-only PDFs fail closed. There is no separate generic Excel export CLI; Gmail attachment generation and the page-2 repair are the supported Excel paths. There is no Gmail send CLI and no separate employer-intelligence CLI; use the runner/assessment/JSON operations.
- The downgrade CLI has an implementation defect (`--downgrade` argument handling) and current schema `0010` has no down migration. Do not use downgrade.
- PostgreSQL 17 is documented as mandatory but the connection/health code reports the server version rather than explicitly rejecting a non-17 server. Verify the actual server version separately.
- The historical checkpoint snapshot retains a stale 18/Partial projection; authoritative records/Run History reflect the bounded 20-opportunity run (20 terminal/19 detailed, all `INSUFFICIENT_INFORMATION`). Do not use the stale checkpoint as current readiness.
- README's earlier wording is superseded. Google Sheets is REQUIRED for full operational readiness; the standalone runner may omit it for isolated evaluation/test only. Excel is OPTIONAL, ON DEMAND. Gmail is OPTIONAL, ON DEMAND, disabled by default, and approval-gated.

---

## S. Command reference and documentation

### Environment/install/migration

```bash
cd /path/to/JobQuest
uv sync --locked
uv run --locked python -m scripts.jobquest_run --help
uv run --locked python -m scripts.jobquest_sheets --help
uv run --locked python -c 'import scripts.jobquest_cli, scripts.jobquest_db, scripts.resume_access; print("imports ok")'

uv run --locked python -m scripts.migrate --check
uv run --locked python -m scripts.migrate --dry-run
uv run --locked python -m scripts.migrate
```

The JSON CLI itself is `uv run jobquest` with one JSON request on stdin. It has no `--help`/`--version`. Read-only health request:

```bash
printf '%s\n' '{"version":1,"operation":"database.health","payload":{}}' |
  uv run jobquest
```

`database.health` requires a nonempty `JOBQUEST_DATABASE_URL` and an absolute existing `PGPASSFILE`; it rejects JSON persistence and DSNs with password/passfile/service/servicefile options and requires a database name. It does not use discrete settings. For normal standalone CLI/runner/migration use, export `JOBQUEST_DB_*` or `JOBQUEST_DATABASE_URL` plus `PGPASSFILE`; `.env` is not loaded by the runner/migrate.

### Google Sheets

```bash
uv run --locked python scripts/jobquest_sheets.py verify
uv run --locked python scripts/jobquest_sheets.py sync --dry-run opportunities.json run_record.json
uv run --locked python scripts/jobquest_sheets.py sync opportunities.json run_record.json
uv run --locked python scripts/jobquest_sheets.py upsert opportunities.json
uv run --locked python scripts/jobquest_sheets.py run-history run_record.json
uv run --locked python scripts/jobquest_sheets.py init \
  --config config/local/sheets.json \
  --tracker-variant base --run-variant base
uv run --locked python scripts/jobquest_sheets.py create \
  --title "JobQuest Tracker" \
  --tracker-sheet Tracker --run-history-sheet "Run History" \
  --tracker-variant base --run-variant base \
  --confirm-create-new-spreadsheet
```

Normal commands use `config/local/sheets.json`; overrides require the approved `--allow-spreadsheet-override` for test/init. `verify` prints `verify: OK` on success. `sync` upserts Tracker and appends Run History; `upsert` does not write Run History; `run-history` appends one record. `init` writes headers/formatting to an existing/empty worksheet; `create` is the only creation path and requires `--confirm-create-new-spreadsheet`.

### Resume/config/reference pack/tests

```bash
uv run --locked python - <<'PY'
import yaml
for path in ("config/local/candidate.yaml", "config/local/preferences.yaml"):
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    print(path, data.get("schema_version"), sorted(data))
PY

uv run --locked python - <<'PY'
from scripts.resume_access import load_resume_file
result = load_resume_file("data/resume/current_resume.docx")
print(result.status)
print(result.input_format)
print(result.identity.name if result.identity else None)
PY

uv run --locked python - <<'PY'
from scripts.reference_pack import build_reference_pack, validate_manifest
from pathlib import Path
root = Path("/path/to/JobQuest")
manifest = root / "references" / "manifest.yaml"
print("manifest_errors:", validate_manifest(manifest))
pack = build_reference_pack(manifest, "l1", root=root)
print("stage_validated:", pack.validated())
print("sections:", len(pack.sections))
PY

uv run --locked pytest -q
uv run --locked pyright
uv run --locked python -m compileall -q scripts plugins tests
```

### Hermes/plugin/skill

```bash
hermes --version
hermes plugins validate /path/to/JobQuest/plugins/hermes
hermes plugins doctor /path/to/JobQuest/plugins/hermes
hermes plugins list --plain
hermes plugins install /path/to/JobQuest/plugins/hermes --no-enable   # with approval
hermes plugins enable jobquest                                        # with approval
hermes skills trust /path/to/JobQuest
hermes skills list --source local
```

`hermes skills list --source local` lists installed skills; the project skill is loaded from `.agents/skills/jobquest/SKILL.md` when a session starts in the JobQuest checkout. If it is not loaded, trust the project root and start a fresh session. For an installed plugin outside the checkout, set `JOBQUEST_PLUGIN_ROOT` to the repository root. The plugin bridge requires session-bound `JOBQUEST_DATABASE_URL` and an absolute readable `JOBQUEST_PG_FILE` (mapped to `PGPASSFILE`). No Gateway is required.

### JSON CLI operations and runner

The JSON CLI supports these operations (one request per invocation, version 1):

`planner.initial`, `planner.expand`, `discovery.execute`, `assessment.prepare`, `assessment.submit`, `assessment.submit_continuation`, `assessment.status`, `assessment.finalize`, `assessment.reporting_sync`, `assessment.protect`, `career_decision_support.report`, `employer_intelligence.persist`, `resume.prepare`, `resume.submit`, `resume.readback`, and `database.health`.

The standalone runner `scripts/jobquest_run.py` accepts `--request-json <file>` or stdin; it executes one pipeline request and does not perform discovery. Malformed/config/runtime failures are returned as JSON with its own exit codes; the JSON CLI exits `2` for invalid request, `3` for unsupported operation, and `5` for unexpected internal error. The `jobquest` console script is not a conversational/CLI-help interface.

Gmail: there is no Gmail CLI. Use the runner request with `reporting.gmail_enabled`, `reporting.gmail_state_path`, `reporting.gmail_run_number`, `reporting.gmail_send_authorized`, and optional `reporting.gmail_artifact`; the JSON CLI exposes `reporting.gmail_dry_run` with a state path and positive run number. Dry runs require the global kill switch but not per-run authorization and write no ledger/state. Live sends require all gates and explicit per-run approval. Do not use Gmail merely to complete a run.

### Documentation and authoritative sources

- `docs/developer/cli-contract.md` — CLI operations/config/response contracts; enumerates all 16 current operations.
- `docs/developer/jobquest-v1-runner.md` — runner interface/execution; documents migrations `0001`–`0010` and schema `0010`.
- `docs/integrations/jobquest-google-workspace-credentials.md` — Google OAuth/Sheets configuration/manual authorization.
- `docs/integrations/jobquest-v1-gmail-api.md` — Gmail transport, activation gates, caps, reauthorization, artifacts/read-back.
- `docs/developer/assessment-completion-and-operations.md` — current architecture/operations, invariants, canonical outcomes, finalization gates, recovery, dimensions.
- `docs/developer/source-adapter-contracts.md` — job-source interfaces/provider behavior.
- `.agents/skills/jobquest/SKILL.md` and `references/` — workflow guidance; configuration/discovery/evaluation/employer/Resume Intelligence/reporting references.
- `config/examples/` — candidate/preference/Sheets templates.
- `scripts/` — authoritative implementation; `scripts/jobquest_cli.py`, `scripts/jobquest_db.py`, `scripts/migrate.py`, `scripts/google_workspace.py`, `scripts/jobquest_sheets.py`, `scripts/jobquest_run.py`, `scripts/resume_access.py`, `scripts/gmail_workbook.py`, `scripts/maintenance/page2_gap_mapping_fix.py`.
- `tests/` — offline/unit/integration tests; `uv run --locked pytest -q` is the quality gate.
- `reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md` — historical closure evidence and limitations; not a claim about your current setup.
- `README.md` — product overview/setup link; the implementation and current operations guides are authoritative where they conflict.

---

## Dedicated section — Hermes setup flow, approval gates, quality gate, README integration, validation, publication/Git boundaries and stop condition

This section is for the publication owner/maintainer and for an end user following the Hermes-guided setup. It is not a live deployment record.

### D.1 Hermes setup flow

1. Obtain the public repository, start Hermes from the JobQuest root, and read `SETUP.md`. Inspect the machine: Python 3.14+, `uv`, Git, PostgreSQL 17/`psql`/`pg_dump`/`pg_restore`, Hermes, and the project layout.
2. Install/verify Hermes; validate the plugin and skill; install/enable the plugin only with approval; trust the project skill; configure `JOBQUEST_PLUGIN_ROOT`, `JOBQUEST_DATABASE_URL` and an absolute readable `JOBQUEST_PG_FILE`; validate the reference manifest and a stage packet. No Gateway is required.
3. Create/verify the dedicated PostgreSQL role/database and a protected backup; apply migrations `0001`–`0010` only after approval/backup; run `--check`, the read-only schema/connectivity check, and permission checks. Do not use an administrator connection or `SET ROLE`.
4. Create `config/local/candidate.yaml`/`preferences.yaml` from the examples; place the user's private resume at `data/resume/current_resume.docx` (or a supported alternative); create `config/local/sheets.json` for the existing spreadsheet; configure provider credentials and Apify execution/collection flags.
5. Run the quality gate. Do not run live OAuth/Sheets/Gmail/discovery/database writes during documentation validation unless separately approved.
6. Run the first workflow with explicit approvals; verify PostgreSQL persistence and Google Sheets synchronisation; treat Excel/Gmail as optional/on-demand. Verify final outcomes, ledger/reconciliation, committed-row readbacks, and Run History. A clean sync is not full completion.
7. Stop and report any blocker. Do not declare full operational readiness without PostgreSQL persistence and Sheets synchronisation.

Key commands are in sections B/C/D/E/F/G/H/L/S. In particular: `hermes plugins validate`/`doctor`/`list`/`capabilities`, `hermes skills trust`/`skills list`, `uv run --locked python -m scripts.migrate --check`, the `database.health`/schema snippet, `uv run --locked python scripts/jobquest_sheets.py verify`, `uv run --locked pytest -q`, `uv run --locked pyright`, and the reference-pack/manifest check.

### D.2 Approval gates

- PostgreSQL role/database creation, migrations, destructive recovery/downgrade, and restores.
- Installing/enabling the Hermes plugin or trusting the project skill where policy requires it.
- Google OAuth consent/reauthorization and any Sheets create/init/override/write.
- Enabling Gmail, approving a recipient/attachment, and any live send.
- Paid Apify Actor execution, paid proxies/capacity, or other chargeable provider actions.
- Commits, tags, remotes, pushes, amend/reset/clean/cleanup, or any change to the original repository.

Approval is per action/run and is not inferred from configuration, a prior send/ledger/state, or an earlier successful run.

### D.3 Quality gate and validation record

Run from the project root:

```bash
uv sync --locked
uv run --locked pytest -q
uv run --locked pyright
uv run --locked python -m compileall -q scripts plugins tests
hermes plugins validate /path/to/JobQuest/plugins/hermes
hermes plugins doctor /path/to/JobQuest/plugins/hermes
uv run --locked python - <<'PY'
from scripts.reference_pack import build_reference_pack, validate_manifest
from pathlib import Path
root = Path('/path/to/JobQuest')
manifest = root / 'references' / 'manifest.yaml'
print('manifest_errors:', validate_manifest(manifest))
pack = build_reference_pack(manifest, 'l1', root=root)
print('stage_validated:', pack.validated())
print('sections:', len(pack.sections))
PY
```

Validation record for this manual (current run):

- `uv run --locked pytest -q`: **1166 passed, 36 skipped** (297.70s; database DSNs and live provider credentials unset). The historical closure report records 1166 passed/35 skipped for its earlier validation. Do not treat the historical count as current.
- `uv run --locked pyright`: **0 errors, 0 warnings, 0 informations**.
- `compileall`: **OK** for `scripts plugins tests`.
- `hermes plugins validate`: **passed**, with the expected private-core-import compatibility warning at `tools.py:62`.
- `hermes plugins doctor`: **12 tools, 0 hooks**.
- Reference manifest: **no errors**; `l1` stage **validated**, **231 sections**.
- No live OAuth/Sheets/Gmail/database-write/discovery/pipeline action was performed. These are offline/read-only validation results, not live-verified integration results.

Re-run the quality gate after any edit. If a check fails, stop and report; do not edit tests/checksums/reference hashes or force a pass. Verify local Markdown links/commands and scan for secrets, actual resume content, private absolute paths, and excluded/audit artifacts. A setup manual containing a secret or actual resume content is invalid.

### D.4 README integration

The README must include a prominent first-time setup link to `SETUP.md`, a required/optional classification table, the canonical resume path plus the generic placeholder note, and consistent statements that:
- PostgreSQL and Google Sheets are REQUIRED for full operational readiness.
- Excel is OPTIONAL, ON DEMAND; workbook generation is not mandatory.
- Gmail is OPTIONAL, ON DEMAND, disabled by default, and requires explicit per-run approval.
- The standalone runner may omit Sheets for isolated evaluation/test only; that is not full operational readiness.
- The canonical resume is `data/resume/current_resume.docx`; `data/resume/example.resume.txt` is a generic public placeholder, not the actual resume.
- There is no contradictory "Sheets optional" or "Excel mandatory" statement.

The README is revised in the working tree as part of this cleanup. It must include a prominent first-time setup link to `SETUP.md`, the required/optional classification, the canonical resume path plus the generic placeholder note, the mandatory core-workflow resume requirement and degraded-fallback distinction, the Hermes follow-SETUP prompt, and the updated documentation index with archive labels. Do not reintroduce historical status as current readiness. The README is not yet committed; no commit or push has occurred.

Publication inventory: the baseline publication was 188 tracked files. This cleanup preserves the 20-commit publication history on `main` and applies an uncommitted working-tree revision to `release/2026-12-26`; the final tracked-file count is recorded in the final report. Do not treat the pre-cleanup 188-file count as the post-cleanup inventory.

### D.5 Publication and Git boundaries

- Target repository: the publication checkout (for example, `/path/to/JobQuest-publication`). The original repository (`/path/to/JobQuest`, or your upstream/local copy) must remain untouched; do not modify its history, working tree, excluded files, or configuration.
- The publication repository preserves its 20-commit publication history on `main` at `8f1fafe68ce401be920d8644c6eb5b76d05eb5bb` and, for this cleanup, the target `release/2026-12-26` at `6f222317223f2c62c17ae6243127d975288f5dc1` (the GitHub release/import commit with the original 84-commit history and one import commit). The baseline release tree is the same 188-file publication snapshot. This cleanup applies uncommitted working-tree changes to `release/2026-12-26`; it does not commit, push, amend, reset, clean, create branches, tags or GitHub releases. The final tracked-file count is recorded in the final report.
- Keep `LICENSE` copyright author metadata unchanged. Do not reintroduce excluded D1 audit JSON references or excluded audit artifacts. Do not expose actual resume content or private configuration.
- If a finding cannot be safely corrected without changing functionality or removing valid historical evidence, leave it unchanged and explain why in the final report. Documentation/implementation disagreements are resolved in favour of the implementation, with the historical/superseded document clearly labelled.
- Verify the final file inventory, hashes/checksums, commit-group contents, README link/classification, and that the original repository HEAD/working tree/manifest remain unchanged. Do not configure or modify GitHub.

### D.6 Final report and stop condition

The final report must list every correction, remaining exception, final file/group counts, verification results (including the actual pytest/Pyright/compileall/plugin/reference-pack outcomes), and confirmation that the original repository remains untouched. It must distinguish **implemented**, **offline-tested**, **live-verified**, and **not live-verified**; it must not imply live OAuth/Sheets/Gmail/database-write/discovery/pipeline verification from offline tests. If a live operation was performed, record the exact environment/time/approval and mark it live-verified.

**Stop condition:** after writing and validating `SETUP.md`, the documentation, script relocations, manifest updates and working-tree cleanup, stop and wait for explicit approval before creating any commits, configuring remotes, pushing, or making destructive cleanup changes. This cleanup includes `README.md`, `SETUP.md`, the reorganised `docs/`, moved scripts/tests, manifest hash updates, and report curation; none of it is committed or pushed. Do not commit, push or modify the original repository unless separately authorised.