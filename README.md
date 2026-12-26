# JobQuest

JobQuest is a local, on-demand AI job and career consultant for one candidate per installation. It helps discover job opportunities, evaluate role fit using evidence, and organize findings so the candidate can make informed decisions. It is not a hosted production service, autonomous recruiting platform, or job-application system.

The normal workflow combines job discovery with opportunity assessment. Its evidence hierarchy is:

1. The actual resume is the primary career record and is required for the intended core workflow.
2. The structured candidate profile adds supplementary context; it does not replace the resume.
3. Preferences express career goals, search settings, and matching preferences.

JobQuest uses Hermes Agent for AI reasoning and orchestration, Python for deterministic workflow and persistence, PostgreSQL for operational data, and Google Sheets for opportunity tracking and reporting. The candidate remains in control of decisions and consequential actions.

## First-time setup

Use [SETUP.md](SETUP.md) as the authoritative installation, configuration, first-run, and readiness guide. It uses an approval-gated process and covers prerequisites, Hermes, PostgreSQL, Google Sheets, the private resume, providers, optional integrations, and verification. Do not treat this overview as a substitute for the setup checklist.

## Quick Start with Hermes

1. Install and configure Hermes Agent for your local environment.
2. Clone the JobQuest repository:

   ```bash
   git clone https://github.com/pranavmadhahar/JobQuest.git
   cd JobQuest
   git switch release/2026-12-26
   ```

3. Open the repository directory in your terminal or coding environment.
4. Start Hermes from the JobQuest directory:

   ```bash
   hermes
   ```

5. Ask Hermes:

   > Read and follow the repository's `SETUP.md` to install and configure JobQuest for my local environment. Follow its approval-gated setup process, verify prerequisites and integrations, and guide me through the readiness checklist. Do not skip steps or make assumptions about my credentials or configuration.

6. Review and explicitly approve setup actions before they change your machine, configuration, database, OAuth state, or external services.
7. Complete the readiness verification before running JobQuest.

The setup guide is the source of truth for supported commands and configuration. Do not paste credentials, tokens, or resume contents into chat.

## Resume requirement and privacy

The actual resume is required for the intended core JobQuest workflow and is the primary career record used with candidate information when evaluating opportunities. The canonical local path is `data/resume/current_resume.docx`; a supported configured local path or an existing opt-in Google Drive/Docs legacy source may also be used. The candidate YAML supplements the resume and is not an acceptable replacement for it.

`data/resume/example.resume.txt` is a generic placeholder, not a real candidate resume. For local storage, place your own private resume at the canonical path or a configured supported path; the existing opt-in Google Drive/Docs legacy source may also be used when configured. Keep the actual resume private and never commit it or include it in reports, logs, or chat. An isolated discovery operation can technically continue when resume access is unavailable, with an explicit unavailable status; that is a degraded fallback, not full readiness for normal JobQuest operation. Resume Intelligence is separately invoked and also requires extractable actual resume content.

## Capabilities and operating model

- Core job discovery plans and executes searches through configured source adapters. Provider availability, credentials, quotas, and approval gates determine what can run.
- Opportunity evaluation compares role requirements with resume evidence and supplementary candidate information, preserves uncertainty, and supports—not replaces—the candidate's decision.
- Employer Intelligence and Career Decision Support are supporting capabilities used when relevant or requested; they do not replace core discovery and assessment.
- Resume Intelligence is a separately invoked analysis of the actual resume and relevant existing JobQuest evidence. It is not run automatically during routine job discovery.
- PostgreSQL is required for full operational persistence, and Google Sheets is required for full operational readiness and normal opportunity tracking. Isolated tests or limited operations may run without Sheets but do not establish full readiness.
- Excel workbook generation is optional and on demand.
- Gmail is optional, disabled by default, and explicitly approval-gated. It never sends automatically or in the background.

JobQuest is local and on demand, not a continuously running service. It does not submit applications, contact recruiters or employers, make hiring decisions, or modify the original resume/profile automatically. Users must review findings and authorize consequential external actions.

## Prerequisites and setup

The supported setup uses Hermes Agent, Python 3.14+, `uv`, PostgreSQL 17 (supported/target version), and a Google Sheets integration for full operational readiness. At least one configured job source is needed for discovery. Details, compatibility notes, permissions, secrets handling, and approval gates are in [SETUP.md](SETUP.md).

The repository includes generic templates under `config/examples/`. Create private local candidate and preferences configuration from those templates; never use example values as an actual candidate profile. Keep credentials and local operational data outside version control.

## Project status and limitations

JobQuest implements the local discovery, assessment, persistence, and reporting workflow, with offline tests for deterministic and mocked paths. Offline tests do not prove live provider, database, Google Sheets, Gmail, or Hermes Gateway behavior. Provider access and results depend on external services, configuration, quotas, and current listings. JobQuest cannot guarantee eligibility, employer flexibility, interviews, or hiring outcomes.

Scanned/image-only resumes that require OCR are unsupported and fail closed when no text can be extracted. Gmail remains disabled unless separately configured and approved. Historical run results are evidence about those bounded runs only; they do not establish readiness or results for a new installation.

See the [Final 20-Point Closure Reference](reports/JobQuest_Final_20_Point_Closure_Reference_20261226.md) for dated verification evidence and its stated limitations. It is historical evidence, not a live status check.

## Documentation

Start with [SETUP.md](SETUP.md). The remaining documentation is grouped by purpose:

### Developer documentation

- [Development and Completion Rules](docs/developer/JobQuest_Development_and_Completion_Rules.md)
- [Assessment Completion and Operations](docs/developer/assessment-completion-and-operations.md)
- [JSON CLI Contract](docs/developer/cli-contract.md)
- [Standalone Runner](docs/developer/jobquest-v1-runner.md)
- [Source Adapter Contracts](docs/developer/source-adapter-contracts.md)

### Integrations

- [Google Workspace Credentials](docs/integrations/jobquest-google-workspace-credentials.md)
- [Gmail API and Workflow](docs/integrations/jobquest-v1-gmail-api.md)

### Historical archive

[docs/archive/](docs/archive/) contains the frozen implementation-plan baseline and Commit 5/6 defect and traceability records. These are retained for historical traceability; they are not current implementation status or setup instructions.

The [JobQuest Hermes skill](.agents/skills/jobquest/SKILL.md) and its references define agent workflow behavior. The implementation in `scripts/` and current developer documentation are authoritative where historical material differs.

## License

JobQuest is licensed under the [MIT License](LICENSE).
