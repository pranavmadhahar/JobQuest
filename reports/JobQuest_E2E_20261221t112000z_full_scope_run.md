# JobQuest full-scope durable PostgreSQL assessment ledger

Run ID: `jq-e2e-20261221t112000z`  
Scope: `jq-e2e-20261221t112000z:full-scope:20` — 20 unique opportunities  
Generated: 2026-12-21 11:20 IST (UTC+05:30)  
Status: **assessment ledger COMPLETE / run Completed** — 20/20 unique opportunities have terminal outcomes (1 SUITABLE, 18 NOT_SUITABLE, 1 INSUFFICIENT_INFORMATION). This is a durable assessment-scope ledger; it is not a full reporting, synchronization, employer-research, URL-verification, or Gmail-delivery run.

## 1. Environment, ledger, and verification

- Database: a disposable PostgreSQL 17.12 instance using the dedicated JobQuest role; migrations `0001`–`0008` applied (`schema_migrations` count 8).
- Full-scope run: `jq-e2e-20261221t112000z`; scope: `jq-e2e-20261221t112000z:full-scope:20`; `scope_created_at` = 2026-12-21T10:14:03+05:30.
- Prior fresh run: `jq-e2e-20261221t102000z` (2 opportunities, 1 SUITABLE / 1 INSUFFICIENT_INFORMATION). Prior 20-opportunity evidence run: `jq-e2e-20261220t212000z` (20 opportunities, 1/18/1).
- Full-scope ledger counts: declared 20; preserved 18; newly assessed 2; terminal 20; pending/failed/blocked/unresolved/duplicate/invalid 0; detailed final 2; reconciliation status `COMPLETE`; ledger status `COMPLETE`.
- `runs` row: `Completed`, `current_stage: final`, finished_at 2026-12-21 11:19:02+05:30; checkpoint status `Completed`.
- Second full-scope `assessment.finalize` was idempotent for this run: one ledger and one reconciliation for the full-scope run (global table totals are two each, including the prior fresh run), 20 terminal results, 18 protections, 24 new-run work items, no conflicting counts.
- `assessment.status` for the full-scope run returns `Completed` / `assessment_status: Completed`, `pipeline_status: Completed`, `reconciliation_status: COMPLETE`, 0 remaining, and outcomes 1/18/1.
- Ledger dimensions: `assessment = COMPLETE`; `research`, `reporting`, `enrichment`, `synchronization`, and `url_verification = NOT_RECORDED`. The full-scope run is assessment-complete; it is not a full workflow.

Actual PostgreSQL counts (global table totals; new-run counts distinguished where a prior run also contributes rows):

| Object | Count | Notes |
|---|---:|---|
| `opportunities` | 20 | 18 preserved historical + 2 fresh/reused |
| `raw_listings` | 20 | 18 historical imports + 2 fresh |
| `opportunity_sources` | 20 | one primary source per opportunity |
| `opportunity_aliases` | 58 | canonical URL/source/combined-key aliases |
| `assessment_results` current | 20 | 20 current terminal results |
| `assessment_work_items` new run | 24 | 20 L2 + 2 PRELIMINARY + 2 FINAL |
| `assessment_work_items` global | 30 | includes 6 from the prior fresh run |
| `run_protections` new run | 18 | 18 historical exclusions |
| `screening_decisions` global | 30 | 18 new EXCLUDE + 12 prior fresh-run rows; 20 current decisions |
| `detailed_evaluations` global | 4 | 2 FINAL + 2 PRELIMINARY from the fresh run; the 18 historical L2 exclusions have no detailed evaluation |
| `evaluation_dimensions` global | 8 | 4 dimensions per fresh detailed evaluation |
| `screening_l1_results` global | 12 | prior fresh run |
| `screening_l2_results` global | 6 | prior fresh run |
| `run_reconciliations` global | 2 | prior fresh run + full-scope run |
| `run_completion_ledgers` global | 2 | prior fresh run + full-scope run |
| `runs` global | 2 | prior fresh run + full-scope run |

Ledger row:

```json
{
  "blocked_count": 0,
  "declared_unique_count": 20,
  "detailed_final_count": 2,
  "duplicate_nonjob_invalid_count": 0,
  "failed_count": 0,
  "newly_assessed_count": 2,
  "pending_count": 0,
  "preserved_count": 18,
  "status": "COMPLETE",
  "terminal_assessed_count": 20,
  "unresolved_identity_count": 0
}
```

Reconciliation row:

