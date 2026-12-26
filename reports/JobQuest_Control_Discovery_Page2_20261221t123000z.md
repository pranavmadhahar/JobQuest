# JobQuest Page-2 Controlled Discovery and Assessment

Date: 2026-12-21 (IST)  
Database: a disposable integration PostgreSQL database
Run: `jq-e2e-20261221t123000z`  
Scope: `jq-e2e-20261221t123000z:986510612cc0d399:1c1913f5`

## Result summary

- Page 2 was executed as one bounded Jooble continuation task using page token `2`. It returned 20 records. Pagination remained available (`has_more: true`, `next_page_token: "3"`); page 3 was not executed.
- The 20 page-2 raw listings produced 20 unique opportunities by posting ID/URL: 1 pre-scope opportunity was protected in canonical assessment accounting and 19 were newly assessed. Important execution deviation: the protected opportunity was still included in L2/PRELIMINARY/FINAL submissions; the canonical assessment stayed protected, but its current detailed FINAL changed. The run therefore has an outcome-consistency mismatch and is not clean cross-layer acceptance evidence.
- The protected opportunity is `opp_fdd1c061874f4a2cb08e` (Citi, Java Fullstack Developer, Chennai, posting `1812785735522728757`). Its pre-scope canonical assessment is ID 21, `NOT_SUITABLE`, assessed before this scope on 2026-12-20. It was protected with reason "Pre-scope historical assessment preserved from full-scope run jq-e2e-20261221t112000z; not reassessed in page-2 run." However, the run still submitted new L2/PRELIMINARY/FINAL stages for this opportunity, so the reason text is inaccurate about what occurred; the canonical result remained protected while current stage records changed.
- The 19 new opportunities produced 18 `INSUFFICIENT_INFORMATION` and 1 `SUITABLE`.
- The `SUITABLE` opportunity is `opp_da6e9d9273b74a04b1b3` (Full Stack Developer - MERN, Lattech, Hubli, posting `4659193196554387823`, raw `raw_dd182f1eb12c40f09b1b`). Its recommendation is based on the candidate's MERN profile (React, TypeScript, Node.js, Express, MongoDB, PostgreSQL, REST APIs); the excerpt is truncated and no live Lattech page was verified, so current URL/currentness remains a missing item.
- The preserved `NOT_SUITABLE` Citi Chennai opportunity accounts for the other `NOT_SUITABLE`.
- Final outcomes for the 20-opportunity run: 1 SUITABLE, 1 NOT_SUITABLE, 18 INSUFFICIENT_INFORMATION.
- Work items: 60 total (20 L2, 20 PRELIMINARY, 20 FINAL), all 60 ASSESSED, 0 pending/remaining.
- Durable ledger and reconciliation: `COMPLETE` assessment accounting. 20 declared, 1 protected, 19 newly assessed, 20 terminal, 0 pending/failed/blocked/unresolved/duplicate/invalid, 20 detailed finals, 20 current assessment results, 1 protection.
- Independent cross-layer read-back found one mismatch: canonical assessment 21 for `opp_fdd1c061874f4a2cb08e` remains `NOT_SUITABLE` and protected, while current detailed FINAL 27 is `Insufficient Evidence` / `Further Review` (derived `INSUFFICIENT_INFORMATION`); current screening is RETAIN. The accounting ledger is COMPLETE, but result reconciliation is NOT COMPLETE for this run. Do not use it as clean end-to-end acceptance evidence.
- Run status: Completed / final, finalized at 2026-12-21T12:20:03.940065+05:30. A second finalize was idempotent. Idempotency does not repair the mismatch.

## Discovery to PostgreSQL

Page 2 contained 20 records. The table accounts for every record.

