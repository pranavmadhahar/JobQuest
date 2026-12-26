# JobQuest Page-2 Excel Report — D1 Gap-Mapping Repair

## Result

D1 is repaired in a new workbook. The corrected workbook contains all 20 rows with
`Assessment Reconciliation.Missing Information` exactly equal to the authoritative
`Tracker.Key Gaps` value. No other cell, style, sheet, dimension, freeze pane,
autofilter, or geometry setting changed.

## Root cause

The page-2 workbook is a local derived artifact; the repository does not contain a
committed `Assessment Reconciliation` builder. Tracing the observed workbook values
shows the AR `Missing Information` column was not populated from the authoritative
`Tracker.Key Gaps` column:

- 19 of 20 AR values are an exact prefix of the Tracker Key Gaps list.
- 17 rows carry 4 of 6 Tracker gaps; 1 row carries 3 of 5; 1 row is blank (0 of 3).
- The protected Citi row `opp_fdd1c061874f4a2cb08e` has three Tracker gaps but a
  blank AR value.
- Lattech `opp_da6e9d9273b74a04b1b3` is not a prefix: it has the unrelated generic
  item `current verified URL/current listing` and is missing both Tracker-specific
  gaps (`current verified Lattech posting/currentness` and `exact requisition and
  work mode`).

Before repair: 0/20 rows complete; 20/20 incomplete; 19/20 are prefixes. The AR
sheet therefore did not reuse the authoritative Tracker -> Key Gaps data.

## Correction

`scripts/page2_gap_mapping_fix.py` now performs the mapping explicitly:

1. Reads the original workbook without modifying it.
2. Keys Tracker `Job ID` values to `Key Gaps` values.
3. Copies the original workbook to a new destination.
4. Writes each Tracker `Key Gaps` value into the AR `Missing Information` cell,
   matching rows by `Opportunity ID`.
5. Refuses to write a merged AR cell and refuses a missing/duplicate opportunity ID.
6. Re-reads the corrected workbook and verifies 20/20 exact item-set reconciliation
   before returning success.

The correction changes only AR column N (`Missing Information`, column 14), rows
2-21. It does not change assessment logic, Tracker data, Run Summary text, sheet
structure, or formatting.

## Corrected artifact

- Corrected workbook:
  `reports/JobQuest_Control_Discovery_Page2_20261221t123000z_D1_fixed.xlsx`
- SHA-256:
  `a3e01ff154b3783ab6e2a035a44691194f0018d1c910abe060f829f3a8cb9a72`
- Sidecar:
  `reports/JobQuest_Control_Discovery_Page2_20261221t123000z_D1_fixed.xlsx.sha256`
- Original workbook (unchanged):
  `reports/JobQuest_Control_Discovery_Page2_20261221t123000z.xlsx`
- Original SHA-256:
  `d458ecadeb20e61d681b28556f7ce1f7a1c857426655edfe067ee2117316c0cc`
- Audit JSON:
  Local D1 repair audit artifact (not part of this publication).

## Validation evidence

- Source rows: 20 Tracker / 20 AR; duplicate IDs: none.
- Before repair: 0/20 complete; 20/20 incomplete; 19/20 prefixes.
- After repair: 20/20 complete; 0/20 incomplete; 0 missing items; 0 extra items.
- Changed cells: 20, all AR `Missing Information` (column 14, rows 2-21).
- Unexpected value changes: none.
- Style changes: none.
- Geometry/sheet changes: none. Sheet names/order, dimensions, freeze panes,
  autofilters, column widths, row heights, print area/orientation/fit settings,
  merged cells, tables, data validations, conditional formatting, hyperlinks, and
  formulas are preserved.
- The AR sheet remains 21 rows x 15 columns; Tracker remains 21 rows x 32 columns;
  Run Summary remains 18 rows x 2 columns.
- Corrected workbook opens cleanly with openpyxl and has 3 sheets in the original
  order: Tracker, Assessment Reconciliation, Run Summary.

## Tests and static checks

- New focused tests: `2 passed` (`tests/test_page2_gap_mapping_fix.py`).
- Relevant reporting/sheets/Gmail xlsx tests: `76 passed` in 5.88s.
- Full offline suite: `1003 passed, 28 skipped` in 252.72s.
- Pyright: `0 errors, 0 warnings, 0 informations`.

## Scope and remaining limitations

- No assessment logic was changed, no discovery/reassessment was run, and no Google
  Sheets, Gmail, production, commit, or push action was taken.
- The separate canonical-vs-detailed Citi Chennai mismatch documented by the run is
  not D1 and remains unchanged in the corrected workbook.
- The page-2 database was not re-read as evidence; the workbook and audit are the
  page-2 evidence for this repair.
- The corrected workbook is a repaired derived report, not a new assessment run.