```json
{
  "blocked_count": 0,
  "declared_unique_count": 20,
  "detailed_final_count": 2,
  "duplicate_nonjob_invalid_count": 0,
  "failed_count": 0,
  "newly_assessed_count": 2,
  "pending_count": 0,
  "preserved_count": 18,
  "status": "COMPLETE",
  "terminal_assessed_count": 20,
  "unresolved_identity_count": 0
}
```

## 2. Provenance and 20-opportunity matrix

The 18 `NOT_SUITABLE` historical opportunities were re-persisted as canonical terminal results and protections from the prior 20-opportunity evidence (`jq_current_opportunities.json` and the validated workbook); they were not re-assessed and no model call was made for them. The 2 retained opportunities are the fresh-run opportunities `opp_157a030855324c849d4d` and `opp_eed3b715804342f9b00d`; their canonical results, work items, and detailed evaluations were reused from `jq-e2e-20261221t102000z`. The full-scope run therefore has 18 preserved historical assessments and 2 newly executed/reused assessments. The full-scope import is an aggregation/canonicalization step, not a rediscovery or duplicate model execution.

| Opportunity | Company | Title | Source posting / URL | Outcome | Classification | Result ID | Protected ID | Work items | Decision |
|---|---|---|---|---:|---|---:|---:|---:|---|
| `opp_0106d081484147459811` | Citi | Java Fullstack Developer | `-2149546324090262932` / `https://in.jooble.org/jdp/-2149546324090262932` | NOT_SUITABLE | Preserved historical L2 exclusion | 4 | 4 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_0c15c0cfeb62400299e8` | Infosys | Java Fullstack Developer | `-3026979620246909996` / `https://in.jooble.org/jdp/-3026979620246909996` | NOT_SUITABLE | Preserved historical L2 exclusion | 5 | 5 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_0dfb684d53f7460084e0` | Wissen Technology | Java FullStack Developer | `419330975663975074` / `https://in.jooble.org/jdp/419330975663975074` | NOT_SUITABLE | Preserved historical L2 exclusion | 6 | 6 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_157a030855324c849d4d` | Mobile Programming LLC | Full Stack Developer - MERN Stak | `-376162145215880736` / `https://in.jooble.org/jdp/-376162145215880736` | SUITABLE | Fresh/reused assessment | 1 | — | 3 | RETAIN / L2_RETAIN |
| `opp_1bef1d8565ae423a915f` | Infosys Limited | Java Fullstack Developer | `-4818093144678618899` / `https://in.jooble.org/jdp/-4818093144678618899` | NOT_SUITABLE | Preserved historical L2 exclusion | 7 | 7 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_2332d93a6b70461a895e` | Ascendion | Java Fullstack Engineer | `-7653303121984558070` / `https://in.jooble.org/jdp/-7653303121984558070` | NOT_SUITABLE | Preserved historical L2 exclusion | 8 | 8 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_35fbe68f76824fca9048` | fuzixel technologies private limited | Java fullstack Developer | `2314824319039695419` / `https://in.jooble.org/jdp/2314824319039695419` | NOT_SUITABLE | Preserved historical L2 exclusion | 9 | 9 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_5c4519bb98f04c229505` | Infosys | Java Fullstack Developer | `5434889130744704009` / `https://in.jooble.org/jdp/5434889130744704009` | NOT_SUITABLE | Preserved historical L2 exclusion | 10 | 10 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_6d710c1fb3f649bb91d2` | Citi | Java Fullstack Developer | `-920474365570985935` / `https://in.jooble.org/jdp/-920474365570985935` | NOT_SUITABLE | Preserved historical L2 exclusion | 11 | 11 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_9b49fc3055264e1cae33` | ALTEN | Java Fullstack Developer | `6073695367535869392` / `https://in.jooble.org/jdp/6073695367535869392` | NOT_SUITABLE | Preserved historical L2 exclusion | 12 | 12 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_aafebeb6bcd14d2bacae` | Deqode | Java FullStack Developer | `-3930782934373354680` / `https://in.jooble.org/jdp/-3930782934373354680` | NOT_SUITABLE | Preserved historical L2 exclusion | 13 | 13 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_b24ac2ff69e14b0098af` | Citi | Java Fullstack Developer | `-5838904110803086376` / `https://in.jooble.org/jdp/-5838904110803086376` | NOT_SUITABLE | Preserved historical L2 exclusion | 14 | 14 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_c522b1e06ba14c11b5b4` | Zealant Consulting Group | Java FullStack Developer | `-1054798778237457623` / `https://in.jooble.org/jdp/-1054798778237457623` | NOT_SUITABLE | Preserved historical L2 exclusion | 15 | 15 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_d44070d660794b65a8b3` | Infosys | Java Fullstack Developer | `-7364844508559747484` / `https://in.jooble.org/jdp/-7364844508559747484` | NOT_SUITABLE | Preserved historical L2 exclusion | 16 | 16 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_e10369bb82194b37b7c4` | Ascendion | Java Fullstack Engineer | `-5698365738104917970` / `https://in.jooble.org/jdp/-5698365738104917970` | NOT_SUITABLE | Preserved historical L2 exclusion | 17 | 17 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_ebabc2524cb640e4bc2a` | willware technologies | Java Fullstack Developer | `9130572499036773933` / `https://in.jooble.org/jdp/9130572499036773933` | NOT_SUITABLE | Preserved historical L2 exclusion | 18 | 18 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_eed3b715804342f9b00d` | Citi | Java Fullstack Developer | `-4631649264619695584` / `https://in.jooble.org/jdp/-4631649264619695584` | INSUFFICIENT_INFORMATION | Fresh/reused assessment | 2 | — | 3 | RETAIN / L2_RETAIN |
| `opp_f17e2ec0fb044fc8af89` | Talentjoin Crafters Hr Private Limited | Java Fullstack Developer | `1052995397315155088` / `https://in.jooble.org/jdp/1052995397315155088` | NOT_SUITABLE | Preserved historical L2 exclusion | 19 | 19 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_f31eb07f371b47f5869a` | allime tech solutions | Java Fullstack Developer | `-1870657468618331065` / `https://in.jooble.org/jdp/-1870657468618331065` | NOT_SUITABLE | Preserved historical L2 exclusion | 20 | 20 | 1 | EXCLUDE / L2_EXCLUDE |
| `opp_fdd1c061874f4a2cb08e` | Citi | Java Fullstack Developer | `1812785735522728757` / `https://in.jooble.org/jdp/1812785735522728757` | NOT_SUITABLE | Preserved historical L2 exclusion | 21 | 21 | 1 | EXCLUDE / L2_EXCLUDE |