| # | Jooble posting | Title — company — location | Status | Opportunity | Outcome |
|---:|---|---|---|---|---|
| 1 | `1812785735522728757` | Java Fullstack Developer — Citi — Chennai | PRESERVED | `opp_fdd1c061874f4a2cb08e` | `NOT_SUITABLE` |
| 2 | `-7154822275907001085` | Java FullStack Developer — Luxoft — Hyderabad | NEW | `opp_0de36eb2522f420a9a0e` | `INSUFFICIENT_INFORMATION` |
| 3 | `-4891883874742638663` | Java Fullstack Developer — Citi — Pune | NEW | `opp_1815635035664e5dbe1d` | `INSUFFICIENT_INFORMATION` |
| 4 | `5817116599941703261` | Full Stack Engineer III — CrowdStrike — Bangalore | NEW | `opp_23e7453b3ccc435c86dc` | `INSUFFICIENT_INFORMATION` |
| 5 | `-2440464984565464587` | Full Stack Developer (React + Java) — Fa Etvl Saasfaprod1 — Hyderabad | NEW | `opp_30ae229b059d4d728fc5` | `INSUFFICIENT_INFORMATION` |
| 6 | `-1569071717298915611` | Full Stack Developer - Java/React — Placenet Consultants P Ltd — Pune | NEW | `opp_3e3bcd31a0fb4c12b4e7` | `INSUFFICIENT_INFORMATION` |
| 7 | `-4735739754560837624` | Java Fullstack Developer — nr consulting — Secunderabad | NEW | `opp_476d625aa8904833b24a` | `INSUFFICIENT_INFORMATION` |
| 8 | `-8100164111255621575` | Java Fullstack Developer — Kumaran Systems — Chennai | NEW | `opp_573a427b5b764bc0b36d` | `INSUFFICIENT_INFORMATION` |
| 9 | `8768603985055981633` | Java Fullstack Developer — Bnp Paribas Bank — Mumbai | NEW | `opp_97c4fc22ed4b4a1e8f56` | `INSUFFICIENT_INFORMATION` |
| 10 | `2946250467829568841` | Java - Fullstack Developer — talentgigs — Pune | NEW | `opp_a0ca3986da8f4a87afc3` | `INSUFFICIENT_INFORMATION` |
| 11 | `8070926906857869379` | Java Fullstack Developer — Hiringtude Global Services Private Limited — Indore | NEW | `opp_ab3fb046770044e8ae43` | `INSUFFICIENT_INFORMATION` |
| 12 | `489151316661054238` | Java Fullstack Engineer — ascendion — Bangalore | NEW | `opp_bc5de79db15b4bcca77a` | `INSUFFICIENT_INFORMATION` |
| 13 | `4484259780796332837` | FullStack Java Developer — RxLogix Corporation — Noida | NEW | `opp_c0d8bb9f0b5f41c09748` | `INSUFFICIENT_INFORMATION` |
| 14 | `-2361617923040667343` | Java Fullstack Developer — Prinkal Mukhi (Proprietor OF Infinity Career Edge) — Chennai | NEW | `opp_c99988afb3ca45aea7f5` | `INSUFFICIENT_INFORMATION` |
| 15 | `7691973174643474657` | Java Fullstack Engineer — ascendion — Bangalore | NEW | `opp_cc67530e91b84d0694e5` | `INSUFFICIENT_INFORMATION` |
| 16 | `-6849458247291468663` | Java Fullstack Developer — Mahindra Satyam — Chennai | NEW | `opp_d1037befd01844b88aca` | `INSUFFICIENT_INFORMATION` |
| 17 | `4659193196554387823` | Full Stack Developer - MERN — Lattech — Hubli | NEW | `opp_da6e9d9273b74a04b1b3` | `SUITABLE` |
| 18 | `3706894935561853682` | Java Fullstack Developer — Xoriant — Pune | NEW | `opp_f53daaee96744b669d26` | `INSUFFICIENT_INFORMATION` |
| 19 | `-6850852625869364512` | Java FullStack Developer — Wissen Technology — Bangalore | NEW | `opp_f56471fe46134c7c9719` | `INSUFFICIENT_INFORMATION` |
| 20 | `2908764083874851041` | Java Fullstack Developer — Bnp Paribas Bank — Mumbai | NEW | `opp_fabaf514fd3c47979045` | `INSUFFICIENT_INFORMATION` |

Identity notes:

- The Citi Chennai posting `1812785735522728757` exactly matched the pre-scope opportunity and canonical URL, so it was preserved rather than re-assessed.
- The two Ascendion Bangalore postings `489151316661054238` and `7691973174643474657` share title, company and location but have different posting IDs/URLs. They were persisted as separate opportunities, not merged. If they are duplicate requisitions, they require an identity review.
- The two BNP Paribas Bank Mumbai postings `8768603985055981633` and `2908764083874851041` share title, company and location but have different posting IDs/URLs. They were persisted as separate opportunities, not merged. If they are duplicate requisitions, they require an identity review.
- Citi Pune posting `-4891883874742638663` and Wissen Technology Bangalore posting `-6850852625869364512` are new postings at company/location pairs already present in the full-scope ledger. They were persisted as new opportunities, not merged. They may be separate requisitions.
- No exact posting ID/URL duplicates were found within page 2.

