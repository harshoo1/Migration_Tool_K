# Tasks

Ordered by how many sheets of the 12 real dashboards they unlock. Take a free one: a pushed branch named `task/<number>-…` means someone is on it. Remove a task when it is done, and add what you find.

"Alone" means sheets stopped by nothing else. Counts are from `tools/try_all.py`, 2026-12-29.

**Working at the same time:** most rules touch `migrator/sheets.py`. Tasks in different groups rarely clash. Within a group, one person at a time is easier.

A task is done when: tests with hand-worked values pass, the numbers check matches, uncertain cases are refused, and the documents are updated. The skill `add-rule` has the steps.

## Group A: table calculations (`sheets.py`, `formula.py`, `to_dax.py`)

**20. Table calculations on sheets with a field on Colour or Detail.** 4 sheets in 2 dashboards, 3 alone, two of them because of a filter. Find out which fields Tableau counts for "across" and "down" when a field is not on an axis.

**22. Row numbers along text.** `INDEX()` over names or order numbers, mostly to show one page of a list. 6 sheets in 3 dashboards. Filters by a parameter are no longer the problem on their own. What is left:
- Several nested fields on Rows, often sorted by a total (`shelf-sort-v2`): the row number follows that order, and a tie has no known order.
- Both tools must put text in the same order. Find out how Tableau sorts upper case, accents and punctuation, and refuse values where the order is not certain.
- "TOP 5 States": RANK_UNIQUE over nested fields with missing combinations. Find out whether Tableau fills them when all fields are on the same shelf.

**23. Table calculations with their own sort order.** `<sort using=…>` inside `<table-calc>`: a row number that follows a total. 6 sheets of Northwind, none alone.

**24. Show the order that was set by hand.** Calculations already follow a `manual-sort` (`Worksheet.orders`), but the visual still sorts the text its own way and the report only says to check it. It needs a sort column in the model.

**25. Display names in the list of a parameter.** Sheets and titles show the display name ("Revenue"), but the list the reader picks from still shows the stored value ("1"). It needs a second column in the parameter table. 5 of the 12 dashboards use display names.

**21. More typed table calculations.** WINDOW_MEDIAN, RUNNING_SUM inside a formula, and one table calculation inside another. The Email Marketing flow chart uses them, but also needs polygons.

## Group B: filters (`workbook.py`, `sheets.py`)

**26. FIXED formulas after a context filter.** 16 sheets in 2 dashboards (Northwind 13, Game Log 3), all alone: the best next task. Tableau filters first. The DAX must work the formula out over the rows that pass, inside a measure of this sheet, because a calculated column does not know the sheet. `ToDax(inline=True)` already does that for parameters. `after_context` in `sheets.py` tests the result.

**27. Top N of the second pilot kind.** Ordered by a total of another related table (5 sheets), or by a formula with FIXED and dimensions (5 sheets).

**5. Relative dates and combined ("crossjoin") filters.** 5 sheets. Relative dates move with today's date: decide how the expected numbers are fixed to a day.

## Group C: charts (`sheets.py`, `report.py`)

**6. Several axes or chart types on one sheet.** Such sheets convert today with a note that their looks differ, except when the two axes are synchronized. Bar plus line is a combo chart in Power BI. Target lines (Gantt bars without a size) are drawn as a second bar and would look better as markers.

**7. Gantt bars with a length.** 5 sheets in 2 dashboards, none alone: a flow chart and a waterfall.

**8. Marks split by a field that is not on an axis.** 10 sheets in 4 dashboards, none alone. Tableau draws one mark for each value of a field on Detail. Fields with one value for the whole sheet are already recognized (`Fields.one_value`).

**9. Reference lines worked out from data.** Averages and targets drawn across a chart. They do not stop a sheet, but the line is missing.

## Group D: formulas (`to_dax.py`, `to_sql.py`)

**28. Averages of a formula that mixes FIXED with other values.** 8 sheets in 2 pilot dashboards, 5 alone, such as days to the second purchase.

**29. Formulas over fields of several related tables.** 11 sheets in 2 pilot dashboards, 3 alone.

**11. Parameter that switches the category.** 5 sheets, and 10 more in the pilot. A formula such as "if the parameter is Region then [Region] else [Segment]", used as a heading. Power BI has field parameters for this; the row context rules in `docs/DESIGN.md` explain why a column cannot do it.

**12. Small ones.** PROPER, NULLIF (4 pilot sheets), the date part 'MY' (month and year), DATETRUNC with a changing part, and simple fixed patterns of REGEXP_REPLACE. RANDOM cannot be matched and should stay refused.

**18. Fiscal years and weeks.** A data source whose year does not start in January is refused as a whole. Find out from Tableau's help which formulas follow the fiscal year before converting any. Filters on the source by week are refused too, and so are weeks that start on a day other than Sunday or Monday.

**13. INCLUDE and EXCLUDE.** Not needed by the 12 dashboards, but by 2 sheets of the pilot.

## Group E: proof and product (no conversion code)

**30. New dashboards for the final accuracy figure.** The five of the pilot are used to build rules now. The figure for the first release needs 5 to 10 dashboards nobody here has seen, run once with an unchanged tool.

**14. Open a result in Power BI Desktop. Required before the first release.** Needs a Windows computer, which nobody on the project has at the moment. Everything else goes on meanwhile. Convert the sample, open the `.pbip`, compare each page with the sample in Tableau Public, and write down what looks wrong. This closes the gate of phase 3 and is the most valuable check nobody has done.

**15. Compare with a real Tableau screen.** Export the data of some views from Tableau Public as CSV and compare it with `checks/*.expected.csv`. That tests our reading of Tableau, which the numbers check cannot.

**16. Try the Claude Code step live.** Run a workbook with a formula that has no rule on a computer where Claude Code is signed in.

**17. Data beyond extracts.** Unions, pivots, custom SQL and database connections (`files.py`, `workbook.py`, `semantic.py`).