Prior-to-current mapping for the two retained opportunities: `opp_2937a50866324c98b43f` → `opp_157a030855324c849d4d`; `opp_f8a2e39468cc4a8a8db3` → `opp_eed3b715804342f9b00d`. The other 18 historical opportunity IDs are unchanged.

## 3. Intelligence evidence and limitations

- Employer Intelligence: 20 records; 19 have no employer research sources. The two retained records were used in the fresh assessments. The 18 historical exclusions retain their prior L2 evidence and are marked `Not researched for this run`; no employer fact was promoted.
- Resume Intelligence: the actual DOCX was read in `READ_ONLY_ISOLATED` mode; its SHA-256 is `a7561cb2ef2a02a89c41a325a168819dcdda253b9c71288c46613fd7abfba60c`. The fresh retained assessments carry the resume hash and actual evidence; the isolated artifact is not delivered as a workbook.
- URL verification: both retained rows remain `blocked_or_challenged`; no HTTP request/response was obtained and no URL safety bypass was used. The 18 historical rows are `not_provided`/not researched.
- Career Decision Support: the full-scope ledger aggregates the prior ranking evidence (1 Recommended, 1 Further Review, 18 Not Recommended); no separate CDS module was introduced. The validated workbook's `Decision Support` sheet records the same summary, priority tiers, comparison, decision constraints, limitations, and next actions, and is consistent with the 20-row ledger. This is ranking/assessment aggregation, not a separate validated CDS service.

## 4. Reporting, delivery, and existing artifacts

