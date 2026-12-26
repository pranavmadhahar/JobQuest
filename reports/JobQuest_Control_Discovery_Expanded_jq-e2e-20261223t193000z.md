# JobQuest Point 18 — Expanded Discovery Coverage

Run: `jq-e2e-20261223t193000z`  
Completed: 2026-12-24 (IST)  
Status: Discovery only. Assessment and reconciliation were not run.

## 1. Configuration inspected

- Candidate: a single local candidate profile; resume provider: local file; resume: a local, gitignored resume document. No candidate/resume data was modified.
- Configured target roles: 17: Full-Stack Developer; Full-Stack AI Application Engineer; Backend Python Developer; Backend AI Engineer; AI Engineer (Application-focused); AI Application Developer; Generative AI Application Developer; Python Software Engineer; Backend Software Engineer; Software Engineer (Backend-oriented); Cloud Developer; AWS Developer; Distributed Systems Engineer; AI Platform Engineer; LLMOps Engineer; API Engineer; Integration Engineer.
- Excluded roles: 13 (AI Trainer, Prompt Engineer, ML Research Engineer, Machine Learning Scientist, Frontend Developer, UI Developer, Technical Project Manager, IT Project Manager, Program Manager, Delivery Manager, Engineering Manager, Corporate Operations Manager, Sales-oriented Solutions Consultant).
- Preferred locations: `India (all locations)` and `Fully remote international`. Work arrangements: remote, hybrid, onsite. Employment types: `full_time`, `internship`, `graduate_trainee`.
- Enabled sources: `jooble`, `naukri`, `indeed`. No disabled source was enabled. No API credential, OAuth setting, source configuration, or source query was changed.
- Discovery policy: initial coverage across all role families, primary search terms, both configured locations, and enabled sources; adaptive pagination/expansion when `has_more`/coverage gaps; existing quotas and resource policy respected.

## 2. Execution sequence

1. `planner.initial` with the prior Point 18 execution state produced 116 tasks: 31 completed Jooble pagination tasks (original page 1 plus pages 2-31) and 85 planned tasks (34 Jooble, 17 Naukri, 34 Indeed).
2. `discovery.execute` with `allow_apify_execution=true` executed the 34 new Jooble page-1 tasks and attempted all Apify tasks. Result: 65 Jooble tasks completed (31 prior pages + 34 new page 1), 51 Apify tasks failed, 1,182 unique jobs.
3. `planner.expand` from the 34 new page-1 observations produced 34 Jooble page-2 tasks (one per configured role/location).
4. `discovery.execute` executed those 34 page-2 tasks. Final result: 99 completed Jooble tasks, 51 failed Apify tasks, 1,679 unique jobs, 1,980 raw Jooble records.
5. No assessment, reconciliation, Sheets, Gmail, OAuth, Excel, or Point 18 database write was performed.

## 3. Source-level results

| Source | Tasks | Completed | Failed | Raw records | Unique jobs | Duplicates |
|---|---:|---:|---:|---:|---:|---:|
| Jooble | 99 | 99 | 0 | 1,980 | 1,679 | 301 |
| Naukri | 17 | 0 | 17 | 0 | 0 | 0 |
| Indeed | 34 | 0 | 34 | 0 | 0 | 0 |
| **Total** | **150** | **99** | **51** | **1,980** | **1,679** | **301** |

Jooble detail: 35 page-1 tasks, 35 page-2 tasks, and 29 pages 3-31 tasks; every Jooble task has `has_more: true` at its last executed page. The 31 prior tasks are the original page 1 plus pages 2-31 for Full-Stack Developer / `India`. The 34 new page-1 tasks and 34 new page-2 tasks cover all 17 roles x 2 locations.

Apify detail: the first Naukri task reached the Apify start call but returned `invalid_provider_response` (“Apify response did not contain a valid run ID”); it produced 0 records. The remaining 16 Naukri tasks and all 34 Indeed tasks returned `resource_exhausted` because the Apify daily run quota was 1/1 on 2026-12-24. The 50 blocked tasks are coverage gaps, not zero-result jobs.

## 4. Coverage by configured role/location

