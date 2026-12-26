# JobQuest Live Jooble Page 3 — Final Reconciliation

Generated: 2026-12-25 IST
Current run: `jq-live-20261225-jooble-p3-001`
Earlier run reconciled: `jq-live-page3-20261225t091153z-b022118e053c5efb`
Database: a disposable PostgreSQL 17.12 instance; no production database was accessed

## Final status

Assessment ledger: COMPLETE. The current run has 20 unique opportunities, 20/20 L1 passed, 18 protected historical assessment outcomes, 2 newly assessed outcomes, 20 terminal outcomes, and 0 pending/failed/blocked/unresolved/duplicate/invalid items. All 20 canonical assessment outcomes are `INSUFFICIENT_INFORMATION`; all 20 current screening decisions are `DEFER`. This is an information-gated result, not a suitability ranking.

The 18 prior assessments were not overwritten. Their `assessed_at` values predate the current run, the run-protection records reference their existing assessment IDs, and the current run reconciliation records 18 preserved + 2 new = 20 terminal.

## Lineage reconciliation

- Current run scope: 20 opportunities.
- Earlier run scope: 20 opportunities.
- Shared opportunities: 18; current run protections link to the historical terminal assessment IDs.
- Current-run-only opportunities: `opp_b4ec39725161495a88e9`, `opp_e37ebbcebaf04c18aa58` — assessed in this continuation.
- Earlier-run-only opportunities: `opp_382cb9ec6ec84afd9f30`, `opp_66261ab0b6d94669b7a1` — not part of the current scope.
- The initial status snapshot had misclassified the 18 historical outcomes as newly assessed. The final persisted `run_reconciliations` and `run_completion_ledgers` rows supersede that snapshot: 18 preserved, 2 newly assessed, 20 terminal.
- The current run’s `assessment.finalize` returned success and persisted `run_completion_ledgers.status=COMPLETE`, `run_reconciliations.status=COMPLETE`, with 0 remaining work.

## Downstream stages

- Employer Intelligence: 20/20 current-scope opportunities have completed persisted research rows in the disposable DB. The current EI persistence step returned 2 records for the two genuinely new/current items; it did not rerun research for the other 18.
- Career Decision Support: a read-only 20-opportunity report was generated from persisted opportunity, assessment and EI evidence. Its verification checks pass; every outcome remains information-gated/DEFER; no ranking or application recommendation is made.
- Resume Intelligence: Level 1 analysis covers 4 current-scope opportunities, with 158 evidence records, 3 recommendations and 7 ATS findings. One result is persisted in `resume_intelligence_results` under a dedicated Resume Intelligence execution; PostgreSQL readback succeeded. The existing canonical resume was used read-only.
- Excel: an 8-sheet workbook was generated and reloaded successfully. It contains the opportunity tracker, employer research, CDS, Resume Intelligence, and final reconciliation data. It has 20 tracker rows and no formulas.
- Google Sheets and Gmail: no writes or sends were performed.

## Remaining reporting-stage blocker

The run’s persisted `run_stages.reporting` row remains `pending`, although the local Excel workbook and CDS report were generated. The finalization operation completed assessment-ledger state but does not mark that reporting stage complete. I did not change the PostgreSQL stage row directly or rerun discovery/assessment to force a transition. Therefore the assessment ledger is complete, while the persisted integrated-run reporting stage is still pending.

## Artifacts

- Excel workbook: an 8-sheet workbook was generated and reloaded successfully; it is a local operational artifact and is not part of this publication.
  - Local artifact SHA-256: `efae3136cb5e5f5b928febe4c58d159e5d9b07c61e823985745c62d6abb9c497` (integrity reference only)
  - Sheets: Overview; Opportunity Tracker; Employer Intelligence; Career Decision Support; Resume Intelligence; Resume Recommendations; Resume ATS Findings; Reconciliation.
- Final CDS report: a read-only CDS report was generated and verified; it is a local operational artifact and is not part of this publication.
- Final CDS and EI request/response artifacts were retained locally; they are not part of this publication.
- Resume Intelligence PostgreSQL row: `run_id=jq-live-20261225-jooble-p3-001`, a dedicated Resume Intelligence execution; submit reported `readback_verified=true`, and a separate `resume.readback` call succeeded.

No discovery or assessment prepare was repeated. No historical assessment was overwritten. No production database, Gateway configuration, Sheets or Gmail was accessed for writes.