# JobQuest

JobQuest is a candidate-focused career-discovery and evaluation assistant. It helps a candidate understand their professional value, find roles beyond a narrow search path, assess contextual fit, and make an informed decision about which opportunities are worth reviewing.

The intended scope is discovery, screening, contextual evaluation, employer research, URL verification, and a reporting/tracker workflow. JobQuest is not an application-submission system, a recruiter outreach tool, or an automatic hiring decision engine. It does not send applications, contact recruiters, or change candidate profiles.

This documentation describes the implementation as it exists after the production PostgreSQL migrations were applied and schema-verified on 2026-12-14. No live full pipeline was run during this documentation closure; the production database remains schema-verified but was not used for a live discovery-to-evaluation-to-reporting run.

## Operation through Hermes Agent

JobQuest is designed to operate through the Hermes Agent. Hermes provides the agent runtime, tool orchestration, and model selection; JobQuest provides its domain capabilities for discovery, screening, evaluation, verification, and reporting. The JobQuest Hermes plugin and project skill expose those capabilities to Hermes, while Hermes remains responsible for the surrounding agent session and tool loop.

The selected Hermes/Nous proxy architecture is unchanged. The runner uses the existing managed local Hermes Nous proxy (`hermes proxy start --provider nous` on `127.0.0.1:8645`) for the built-in L2/evaluation handlers; the model comes from the existing Hermes configuration, currently `upstage/solar-mini-4-5:free`. JobQuest does not select a provider, model, endpoint credential, or fallback model.

## Contents