| Role | Location | Tasks | Pages | Records | Group-unique |
|---|---|---:|---|---:|---:|
| AI Application Developer | Fully remote international | 2 | 1-2 | 40 | 40 |
| AI Application Developer | India (all locations) | 2 | 1-2 | 40 | 40 |
| AI Engineer (Application-focused) | Fully remote international | 2 | 1-2 | 40 | 40 |
| AI Engineer (Application-focused) | India (all locations) | 2 | 1-2 | 40 | 40 |
| AI Platform Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| AI Platform Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| API Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| API Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| AWS Developer | Fully remote international | 2 | 1-2 | 40 | 40 |
| AWS Developer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Backend AI Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Backend AI Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Backend Python Developer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Backend Python Developer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Backend Software Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Backend Software Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Cloud Developer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Cloud Developer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Distributed Systems Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Distributed Systems Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Full-Stack AI Application Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Full-Stack AI Application Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Full-Stack Developer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Full-Stack Developer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Full-Stack Developer (original prior `India` series) | India | 1 | 1 | 20 | 20 |
| Full-Stack Developer | India | 30 | 2-31 | 600 | 600 |
| Generative AI Application Developer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Generative AI Application Developer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Integration Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Integration Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| LLMOps Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| LLMOps Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Python Software Engineer | Fully remote international | 2 | 1-2 | 40 | 40 |
| Python Software Engineer | India (all locations) | 2 | 1-2 | 40 | 40 |
| Software Engineer (Backend-oriented) | Fully remote international | 2 | 1-2 | 40 | 40 |
| Software Engineer (Backend-oriented) | India (all locations) | 2 | 1-2 | 40 | 40 |
| **Total** |  | **99** |  | **1,980** | **1,980** |

The `Group-unique` column is unique within each role/location/task group. It sums to 1,980 because the same job can appear in more than one role/location group; global deduplication reduces the 1,980 records to 1,679 unique jobs. The 301 duplicate records are 4 within the 31-page prior series, 254 within the 68 new page-1/page-2 tasks, and 43 cross-group overlaps.

Full-Stack Developer / `India` is the original ad-hoc location string from the prior Point 18 task. It is separate from the configured `India (all locations)` location; both are shown. The original page 1 (20 records) plus pages 2-31 (600 records) total 620 records and 616 unique within that series.

## 5. Discovery totals and deduplication

| Measure | Count |
|---|---:|
| Raw Jooble records | 1,980 |
| Globally unique Jooble jobs | 1,679 |
| Duplicate records collapsed | 301 |
| Previously known (original prior result) | 20 |
| Newly discovered globally | 1,659 |
| Prior 31-page series tasks / records / group-unique | 31 / 620 / 616 |
| Prior series: prior jobs / new within series | 20 / 596 |
| New 68 tasks (34 page 1 + 34 page 2) / records / group-unique | 68 / 1,360 / 1,106 |
| New 68: prior jobs / new within batch / overlap with prior series / new not in prior series | 16 / 1,090 / 43 / 1,063 |

The 20 prior jobs are all present in the final result; 16 of them also appear in the new 68-task set. Global newly discovered = 1,659 (1,679 unique minus the 20 prior). The new-68 and prior-series sets overlap by 43 jobs globally; the 27-job difference between the 1,090 new-within-batch and 1,063 new-not-in-prior-series is the overlap between those two new subsets.

Dedup used the existing discovery orchestrator `_job_key`: canonical URL first, then source posting ID, then title/company/location. It is discovery-level deduplication. No Postgres identity/review rows were created or updated because no Point 18 database write was available (see section 7).

## 6. Pagination and coverage gaps

- Jooble: all 99 completed tasks report `has_more: true`. Executed pages: page 1 for 35 tasks, page 2 for 35 tasks, pages 3-31 for 29 tasks. Page 32 for the prior Full-Stack Developer / `India` series and pages 3+ for the 34 new role/location tasks were not executed.
- Jooble daily quota: 98/100 requests used on 2026-12-24, 2 remaining. The stop is a provider quota limit, not a source pagination limit. The unexecuted pages are unresolved coverage gaps.
- Apify: daily run quota 1/1 on 2026-12-24. The first Naukri start failed with `invalid_provider_response`; 50 tasks were blocked by `resource_exhausted`. Naukri/Indeed record coverage is therefore 0 and remains an unresolved coverage gap.
- No source returned results that were silently skipped: every planned task is represented as completed or failed/blocked in the final execution state.

