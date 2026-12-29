# Tasks

Ordered by how many sheets of the 12 real dashboards they unlock. Take a free one: a pushed branch named `task/<number>-…` means someone is on it. Remove a task when it is done, and add what you find.

"Alone" means sheets stopped by nothing else. Counts are from `tools/try_all.py`, 2026-12-29.

**Working at the same time:** most rules touch `migrator/sheets.py`. Tasks in different groups rarely clash. Within a group, one person at a time is easier.

A task is done when: tests with hand-worked values pass, the numbers check matches, uncertain cases are refused, and the documents are updated. The skill `add-rule` has the steps.

## Group A: table calculations (`sheets.py`, `formula.py`, `to_dax.py`)

**3. Moving calculations along weeks.** 10 sheets of Supply chain, all alone. They run along the week number (`wk`). `to_sql.py` has no week, and Tableau's first day of the week is a setting of the data source.

**19. Calculations along text in a fixed order.** 10 sheets of Supply chain, all alone. A percent difference between two text values ("Last 7 Days" and "Previous 7 Days") whose order is set by hand (`manual-sort`). The order must become a number both tools share.

**20. Table calculations on sheets with a field on Colour or Detail.** 6 sheets in 3 dashboards, 4 alone, two of them because of a filter. Find out which fields Tableau counts for "across" and "down" when a field is not on an axis.

**22. Row numbers along text.** `INDEX()` over names or order numbers, mostly to show one page of a list. 5 sheets in 3 dashboards, 4 alone. Both tools must put the text in the same order: find out how Tableau sorts text (upper case, accents, punctuation) and refuse values where the order is not certain. These sheets are also filtered by a parameter, which `calc_part` refuses for row counts.

**23. Table calculations with their own sort order.** `<sort using=…>` inside `<table-calc>`: a row number that follows a total. 6 sheets of Northwind, none alone.

**21. More typed table calculations.** WINDOW_MEDIAN, RUNNING_SUM inside a formula, and one table calculation inside another. The Email Marketing flow chart uses them, but also needs polygons.

## Group B: filters (`workbook.py`, `sheets.py`)

**5. Relative dates and combined ("crossjoin") filters.** 5 sheets. Relative dates move with today's date: decide how the expected numbers are fixed to a day.

## Group C: charts (`sheets.py`, `report.py`)

**6. Several axes or chart types on one sheet.** Such sheets convert today with a note that their looks differ, except when the two axes are synchronized. Bar plus line is a combo chart in Power BI. Target lines (Gantt bars without a size) are drawn as a second bar and would look better as markers. 4 sheets in 3 dashboards, 2 alone, are refused because they split several numbers by colour: a Power BI chart takes only one number with a legend, so each number needs a chart of its own.

**7. Gantt bars with a length.** 5 sheets in 2 dashboards, none alone: a flow chart and a waterfall.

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
