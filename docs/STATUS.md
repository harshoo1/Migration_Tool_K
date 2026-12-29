# Status

Last updated: 2026-12-29. Update this file in the same commit as your work.

## In short

The tool turns a Tableau workbook into a Power BI project end to end, from a small window or the command line. Phases 2 to 6 of the [plan](PLAN.md) are partly built; the work now is adding conversion rules, in the order real dashboards need them.

- Every sheet compared so far matches on Microsoft's engine. That covers one real public workbook, small test workbooks and a few tutorial sheets. It is not a general accuracy figure.
- On 12 real dashboards from Tableau Public, 188 of 246 sheets convert. The rest are listed as not converted, with the reason.
- **Nothing has been opened in Power BI yet.** Looks, clicks and map positions are unchecked. This needs a Windows computer and is required before the first release (task 14).

## Phases

| Phase | Built | Open |
|---|---|---|
| 2. Test bench | Expected numbers, comparison on Microsoft Analysis Services at every push | Reference exports from Tableau itself |
| 3. One workbook, end to end | The Urban Audit sample: 16 of 16 sheets match | Opening it in Power BI |
| 4. Data and model | Extracts, Excel, CSV, joins, related tables, blends, missing files, data totals | Unions, pivots, custom SQL, database connections |
| 5. Formulas | Row, aggregate, FIXED and parameter formulas, bins, top N, percent of total, running total, rank, difference, moving calculations, formulas with table calculations inside, filters on table calculations | Medians and nested table calculations, INCLUDE, EXCLUDE |
| 6. Visuals | Common charts, tables, simple maps, target lines, filters, layout | Several axes or chart types on a sheet, Gantt bars with a length, reference lines, actions, stories |
| 7. Pilot, 8. Power BI to Tableau | Nothing | Everything |

## Numbers check

Commit `9549387`. "Not compared" sheets are ones the tool refuses; most test workbooks contain such sheets on purpose.

| Workbook | Sheets that match | Different | Not compared |
|---|---|---|---|
| Urban Audit sample (166 comparisons, with 10 other cities) | 16 | 0 | 0 |
| Test: related tables | 4 | 0 | 2 |
| Test: table calculations | 7 | 0 | 5 |
| Test: blends and maps | 8 | 0 | 8 |
| Test: top N, rank, moving | 15 | 0 | 10 |
| Test: whole-sheet formulas, totals, FIXED | 18 | 0 | 3 |
| Test: filter on the data source | 2 | 0 | 0 |
| Test: table calculations inside formulas | 18 | 0 | 9 |
| Test: filters on table calculations | 10 | 0 | 4 |
| Test: target lines and colours | 8 | 0 | 5 |
| Test: weeks | 8 | 0 | 4 |
| Test: order set by hand, hidden values | 11 | 0 | 3 |
| Test: dates from text | 4 | 0 | 2 |
| Test: parameters shown, tooltips, empty sheets | 4 | 0 | 1 |
| Five public tutorial workbooks | 14 | 0 | 0 |

Expected numbers are worked out from the workbook's data with Tableau's data engine, not read from a Tableau screen.

## Real dashboards

Converted by rules, not compared on Microsoft's engine except Urban Audit. They are not in this repository: search the name on [Tableau Public](https://public.tableau.com).

| Dashboard | Sheets that convert |
|---|---|
| Urban Audit city factsheets (shared sample) | 16 of 16 |
| Tianguis CDMX | 2 of 2 |
| Superstore Sales and Orders, The Bar Chart Way | 15 of 22 |
| Northwind Sales Dashboard | 24 of 34 |
| Representatives Animated | 4 of 5 |
| Merchandise Sales Dashboard | 24 of 35 |
| Sales Summary | 2 of 5 |
| Superstore Performance, Executive Summary | 26 of 29 |
| CRM Sales Dashboard | 10 of 12 |
| Supply chain Dashboard | 27 of 35 |
| Email Marketing Campaign Dashboard | 38 of 50 |
| Netflix Catalog Explorer | 0 of 1 |

`tools/try_all.py` repeats this list for the workbooks on your computer and ranks what stops the rest.

## Known risks

- The Claude Code step for formulas without a rule was tested with prepared answers only, never with a live Claude.
- Analysis Services is not Power BI: it checks the model and the numbers, not the report pages.
- The window has only been used on Linux. `start.bat` was never run.