## 7. Persistence and provenance verification

- Final result: a working JSON result file (4,849,643 bytes; SHA-256 `2fd9f7120cb76d10fce1c7c376477c868ecf2f203343bd0841247fbfaa260007`); a durable copy under the local scratch workspace has the same SHA-256. It contains 150 tasks, 99 completed Jooble tasks, 51 failed Apify tasks, 1,980 raw records, 1,679 jobs, 99 observations, 0 pending tasks, and 51 failed tasks.
- The prior task `point18-jooble-fullstack-india-p1` is retained with its 20 original records and page-1 provenance; pages 2-31 were added as separate tasks. The final result includes the prior 20 jobs and all expanded Jooble records.
- Point 18 database: a disposable PostgreSQL instance. The environment variables point to a disposable database, and no Point 18 passfile was available. No Point 18 raw listing, opportunity, identity review, assessment, reconciliation, or ledger row was created or updated. The disposable database was not used for Point 18 writes.
- Provider usage: Jooble 98/100 on 2026-12-24; Apify 1/1 on 2026-12-24 (prior Apify 1/2026-12-09). A local runtime quota counter is an ignored/untracked runtime value; it is not source configuration. Credentials, OAuth settings, source configuration, and candidate/resume data were not changed.
- Accepted delivery: `reports/JobQuest_Control_Discovery_Page2_jq-e2e-20261223t193000z.xlsx` SHA-256 `bda328ce4e26c13f8a09ce22c9033426780b8f56ff27bee8237dd4aca137407a`; `_D1_fixed.xlsx` `a3e01ff154b3783ab6e2a035a44691194f0018d1c910abe060f829f3a8cb9a72`; `JobQuest_Control_Discovery_Page2_20261221t123000z.xlsx` `d458ecadeb20e61d681b28556f7ce1f7a1c857426655edfe067ee2117316c0cc`; `JobQuest_E2E_jq-e2e-20261220t212000z.xlsx` `2b503a4556ea1cc53c52e21f49eb0a513d17f365273d5014942aec12e0fae446`. All unchanged.
- Google token: a local OAuth token file was present and unchanged; no token refresh, OAuth consent, or Google API write was performed.

## 8. Exact files/records changed

- New report: `reports/JobQuest_Control_Discovery_Expanded_jq-e2e-20261223t193000z.md`
- New per-role/location CSV: `reports/JobQuest_Control_Discovery_Expanded_jq-e2e-20261223t193000z_per_role_location.csv`
- New durable scratch copies: local working/durable JSON artifacts (not part of this publication).
- Updated runtime quota counter (ignored/untracked local runtime state): Jooble 98/100 and Apify 1/1 for 2026-12-24.
- No Point 18 database records changed. No accepted Excel workbook, Google Sheets delivery, Gmail message, OAuth token, source configuration, credential, candidate profile, or resume data was changed.
- No commits, pushes, resets, cleans, or destructive operations. Pre-existing uncommitted work was preserved.

## 9. Tests and checks

- CLI `planner.initial`, `planner.expand`, and `discovery.execute` returned `ok: true`; final task/status counts reconciled (150 tasks: 99 Jooble completed, 51 Apify failed).
- Final record/job counts reconciled: 1,980 raw Jooble records, 1,679 unique jobs, 301 duplicate records; 20 prior jobs matched by existing discovery key; 1,659 globally new.
- All 99 Jooble tasks checked for `has_more`; all true. Page-token counts and per-role/location table checked against task records.
- Apify failure categories counted: 1 `invalid_provider_response`, 50 `resource_exhausted`.
- Accepted workbook SHA-256 values rechecked; Google token size/mtime rechecked; `git status` checked for unintended source changes. No unit tests were run for this discovery step; the checks were CLI/schema/count/hash/stat validations.

## Stop condition

Discovery is complete only through the executed pages/tasks above. Assessment and reconciliation were not run, and the expanded end-to-end assessment workflow awaits review. The unresolved Apify failures and unexecuted Jooble pages are explicit coverage gaps, not claims of complete coverage.
