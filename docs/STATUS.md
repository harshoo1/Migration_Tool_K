# Status

Last updated: 2026-12-29. Update this file in the same commit as your work.

## In short

The tool turns a Tableau workbook into a Power BI project end to end, from a small window or the command line. Phases 2 to 6 of the [plan](PLAN.md) are partly built; the work now is adding conversion rules, in the order real dashboards need them.

- Every sheet compared so far matches on Microsoft's engine. That covers one real public workbook, small test workbooks and a few tutorial sheets. It is not a general accuracy figure.
- On 12 real dashboards from Tableau Public, 199 of 246 sheets convert. The rest are listed as not converted, with the reason.
- On 5 dashboards the tool had never seen, 48 of 156 sheets converted at first (31%). That is the honest figure for a new dashboard today. After the fixes it is 128 (82%), but the rules were chosen by what these dashboards needed, so that figure says nothing about a new one.
- On 3 more unseen dashboards, run once with the unchanged tool of commit `7dcc4a9`, 29 of 97 sheets converted (30%), no better than the first five. Two faults caused most of it: an error on one sheet stopped a whole workbook of 46 sheets, and a `.hyper` file read directly was not opened. With these two fixed, and after three more rules (values hidden on Detail, ATTR of an EXCLUDE formula, top N after a context filter in one of several related tables), it is 77 (79%). They are building material from now on.
- **Nothing has been opened in Power BI yet.** Looks, clicks and map positions are unchecked. This needs a Windows computer and is required before the first release (task 14).

## Phases

| Phase | Built | Open |
|---|---|---|
| 2. Test bench | Expected numbers, comparison on Microsoft Analysis Services at every push | Reference exports from Tableau itself |
| 3. One workbook, end to end | The Urban Audit sample: 16 of 16 sheets match | Opening it in Power BI |
| 4. Data and model | Extracts of any source, Excel, CSV, joins, unions, pivots, related tables, blends, missing files, data totals | Live databases and custom SQL without an extract, wildcard unions |
| 5. Formulas | Row, aggregate, FIXED, INCLUDE, EXCLUDE and parameter formulas, bins, top N, percent of total, running total, rank, difference, moving calculations, formulas with table calculations inside, filters on table calculations | Medians, and nested table calculations with different settings |
| 6. Visuals | Common charts, tables, simple maps, target lines, bars with a line, reference lines, the order of values, filters, layout | Other mixes of axes or chart types on a sheet, Gantt bars with a length, reference lines for each pane, actions, stories |
| 7. Pilot | First runs on eight unseen dashboards, [user guide](USER_GUIDE.md) | New unseen dashboards for the final figure |
| 8. Power BI to Tableau | Nothing | Everything |

## Numbers check

Commit `12269fa`. "Not compared" sheets are ones the tool refuses; most test workbooks contain such sheets on purpose.

| Workbook | Sheets that match | Different | Not compared |
|---|---|---|---|
| Urban Audit sample (166 comparisons, with 10 other cities) | 16 | 0 | 0 |
| Test: related tables | 4 | 0 | 2 |
| Test: table calculations | 8 | 0 | 4 |
| Test: blends and maps | 8 | 0 | 8 |
| Test: top N, bottom N, rank, moving | 22 | 0 | 10 |
| Test: whole-sheet formulas, totals, FIXED | 30 | 0 | 3 |
| Test: filter on the data source | 2 | 0 | 0 |
| Test: table calculations inside formulas | 42 | 0 | 11 |
| Test: filters on table calculations | 11 | 0 | 3 |
| Test: target lines and colours | 8 | 0 | 5 |
| Test: weeks | 8 | 0 | 4 |
| Test: order by hand, by a total or by name, Pareto, hidden values, context filters | 31 | 0 | 11 |
| Test: dates from text, days added to a time | 7 | 0 | 2 |
| Test: parameters shown, tooltips, empty sheets | 4 | 0 | 1 |
| Test: categories and date parts that a parameter switches | 13 | 0 | 1 |
| Test: totals that mix FIXED results with other values | 17 | 0 | 2 |
| Test: formulas over several related tables | 27 | 0 | 4 |
| Test: relative date filters | 14 | 0 | 4 |
| Test: INCLUDE and EXCLUDE | 22 | 0 | 6 |
| Test: reference lines | 16 | 0 | 0 |
| Test: the order of values on charts and in tables | 12 | 0 | 1 |
| Test: colours that follow a number | 11 | 0 | 0 |
| Test: numbers written on charts | 9 | 0 | 0 |
| Test: a data file read directly, a parameter on Colour | 3 | 0 | 0 |
| Test: tables split by a field on Detail or Colour | 6 | 0 | 0 |
| Test: unions, merged fields, pivots, a query behind an extract | 0 | 0 | 14 |
| Test: percent of total on stacked bars | 6 | 0 | 5 |
| Test: filters by a condition or without a range | 10 | 0 | 6 |
| Test: bars and a line on one chart | 10 | 0 | 0 |
| Five public tutorial workbooks | 14 | 0 | 0 |

Expected numbers are worked out from the workbook's data with Tableau's data engine, not read from a Tableau screen. For two published dashboards about 82 figures were also compared with Tableau's own screen, and agree. They include all 34 figures of the page "Product" of the E-Commerce dashboard, for the product that is selected when it opens.

## Real dashboards

Converted by rules, not compared on Microsoft's engine except Urban Audit. They are not in this repository: search the name on [Tableau Public](https://public.tableau.com).

| Dashboard | Sheets that convert |
|---|---|
| Urban Audit city factsheets (shared sample) | 16 of 16 |
| Tianguis CDMX | 2 of 2 |
| Superstore Sales and Orders, The Bar Chart Way | 15 of 22 |
| Northwind Sales Dashboard | 24 of 34 |
| Representatives Animated | 4 of 5 |
| Merchandise Sales Dashboard | 28 of 35 |
| Sales Summary | 3 of 5 |
| Superstore Performance, Executive Summary | 26 of 29 |
| CRM Sales Dashboard | 11 of 12 |
| Supply chain Dashboard | 27 of 35 |
| Email Marketing Campaign Dashboard | 43 of 50 |
| Netflix Catalog Explorer | 0 of 1 |

`tools/try_all.py` repeats this list for the workbooks on your computer and ranks what stops the rest.

## Pilot

Five dashboards added on 2026-12-29 and run once with the unchanged tool of commit `f370a85`. They are building material from now on.

| Dashboard | First run | Now |
|---|---|---|
| E-Commerce (Software) Sales Dashboard | 26 of 48 | 41 of 48 |
| Game Log Dashboard | 16 of 26 | 22 of 26 |
| Global Software Retail Analytics | 0 of 56 | 54 of 56 |
| Jump Plots, no table calculations | 0 of 5 | 1 of 5 |
| Online Retail Dashboard | 6 of 21 | 10 of 21 |

A few of these sheets were worked out a second time from the raw data with separate code, and agreed. The rest are not compared.

The pilot also showed a mistake: a FIXED formula next to a context filter could give wrong numbers without a warning. It concerned 16 sheets of Northwind (13) and Game Log (3) that had counted as converted, so three of the 48 sheets of the first run were wrong or uncertain. Most of them now have a rule of their own, the others are refused. Five were worked out again from the raw data with separate code.

## Known risks

- The Claude Code step for formulas without a rule was tested with prepared answers only, never with a live Claude.
- Analysis Services is not Power BI: it checks the model and the numbers, not the report pages.
- The window has only been used on Linux. `start.bat` was never run.
