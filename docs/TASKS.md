# Tasks

Ordered by how many sheets of the 12 real dashboards they unlock. Take a free one: a pushed branch named `task/<number>-…` means someone is on it. Remove a task when it is done, and add what you find.

"Alone" means sheets stopped by nothing else. Counts are from `tools/try_all.py`, 2026-12-29.

**Working at the same time:** most rules touch `migrator/sheets.py`. Tasks in different groups rarely clash. Within a group, one person at a time is easier.

A task is done when: tests with hand-worked values pass, the numbers check matches, uncertain cases are refused, and the documents are updated. The skill `add-rule` has the steps.

## Group A: table calculations (`sheets.py`, `formula.py`, `to_dax.py`)

**1. Typed table calculations.** 26 sheets in 7 dashboards, 7 alone. WINDOW_MAX, WINDOW_MIN, INDEX, SIZE, LOOKUP and TOTAL written in a formula, often inside IF, for example to colour the highest bar. Today only a typed rank, running sum or window standing alone is converted (`typed_calc` in `fields.py`).

**2. Filters on a table calculation.** 15 sheets in 4 dashboards, 7 alone. Tableau applies them last, after all numbers are worked out, so they must hide rows without changing totals. Needs task 1 for most.

**3. Running and moving calculations along several fields.** 10 sheets in one dashboard, plus 10 more, alone, where the rows could not be counted for the gap test. Look for the second group first: the reason is not known yet.

## Group B: filters (`workbook.py`, `sheets.py`)

**5. Relative dates and combined ("crossjoin") filters.** 5 sheets. Relative dates move with today's date: decide how the expected numbers are fixed to a day.

## Group C: charts (`sheets.py`, `report.py`)

**6. Several axes or chart types on one sheet.** Such sheets convert today with a note that their looks differ. Bar plus line is a combo chart in Power BI.

**7. Gantt bars.** 19 sheets in 5 dashboards, 10 alone. Often used as a thin cap or a KPI marker on another chart.

**8. Marks split by a field that is not on an axis.** 20 sheets in 7 dashboards, 4 alone. Tableau draws one mark for each value of a field on Detail.

**9. Reference lines worked out from data.** Averages and targets drawn across a chart. They do not stop a sheet, but the line is missing.

## Group D: formulas (`to_dax.py`, `to_sql.py`)

**10. DATEPARSE with month names.** 6 sheets, all alone. Format `MMMM`.

**11. Parameter that switches the category.** 5 sheets. A formula such as "if the parameter is Region then [Region] else [Segment]", used as a heading. Power BI has field parameters for this; the row context rules in `docs/DESIGN.md` explain why a column cannot do it.

**12. Small ones.** PROPER, DATETRUNC with a changing part, and simple fixed patterns of REGEXP_REPLACE. RANDOM cannot be matched and should stay refused.

**18. Fiscal years and weeks.** A data source whose year does not start in January is refused as a whole. Find out from Tableau's help which formulas follow the fiscal year before converting any. Weeks depend on the source's first day of the week and are refused in filters on the source.

**13. INCLUDE and EXCLUDE.** Not needed by these 12 dashboards, but common elsewhere.

## Group E: proof and product (no conversion code)

**14. Open a result in Power BI Desktop.** Needs a Windows computer. Convert the sample, open the `.pbip`, compare each page with the sample in Tableau Public, and write down what looks wrong. This closes the gate of phase 3 and is the most valuable check nobody has done.

**15. Compare with a real Tableau screen.** Export the data of some views from Tableau Public as CSV and compare it with `checks/*.expected.csv`. That tests our reading of Tableau, which the numbers check cannot.

**16. Try the Claude Code step live.** Run a workbook with a formula that has no rule on a computer where Claude Code is signed in.

**17. Data beyond extracts.** Unions, pivots, custom SQL and database connections (`files.py`, `workbook.py`, `semantic.py`).