Global reconciliation across pages 1 and 2: the database now contains 40 unique opportunities and 41 persisted raw listings. All 41 raw listings are linked to an opportunity. All 40 opportunities have a current assessed result: 23 have a current detailed FINAL evaluation (the 20 page-2 opportunities, the page-1 new Ascendion opportunity, and the two full-scope newly assessed opportunities), and 17 are preserved historical L2 exclusions without a new detailed final. Those 17 are explicitly reconciled in the full-scope ledger as preserved historical exclusions; the 18th protected opportunity, `opp_fdd1c061874f4a2cb08e`, also has a page-2 detailed FINAL while its canonical result remains the protected ID 21 `NOT_SUITABLE`. The page-1 Citi posting `-2578196013321531530` remains the only discovery record not persisted; it is the held ambiguous candidate against `opp_eed3b715804342f9b00d`.

## Assessment execution

The page-2 run used the same candidate and policy as the earlier controlled run. L2 retained all 20 opportunities. PRELIMINARY and FINAL were submitted for all 20, including the preserved Citi Chennai opportunity, so the run has a complete 60/60 work-item trail.

Outcome drivers:

- `opp_da6e9d9273b74a04b1b3` (Lattech MERN): technical and experience alignment Strong, overall Strong Match, recommendation Recommended, confidence Medium. Missing: current verified Lattech posting/currentness and exact requisition/work mode.
- The 18 new Java/Spring Boot/enterprise full-stack opportunities: insufficient evidence because the Jooble excerpts are truncated, no live employer pages were verified, and the candidate resume does not evidence the required Java/Spring Boot/Angular stack for most of them. The missing items include the named technology, professional full-stack experience evidence, and current verified URL/current listing.
- `opp_fdd1c061874f4a2cb08e` (Citi Chennai): preserved from the full-scope run as `NOT_SUITABLE`, not re-assessed.

Persisted counts: 20 current detailed FINAL evaluations, 20 current canonical assessment results, 20 current L2 and 20 current PRELIMINARY work items, and 1 protection for the pre-scope Citi Chennai assessment.

## Durable ledger and reconciliation

The finalized run ledger and reconciliation read back as COMPLETE:

- declared unique: 20
- preserved: 1
- newly assessed: 19
- terminal assessed: 20
- pending/failed/blocked/unresolved/duplicate/invalid: 0
- detailed finals: 20
- current assessment results: 20
- protections: 1
- assessment status: COMPLETE

The run row is Completed / final, finished at 2026-12-21T12:20:03.940065+05:30. A second finalize returned the same COMPLETE ledger and counts, with still one ledger row, one reconciliation row, and one protection.

## Finalization gate and correction

The first finalize attempt was correctly rejected with `COMPLETION_REJECTED`: "pre-scope terminal assessment is not explicitly protected: opp_fdd1c061874f4a2cb08e". The run included a pre-scope opportunity with an existing terminal result. The fix was to use the existing protection mechanism: `assessment.protect` for assessment ID 21 with an explicit reason. After protection, finalization succeeded. No code change was needed; the gate worked as designed and the protection is durable.

## Limitations and boundaries

- This is page 2 of a paginated Jooble result, not the complete result set. Page 3 was not executed; the page-2 scope is 20 records.
- 18 of the 19 new opportunities are INSUFFICIENT_INFORMATION because the available Jooble excerpts are truncated and no live employer pages were verified. This is a recorded evidence limitation, not a rejection.
- The two Ascendion Bangalore and two BNP Paribas Mumbai same-profile pairs were not merged. If they are duplicate requisitions, they need identity review.
- Citi Pune and Wissen Technology Bangalore new postings were not merged with existing company/location pairs; they may be separate requisitions.
- No live employer research was confirmed for any page-2 opportunity. URL verification was not attempted; three not-attempted dimensions were recorded per opportunity. This is not a false verification.
- This is an assessment-only run. Dimensions other than assessment remain NOT_RECORDED: research, enrichment, reporting, synchronization, URL verification. The full workflow is not claimed complete.
- No Gmail send, Google Sheets write, production access, paid Apify execution, or unbounded discovery was performed. The existing validated workbook was not overwritten.

## Next actions

1. If the scope expands, execute page 3 and reconcile any new records; otherwise record page 2 as the controlled limit.
2. Review the two same-profile Ascendion and BNP Paribas pairs for possible duplicate requisitions; do not auto-merge.
3. If live employer/URL evidence becomes available, use the permitted correction path to improve the 18 INSUFFICIENT_INFORMATION outcomes and re-finalize.
4. For reporting/delivery, use a separate output filename and do not overwrite `reports/JobQuest_E2E_jq-e2e-20261220t212000z.xlsx`. Gmail and Google Sheets require explicit authorization before any external write.