- [What JobQuest does](#what-jobquest-does)
- [Operation through Hermes Agent](#operation-through-hermes-agent)
- [Fresh local installation](#fresh-local-installation)
- [PostgreSQL and migrations](#postgresql-and-migrations)
- [Hermes plugin, skill, and normal workflow](#hermes-plugin-skill-and-normal-workflow)
- [Discovery](#discovery)
- [Evaluation and research](#evaluation-and-research)
- [Reporting, Google Sheets, and Gmail](#reporting-google-sheets-and-gmail)
- [Current limitations and safety boundaries](#current-limitations-and-safety-boundaries)
- [Source of truth and further reading](#source-of-truth-and-further-reading)

## What JobQuest does

JobQuest is designed around a candidate's real evidence rather than keyword matching alone. A normal conceptual workflow is:

1. **Discovery** — use the candidate's target roles, skills, locations, work preferences, career interests, and resume to plan searches across enabled providers.
2. **Collection** — execute provider searches or collect previously started Apify Actor runs; normalize records; deduplicate; preserve provenance; maintain execution state for resume.
3. **Screening** — apply deterministic hard rules and configured eligibility logic; produce `Retain`, `Exclude`, `Defer`, or `Not Evaluated` outcomes. Excluded or deferred outcomes must use authorized reasons.
4. **Evaluation** — use contextual LLM-based assessment to compare the candidate's professional/project/education/certification evidence against the job's mandatory, preferred, and desirable requirements. Produce a recommendation with evidence, confidence, and uncertainty.
5. **Research and verification** — gather focused employer/flexibility evidence when triggered and verify job URLs/access according to the mandatory/optional rules.
6. **Reporting** — update the Google Sheets tracker and Run History, optionally generate an Excel report, and optionally send a curated Gmail report under the approved pilot controls.

The output is a set of candidate-relevant opportunities and assessments for human review. JobQuest does not decide that a candidate should apply, and it does not claim that an application would succeed.

### Scope boundaries

- JobQuest does not submit applications, message recruiters/employers, or create accounts.
- JobQuest does not modify the candidate profile or preferences during a run.
- JobQuest does not bypass provider authentication, quotas, paid-actor options, or approval gates.
- JobQuest does not treat a source search as successful when execution did not occur.
- JobQuest does not fabricate evidence or infer an evaluation from missing data.
- JobQuest does not claim comprehensive coverage when a source was unavailable or a task was blocked.

## Fresh local installation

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
- PostgreSQL server and database provisioning: install/configure PostgreSQL 17 and create the least-privilege role/database if they do not exist; this is separate from application dependencies.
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

Adzuna credentials and adapter support exist (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`), but the example planner has Adzuna disabled by default and it is not live-verified. Enabling it requires separate configuration/authorization and a controlled run; a configured source is not evidence of a successful search.

The search-planner example at `config/examples/search-planner.json` declares these source IDs and capabilities. Enable/disable sources and set query/location limits there. A source may be enabled in the planner but unavailable if credentials or prerequisites are missing; report that as an availability/configuration issue, not a successful search.

The managed LLM uses the existing Hermes proxy, not a JobQuest API key:

```dotenv
JOBQUEST_HERMES_PROXY_URL=http://127.0.0.1:8645/v1
```

When the built-in `hermes_proxy` handlers are selected, the runner starts and stops the local Hermes Nous proxy with `hermes proxy start --provider nous` for an operational run. The model comes from the existing Hermes configuration; the current fixed selection is `upstage/solar-mini-4-5:free`. JobQuest does not select a provider, model, endpoint credential, or fallback model.

See `docs/cli-contract.md` for the JSON CLI and Apify execution/collection permissions.

### 4. Configure PostgreSQL and migrations

For a fresh local operational database, create the least-privilege role and database if they do not already exist. Do not overwrite or reuse an existing production role/database. As a PostgreSQL administrator, an example is:

```sql
CREATE ROLE jobquest LOGIN
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 10;

CREATE DATABASE jobquest
  OWNER jobquest
  ENCODING 'UTF8'
  LC_COLLATE 'en_US.UTF-8'
  LC_CTYPE 'en_US.UTF-8'
  TEMPLATE template0
  CONNECTION LIMIT 10;
```

Set the role password interactively (`\password jobquest`) so it is not written to shell history or command-line arguments. The application role must not be a superuser or have creation/bypass privileges. The production role/database already exists and is provisioned with these restrictions; do not recreate them.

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

For controlled one-at-a-time production execution, use the same runner with a temporary, version-scoped migration directory outside the repository containing only the target `.sql` file (a symlink to the repository file is sufficient), and verify the history/checksum after each version. For example, for `0001`:

```bash
mkdir -p /tmp/jobquest-migration-0001
ln -s <jobquest-repo>/migrations/0001_init.sql /tmp/jobquest-migration-0001/0001_init.sql
uv run --locked python -m scripts.migrate --directory /tmp/jobquest-migration-0001
```

Do not edit `migrate.py` or the SQL to work around this, and clean up the temporary directory afterward. Never run two migration processes concurrently; the runner has no advisory lock. The runner applies all pending versions in one invocation when using the repository migration directory.

The production database is already at version `0003`. Do not rerun migrations against it as a routine step. The applied workflow is forward-only: `0002` and `0003` have no down files. The runner has a destructive `--downgrade` path that requires explicit confirmation and a matching `<version>_down.sql`; do not use it for normal operations. Use backup/restore or an approved recovery plan instead. `0001_init.sql` is immutable once applied, `0002` is a forward-only FK hardening migration, and `0003` makes the screening supersession columns nullable and adds invariants. Back up before any future migration or recovery operation.

Current production state (2026-12-14): `0001`, `0002`, and `0003` are recorded exactly once with approved checksums; `applied_by` is `jobquest`. The schema has 25 total tables (24 application tables plus `schema_migrations`), 26 validated RESTRICT foreign keys, 10 partial unique indexes, three validated `0003` CHECK invariants, nullable `superseded_by` columns with no defaults, and the three obsolete superseded-by sequences absent. All 24 application tables are empty. The application-role loader/connection path works read-only and returns `('jobquest', 'jobquest', 3, 0)`. See `docs/jobquest-v1-implementation-status.md` §8c for the full verification record.

Backups and recovery: for example, on the original host the pre-migration database backup was `/var/backups/jobquest-pre-migration-20261213T201102Z` and the globals backup was `/var/backups/jobquest-globals.AewNc1/globals.sql`. These are environment-specific examples/local deployment paths, not portable paths. The approved restore drill was completed. Direct re-read of these backups requires PostgreSQL administrator access. Recovery procedures must be reviewed and authorized before use; do not restore over the production database without an approved plan.

### 5. Verify the installation

```bash
uv run --locked python -m scripts.migrate --check
uv run --locked pytest -q
```

The current full offline suite is `696 passed in 20.66s` with runtime Google libraries (no skips). The default suite uses synthetic fixtures/fakes and does not make live provider/LLM/URL/research/Sheets/Gmail calls. `migrate.py --check` must report `migration check: OK` and exit 0 when the production schema is at `0003`.

For application connectivity, use the application-role loader/connection path (not an administrator connection). The current read-only result is `jobquest|jobquest|3|0`: authenticated `jobquest`, database `jobquest`, three migration rows, zero opportunities. A live full pipeline is not required for this check.

## Hermes plugin, skill, and normal workflow

### Plugin installation and registration

The JobQuest Hermes plugin lives in `plugins/hermes` and provides three tools:

- `jobquest_search` — starts an initial discovery cycle; saves execution state for later resume/expand. New Apify Actor executions are disabled by default; set `allow_apify_execution=true` only with explicit user authorization.
- `jobquest_resume` — collects eligible previously started Apify runs; it does not start new runs or create new plans. Collection is enabled by default (`allow_apify_collection=true`) and can be disabled independently.
- `jobquest_expand` — creates and executes an adaptive expansion plan from saved execution state/observations; new Apify executions are disabled by default.

In this workspace the plugin directory is linked into Hermes' plugin directory:

```text
~/.hermes/plugins/jobquest -> <jobquest-repo>/plugins/hermes
```

Verify the installed plugin without modifying it:

```bash
hermes plugins doctor jobquest
hermes plugins list
```

The plugin doctor reports the `jobquest` 0.1.0 standalone plugin, runtime discovery/import/registration OK, and three registered tools. Enable it if your Hermes setup does not already have it enabled:

```bash
hermes plugins enable jobquest
```

The plugin manifest is `plugins/hermes/plugin.yaml`. The plugin registration code is `plugins/hermes/__init__.py`; the tool implementations are in `plugins/hermes/tools.py`.

### Skill location and activation

The workflow manual is the project skill:

```text
.agents/skills/jobquest/SKILL.md
```

with detailed references under `.agents/skills/jobquest/references/`. In this workspace the skill is project-scoped; there is no separate copy in `~/.hermes/skills/jobquest`. Hermes loads project skills from the repository when working in the JobQuest project. If a new session does not load the project skill, trust the project root:

```bash
hermes skills trust
```

Then verify the skill list/instructions in a fresh session. Do not duplicate or fork the skill manually; use the repository copy and keep its reference hashes consistent.

The skill's §9 lists the authoritative reference documents for configuration, discovery, evaluation, employer research, resume intelligence, reporting, and safety. The plugin tools are discovery-only; they do not replace the full evaluation/reporting pipeline.

### Normal JobQuest usage through Hermes

A discovery-only flow is:

1. Ask Hermes to run `jobquest_search` with the configured candidate/preferences. It plans initial searches, executes eligible provider tasks, and saves execution state/observations.
2. Use `jobquest_resume` to collect eligible previously started Apify runs, or `jobquest_expand` to create/execute adaptive expansion searches. New paid Apify executions remain opt-in.
3. Review the returned jobs/summary/pending/failed/blocked/observations. Treat `jobs` as raw listings, not screened/evaluated decisions.
4. For a full operational run, invoke the standalone runner (`scripts/jobquest_run.py`) with the raw listings and explicit candidate/preferences/manifest/config/evidence. The runner builds a shared PostgreSQL dependency set, enforces operational L2/evaluation handlers, and calls `run_pipeline()`.
5. Review the pipeline result and reporting status. Gmail remains disabled unless explicitly activated under the approved pilot.

The runner supports the built-in Hermes proxy handlers:

```json
{"handlers": {"l2": "hermes_proxy", "evaluation": "hermes_proxy"}}
```

For an operational run it starts the local Hermes Nous proxy on `127.0.0.1:8645`, waits for its authenticated health endpoint, builds the handlers, sends prompts through the OpenAI-compatible endpoint, and stops the proxy in a `finally` block. The proxy carries the existing Hermes OAuth credential; JobQuest sends no API key, receives no credential, and stores none. The runner refuses to bind an occupied port, never adopts an unmanaged proxy, and reports failure if cleanup leaves the port bound. The model is read from the existing Hermes configuration (`hermes config get model.default`); the current fixed selection is `upstage/solar-mini-4-5:free`.

See `docs/jobquest-v1-runner.md` for the request schema, exit codes, adapter options, proxy lifecycle, and limitations. See `docs/cli-contract.md` for the JSON CLI boundary and provider credentials.

## Discovery

### Planning and execution

The adaptive search planner turns candidate/preferences and the search-policy configuration into source-specific tasks. `scripts/adaptive_search_planner.py` is the authoritative planning implementation; it creates tasks but does not execute external searches. After execution, observations are used to decide whether to expand coverage, try alternative terms, continue pagination, or stop. Coverage is distinct from execution status: a completed task that returned no results is not evidence of adequate coverage.

### Provider roles and permissions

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

### Collection, resume, and expansion

- New listings are normalized and retained with source provenance; retries use ingest keys, and genuine re-retrievals/new content can produce new rows.
- Deduplication uses canonical URLs and identity evidence; ambiguous near-duplicates remain visible and block completion until resolved.
- Execution state persists task status, provider metadata, observations, and pending/failed/blocked work. `jobquest_resume` collects eligible existing work; it does not start new plans or new Actor runs.
- Expansion uses coverage gaps and relevant-job yield, not raw volume. If a source is unavailable, a quota is exhausted, an Actor is unauthorized, or an implementation is missing, the affected task is blocked/preserved and the coverage limitation is reported.
- Never silently purchase additional capacity, enable paid proxies, or upgrade a service.

### API credentials and cost boundaries

Provider credentials are read from the environment by the Python runtime. They must not be supplied by Hermes in JSON request payloads, copied into task metadata, logged, or committed. Missing credentials should produce a blocked/unavailable task with a clear reason, not a fabricated success. See `docs/source-adapter-contracts.md` for the common adapter interface, result/error contracts, pagination, normalization, retry/idempotency, and resource safeguards.

## Evaluation and research

### Contextual assessment

Evaluation uses the candidate's full profile evidence (professional history, projects, skills, education, certifications, internships, achievements, transferable skills, and additional context) against the job's explicit and inferred requirements. The evaluation policy requires evidence, distinguishes mandatory/preferred/desirable requirements, assesses equivalent experience and transferable skills, considers career gaps in context, explains skill gaps, and discloses uncertainty.

The assessment is separated from candidate confidence and from any application decision. A recommendation (`Recommended`, `Further Review`, `Not Recommended`, or `Not Established`) is not an application decision. A failed/pending/invalid evaluation is `Not Evaluated` or `Blocked`, not a completed `Defer`/`Retain`. A valid `Defer` is completed screening and does not automatically make the run Partial.

Deterministic L1 hard rules and prohibited-reason guardrails run before/around LLM evaluation. Prohibited automatic exclusions include advertised experience alone, Senior/Lead/Architect titles alone, missing technology/skill alone, missing salary alone, and incomplete/ambiguous descriptions alone. `Not Suitable` is reserved for a conclusive mandatory eligibility barrier unless a documented, approved broader mismatch/substantial-conflict route is explicitly enabled; the broader route is deferred.

### Employer research and ranking

Triggered employer research gathers focused evidence about the employer/flexibility; it is not a generic web crawl. Research records must be attributed, tied to the opportunity, and distinguished from candidate evidence. URL verification produces statuses such as verified, available-but-not-verified, unavailable/expired/inaccessible, blocked/inconclusive, and not provided; a successfully opened URL is not proof that applications are still being accepted.

Final ranking is deterministic from persisted final assessments. Final work requires the mandatory research/verification evidence defined by the policy; optional omissions are recorded as limitations rather than silently ignored. The `Recommended`/`Final` eligibility rules live in the evaluation and reporting references.

### Current model invocation

The built-in handler uses the managed local Hermes Nous proxy described above. It is offline-tested with injected transports and a fake proxy lifecycle; a real Hermes-authenticated invocation was verified outside pytest with `upstage/solar-mini-4-5:free` (content `OK`, L2 `RETAIN`, schema-valid evaluation). The complete real-model L2/evaluation pipeline was not run in this closure.

### Known evaluation limitations

- LLM behavior, live uncertain-call reconciliation, live billing, and the complete real-model pipeline are Not Verified; offline tests use injected/fake responses.
- The evaluation is not a substitute for a human review of ambiguous evidence, legal/eligibility questions, or application strategy.
- The system does not infer equivalence/flexibility without evidence; contrary flexibility is preserved, not conflated.
- Historical/legacy data and four-population reconciliation are separate, not authorized in this closure.
- Evaluation output must be validated against the schema; invalid L2 output is corrected once when policy permits, otherwise the opportunity remains `Not Evaluated`/Blocked.

## PostgreSQL and migrations

### Production state

The production PostgreSQL 17 database and `jobquest` role are provisioned and authenticated. The role is `LOGIN` with `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, and `NOBYPASSRLS`, connection limit 10. The database is owned by `jobquest`, uses `UTF8`/`en_US.UTF-8`, `template0`, and connection limit 10.

Migrations `0001_init.sql`, `0002_linked_opportunity_fk.sql`, and `0003_screening_superseded_by_nullable.sql` are recorded exactly once in `schema_migrations`, in order, with `applied_by = jobquest` and the approved checksums. The schema contains 25 total tables (24 application tables plus `schema_migrations`), 26 validated RESTRICT foreign keys, 10 partial unique indexes, 47 CHECK constraints (44 baseline plus the three `0003` invariants), 25 primary keys, 2 unique constraints, and 40 indexes. The three `0003` invariants are validated; `superseded_by` is nullable `bigint` with no default; the three obsolete `..._superseded_by_seq` sequences are absent; 11 expected identity sequences remain. All 24 application tables are empty. The application-role read-only loader returns `jobquest|jobquest|3|0`.

No live full pipeline, synthetic data, external provider call, Sheets write, or Gmail send was performed during the migration/closure. Migration/schema/application-connectivity verification is complete; live repository/ledger/pipeline runtime remains Not Verified.

### Configuration and operations

Use `JOBQUEST_DB_HOST`, `JOBQUEST_DB_PORT`, `JOBQUEST_DB_NAME`, and `JOBQUEST_DB_USER`, or `JOBQUEST_DATABASE_URL` (preferred when set). The password should come from a protected pgpass/secret manager; `PGPASSFILE` points to a mode `0600`, operator-owned file outside the repository. `JOBQUEST_PERSISTENCE=postgres` is the operational default; JSON requires explicit `JOBQUEST_PERSISTENCE=json` and `JOBQUEST_DATA_DIR` and is for offline/tests.

Migration commands:

```bash
uv run --locked python -m scripts.migrate --check
uv run --locked python -m scripts.migrate --dry-run
uv run --locked python -m scripts.migrate
```

The production database is already at `0003`; use `--check` before any future migration. For controlled one-at-a-time execution, use the same runner with a version-scoped migration directory outside the repository (see the example in §4) and verify the history/checksum after each version. Do not manually execute SQL, skip migrations, force applied states, or use destructive down migrations. Back up before future migrations/recovery; the pre-migration backups and completed restore drill are recorded in §8c.

Current schema/persistence architecture: PostgreSQL is authoritative for operational persistence. `run_pipeline` builds a shared `PostgresOpportunityRepository`, `PostgresRunCheckpointRepository`, and `PostgresLLMCallLedger` with one owned connection. Missing configuration fails closed; JSON/in-memory repositories are rejected in PostgreSQL mode. The JSON repositories/ledger remain explicit offline/test mode.

## Reporting, Google Sheets, and Gmail

### Internal assessment/reporting workflow

The pipeline produces decisions, evaluations, tracker rows, coverage counts, and a Run History record. A clean Sheets synchronization is not workflow completion: `cmd_sync` writes Completed/OK only when the run record explicitly records workflow completeness; otherwise it writes Partial/PARTIAL with a note. Run History is a synchronization report, not a full workflow report; it does not carry every plugin task status, research/verification detail, or provider usage.

### External Tracker and Excel report

The external tracker is the existing Google Sheets workbook `JobQuest Tracker` with `Tracker` and `Run History` worksheets. Production remains base 22-column Tracker / 20-column Run History; the implementation also supports additive v2 32/24 schemas for new or explicitly approved workbooks. The production workbook must not be migrated to v2 without approval. Normal runs use the configured spreadsheet and never create a replacement; `create` is an explicit initialization/test path requiring confirmation.

The Gmail workflow can attach an Excel workbook generated from the report's recommended Tracker rows. It is the base 22-column production Tracker schema, not a separate email schema; v2 32-column assessment fields are pipeline-internal and projected away. Every row must be URL-verified with a direct posting URL. The attachment is named `JobQuest_Report_<run_id>.xlsx`.

### Google Sheets integration

Sheets uses project-owned Google OAuth credentials, not the global Hermes token. The minimum scope is `https://www.googleapis.com/auth/spreadsheets`; Gmail/Drive/Docs scopes are not requested by the Sheets implementation. The token is project-local (`config/local/google-token.json` by default, mode 0600, without the client secret) and is separate from any Gmail token. Manual authorization uses a Web OAuth client with `http://localhost:1` and the callback-code flow; see `docs/jobquest-google-workspace-credentials.md`.

Sheets writes are append/update operations that preserve `Date Discovered`, `Application Status`, `Notes`, protected fields, and original URLs/verification status where required. Ambiguous matches are not merged; URL discrepancies are preserved and reported. `--dry-run` performs no Sheets writes.

### Gmail pilot workflow and approval controls

Gmail is implemented but disabled by default. It is optional and never a routine output of a run. The approved Approval 5 pilot policy includes:

- A configurable approved recipient (`JOBQUEST_GMAIL_APPROVED_RECIPIENT`), a pinned sender identity, and no aliases/CC/BCC/additional recipients. The recipient is required and validated when Gmail sending is enabled; missing or invalid values fail closed before a send.
- One report/run; maximum 3 live pilot attempts and 3 confirmed/reconciled reports.
- A denied third attempt consumes the third attempt and exhausts the pilot; a fourth attempt is rejected without sending.
- A confirmed/reconciled report consumes the report count; a dry run consumes neither count.
- Mandatory read-back by send ID/run ID/report hash before a live send is treated as confirmed; uncertain sends remain `Uncertain` and the run `Partial`, with reconciliation before any retry.
- Content/recipient/sensitivity validation; unexpected or sensitive content does not send without review.
- Gmail status is recorded separately in Run History; a successful Sheets sync is not Gmail success.

The Excel attachment is generated from the report's recommended Tracker rows. Attachment creation is implemented; live attachment delivery is not verified and must not be claimed.

The Gmail token/config is separate from the Sheets token. If Gmail is enabled but no authorized sender/config/approved recipient is available, the runner fails closed before a pipeline send. No Gmail credentials, live connection, activation, or sending is configured in this closure.

### URL verification and Recommended/Final eligibility

URL verification distinguishes reachable/active/verified, 404/410 inactive per context, blocked/CAPTCHA inconclusive, network-error inaccessible, and missing URL terminal/not provided. A successfully opened URL is not confirmation that applications are still accepted. Mandatory/triggered verification must complete for Completed; optional omissions are recorded. Final `Recommended`/`Final` eligibility requires the applicable final assessment, mandatory research/verification, and reporting completeness; a pending/blocked final or incomplete mandatory work is Partial/Not Evaluated, not a false Completed.

## Current limitations and safety boundaries

### Offline-tested vs live-verified vs not validated

| Category | What applies |
|---|---|
| Offline-tested | Planning, adapters' normalization/error/pagination logic, pipeline logic with fake/injected dependencies, Sheets/Gmail policy logic with fake senders/services, migration dry-run/check/offline behavior, and the full offline suite (696 passed). |
| Live-verified | PostgreSQL provisioning/connectivity; production migrations `0001`–`0003` applied and schema-verified; application-role read-only connectivity; a real Hermes-authenticated proxy model invocation and runner lifecycle check outside pytest; historical Sheets operational work recorded in the status document. A local 2026-12-13 Gmail pilot send-state entry is recorded with its hash-chained ledger evidence; actual message content, recipient delivery, and Excel attachment delivery remain unverified. |
| Not validated end-to-end | A full live discovery-to-evaluation-to-reporting pipeline; live LLM/provider/URL/research calls; live Google Sheets writes/read-back; live Gmail sending/caps/reconciliation; live PostgreSQL repository/ledger/pipeline runtime; live uncertain external operations; four-population historical reconciliation. |

Do not claim that a full live pipeline has been validated. The current production database is schema-verified and empty of application data; it was not used for a live pipeline run in this closure.

### Safety boundaries

- This closure is documentation-only: no Python/SQL changes, no migration changes, no PostgreSQL writes, no Google Sheets writes, no Gmail sends, no discovery/pipeline execution, no candidate-profile/preference changes, no dependency upgrades, and no new features. No push is being performed. The documentation commit is the only commit for this closure; earlier implementation commits remain in history.
- Do not expose credentials, tokens, passwords, private identifiers, or secret file contents in chat, logs, documentation, or commits.
- Do not use rehearsal credentials or an administrator/`SET ROLE` connection as a substitute for application authentication.
- Do not modify migrations, runner code, SQL, credentials, or unrelated configuration.
- Do not run a full live pipeline without explicit operator approval and the required backups/read-only checks.
- Preserve existing uncommitted work; this closure leaves all prior uncommitted changes in place.

## Source of truth and further reading

- `docs/jobquest-v1-implementation-status.md` — implementation matrix, historical records, current production state §8c, acceptance roll-up, and limitations.
- `docs/jobquest-v1-runner.md` — standalone full-pipeline runner request schema, exit codes, handlers, proxy lifecycle, and limitations.
- `docs/cli-contract.md` — JSON CLI contract, operations, provider credentials, Apify permissions, discovery results, and error/exit codes.
- `docs/source-adapter-contracts.md` — common source adapter interface, Jooble/Adzuna/Naukri/Indeed capabilities, normalization, errors, retry/idempotency, and safeguards.
- `docs/jobquest-google-workspace-credentials.md` — project-owned Google OAuth/Sheets configuration and manual authorization.
- `docs/jobquest-v1-gmail-api.md` — Gmail transport, ledger/caps, read-back/reconciliation, dry runs, and production wiring.
- `.agents/skills/jobquest/SKILL.md` and `references/` — Hermes workflow manual and detailed domain/reporting/safety procedures.
- `config/examples/` — candidate, preferences, search-planner, and Sheets examples (templates, not operational secrets/data).
- `scripts/` — authoritative implementation for planning, adapters, evaluation, screening, verification, reporting, persistence, migrations, and the runner.

The implementation and configuration are the source of truth. If a command or configuration key is not documented here, inspect the code and the relevant reference before using it; do not invent capabilities or credentials.