- Existing Excel workbook: `reports/JobQuest_E2E_jq-e2e-20261220t212000z.xlsx`; 26,689 bytes; SHA-256 `2b503a4556ea1cc53c52e21f49eb0a513d17f365273d5014942aec12e0fae446`; sidecar check `OK`; not overwritten.
- Google Sheets: no writes during this stage; previously verified Tracker 52-row / Run History 7-row state and spreadsheet `1S23PvsWr28TzbXZZo0RDNZsIN-WIAfY_o-LFUx2T2kc` remain untouched.
- Gmail: no message sent; no delivery or external write performed.
- Boundaries respected: no production database access/migration; no Gmail send; no Google Sheets writes; no unbounded provider discovery or paid Apify execution; no deployment.
- Source evidence hashes: workbook `2b503a4556ea1cc53c52e21f49eb0a513d17f365273d5014942aec12e0fae446`; `jq_current_opportunities.json` `b1457ef622e7ae322cbf536d7f05a67deff6d65b20e8147e60086cdc394f0b74`; `jq_sync_opportunities.json` `c1062a3af283819e4f60c8362cfa08f86d62f316f4c01d42d9e2785b9e1d8ad9`; Employer Intelligence JSON `b0ce0122f2b178d0306a0105e272b74e7c0d16dc5b16e90eedc4e1988d084f80`; Resume Intelligence JSON `3b1fb6f1b05fae755fc72143d4f2814c45c3aad45aabf45376f25c28d3a6cf43`; Resume completion JSON `60140616e2f0d1e3f72bff5d674ee8c8ecc6b00a1887280b76bf5624ff0830e7`.

## 5. Roadmap status for this stage

1. Fresh clean PostgreSQL database — Executed and verified (disposable DB, migrations 0001–0008).
2. Migrations 0001–0008 — Executed and verified; 0 pending.
3. Hermes plugin/config — Plugin enabled/validated; gateway running; model `upstage/solar-mini-4-5:free` via Nous Portal; actual Hermes-generated assessments used for the two retained opportunities.
4. Controlled discovery — Prior 20-opportunity discovery evidence reused; no new discovery run.
5. Persistence/provenance/description — Full 20 now persisted in the fresh disposable PostgreSQL ledger with source posting IDs, URLs, descriptions, aliases, and provenance; the two retained rows carry the prior fresh-run descriptions/evidence.
6. Discovery-to-persistence/data-quality/identity defects — Full scope has 0 invalid, duplicate, or unresolved identities; prior fixes preserved.
7. L1/L2/contextual assessments — 18 historical L2 exclusions preserved; 2 retained opportunities completed L1/L2/PRELIMINARY/FINAL with actual model-generated submissions. The full-scope run itself made no new model calls.
8. Final assessment or reconciled outstanding status — 20/20 terminal; 0 remaining; no unresolved identities.
9. Employer Intelligence — 20 records, 19 no-source; not full Employer Intelligence.
10. Career Decision Support — Aggregation/ranking evidence only; no separate validated CDS module.
11. Resume Intelligence — Real isolated execution with the actual DOCX; not pipeline-integrated/delivered as a workbook.
12. Excel report — Prior validated workbook preserved; full-scope Excel report not generated (reporting boundary).
13. Google Sheets — Prior verified state preserved; no synchronization/write during this stage.
14. Gmail delivery — Not authorized and not sent; token expiry remains a blocker.
15. Recovery/retries/idempotency — Latest full offline suite 919 passed / 23 skipped (DSN-gated PostgreSQL integration tests not run without a clean disposable DSN); targeted finalization 9 passed / 14 deselected; Pyright 0 errors / 0 warnings; full-scope second finalize was idempotent; the scoped two-opportunity operational idempotency was verified earlier.
16. Final reconciliation/ledger/run report — Full-scope reconciliation/ledger COMPLETE with counts matching PostgreSQL; this report is generated. Metrics are Completed/COMPLETE; research/reporting/synchronization/URL dimensions remain NOT_RECORDED. Full reporting/delivery is not complete.
17. Defects/fixes and affected rerun — Reconciliation-consistency fix and regression coverage; full-scope import/finalization verified. No production code changes for the import itself.
18. Another complete end-to-end run — A complete 20-opportunity assessment ledger is now durable; a complete reporting/delivery end-to-end run is not.
19. Production deployment — Not authorized and not performed.
20. Larger job-discovery scope — Not performed.

## 6. Remaining blockers and next executable action

Remaining blockers: the full-scope ledger is assessment-complete, not workflow-complete. Employer research is absent for 19/20 records; URL currentness is blocked/not provided; research/reporting/enrichment/synchronization/URL-verification dimensions are NOT_RECORDED; the 18 historical exclusions have no detailed evaluations; Excel/Sheets/Gmail delivery remains outside this authorization. The full-scope ledger must not be described as a complete delivery or production run.

Next executable action: complete employer research/URL verification for the retained and affected opportunities with verifiable sources, then run reporting/synchronization and Gmail delivery only with explicit authorization. Re-run reporting/synchronization after those stages and refresh the ledger dimensions; do not regenerate or overwrite the validated workbook.
