# Tasks

Ordered by how many sheets of the 12 real dashboards they unlock. A feature that many Tableau workbooks use comes before one that a single dashboard here needs: the tool must not be fitted to these dashboards. Take a free one: a pushed branch named `task/<number>-…` means someone is on it. Remove a task when it is done, and add what you find.

"Alone" means sheets stopped by nothing else. Counts are from `tools/try_all.py`, 2026-12-29.

**Working at the same time:** most rules touch `migrator/sheets.py`. Tasks in different groups rarely clash. Within a group, one person at a time is easier.

A task is done when: tests with hand-worked values pass, the numbers check matches, uncertain cases are refused, and the documents are updated. The skill `add-rule` has the steps.

## Group A: table calculations (`sheets.py`, `formula.py`, `to_dax.py`)

**20. Table calculations on sheets with a field on Colour or Detail: what is left.** Percent of total on stacked bars is done. Missing: moving calculations and running totals on lines split by colour, and anything split by detail or shape. Many published charts run separately for each coloured line, which is not what bars do, so find a Tableau screen with readable numbers first. Read without an answer on 2026-12-29: Tableau's help on table calculations, quick table calculations, running totals and predictive functions, and the 17 dashboards. One look at a line chart in Tableau with a field on Colour and a running total along Table (Across) would settle it. Calculations along named fields ("Specific Dimensions") are not affected and convert. 5 sheets in 3 dashboards.

**22. Row numbers along text.** `INDEX()` over names or order numbers, mostly to show one page of a list. 6 sheets in 3 dashboards. Filters by a parameter are no longer the problem on their own. What is left:
- Several nested fields on Rows, often sorted by a total (`shelf-sort-v2`): the row number follows that order, and a tie has no known order.
- Names of plain letters and spaces are done (`one_order`). Values with digits, signs or accents are refused: Tableau reads numbers inside text as numbers. A hidden sort column in the model could carry its order.
- "TOP 5 States": RANK_UNIQUE over nested fields with missing combinations. Find out whether Tableau fills them when all fields are on the same shelf.

**23. Table calculations with their own sort order.** `<sort using=…>` inside `<table-calc>`: a row number that follows a total. 6 sheets of Northwind, none alone.

**24. Orders on screen: what is left.** Charts follow an order by hand or by a total, and an order by hand of a text field works everywhere (`Model.ordered_column`). Left: numbers ordered by hand, orders by a total in tables that do not show that total or have several fields, and the default order of a field.

**21. More typed table calculations.** Running and moving windows inside a formula are done. One inside another is done when all levels have the same settings. Left: levels with different settings, windows that leave out the current row, and WINDOW_MEDIAN (the data engine has no median over a window, so the expected numbers need another way). The Email Marketing flow chart uses them, but also needs polygons.

## Group B: filters (`workbook.py`, `sheets.py`)

**27. Top N: what is left.** After a context filter that holds a FIXED formula (Northwind `Highest Profit Margin Products`), and a count of a table whose rows lead to several values (`Revenue by Channels`).

**5. Combined ("crossjoin") filters**, and `include-future` of relative dates: find a published dashboard whose data goes past the filter's day (see DECISIONS).

## Group C: charts (`sheets.py`, `report.py`)

**31. Colours: what is left.** Colours that follow a number are done on tables and bars (`SheetConverter.colour`). Left: tables coloured by a field instead of a number (such as the chosen button of a selector), shapes, lines, more than two steps, scales with a middle, and which colour a number exactly in the middle gets.

**6. Several axes or chart types on one sheet.** Such sheets convert today with a note that their looks differ, except when the two axes are synchronized. Done: one number as bars and one as a line, upright (`line_over_bars`). Left: reference lines on the second scale (Power BI has none there; the report says so), bars on their side with a line, areas with a line, more than two numbers. Target lines (Gantt bars without a size) are drawn as a second bar and would look better as markers.

**33. Several charts on one sheet, side by side.** Looked at on 2026-12-29 and left for later: 6 sheets of all dashboards show different numbers on separate axes, but only `sales + pipeline age` (Pipeline summary) would start to convert. One sheet would become several visuals, and the converter, report, checks and summary all expect one. Take it up when more workbooks need it. Overlaid axes (`fold`) are another case: a bar with coloured dots over it cannot be drawn by one Power BI visual (3 sheets of Pipeline summary).

**7. Gantt bars with a length.** 5 sheets in 2 dashboards, none alone: a flow chart and a waterfall.

**8. Marks split by a field that is not on an axis.** 10 sheets in 4 dashboards, none alone. Tableau draws one mark for each value of a field on Detail. Fields with one value for the whole sheet are already recognized (`Fields.one_value`).

**9. Reference lines: what is left.** One line for each pane or cell (small multiples cannot do this), "Total", bands and distributions. They do not stop a sheet, but the line is missing. In the 17 dashboards every sheet with a line is refused for another reason.

## Group D: formulas (`to_dax.py`, `to_sql.py`)

**29. Several related tables: what is left.** Tables whose key repeats on both sides (6 sheets of Northwind, the Jump Plots) and rows without a match. Find a Tableau screen that shows which rows Tableau keeps before writing a rule. Expected numbers for a table calculation beside a total of FIXED results are missing too (`d1.Products` of Global Software).

**12. Small ones.** More fixed patterns of REGEXP_REPLACE. RANDOM cannot be matched and should stay refused.

**18. Fiscal years and weeks.** A data source whose year does not start in January is refused as a whole. Find out from Tableau's help which formulas follow the fiscal year before converting any. Filters on the source by week are refused too, and so are weeks that start on a day other than Sunday or Monday.

**13. INCLUDE and EXCLUDE: what is left.** Grouped by a formula that reads a parameter (2 sheets of Online Retail), and beside table calculations.

## Group E: proof and product (no conversion code)

**30. New dashboards for the final accuracy figure.** The five of the pilot are used to build rules now. The figure for the first release needs 5 to 10 dashboards nobody here has seen, run once with an unchanged tool.

**14. Open a result in Power BI Desktop. Required before the first release.** Needs a Windows computer. Follow [the steps](WINDOWS_CHECK.md). Convert the sample, open the `.pbip`, compare each page with the sample in Tableau Public, and write down what looks wrong. Look at the order of bars too (`sortDefinition`, sorted by a measure in the tooltip). Look at reference lines too: a measure as the value of a constant line, and whether the line of a horizontal bar chart (`xAxisReferenceLine`) crosses the number axis, come from Microsoft's schema and help, not from a file seen working. This closes the gate of phase 3 and is the most valuable check nobody has done.

**15. Compare with a real Tableau screen.** Started on 2026-12-29: about 70 figures of two published dashboards agree (see DECISIONS). Still to do for the other dashboards, and as a list that can be repeated. Export the data of some views from Tableau Public as CSV and compare it with `checks/*.expected.csv`. That tests our reading of Tableau, which the numbers check cannot. Include a REGEXP_REPLACE with several matches, and LEFT with a negative length (Tableau's result is not documented, and DAX gives an error).

**16. Try the Claude Code step live.** Run a workbook with a formula that has no rule on a computer where Claude Code is signed in (`claude auth status`). On 2026-12-29 version 2.1.358 accepted every option the tool passes, but nobody was signed in, so no real answer has been seen yet. On Windows, try the native `claude.exe`; an npm install gives `claude.cmd`, which may break the JSON in the command.

**17. Data beyond extracts: what is left.** Unions, merged fields and pivots of files are done, and anything with an extract works, databases and custom SQL included. Left, all in `files.py`:
- Live databases and custom SQL without an extract. The tool would need the user's sign-in to the database. Until then the report asks for an extract.
- Wildcard unions: which value `Path` holds, and which files Tableau takes.
- `Table Name` of Excel unions, joins by a formula (`[BookID1]+[BookID2]`), number columns with percent signs, the Data Interpreter. For each, find a real workbook that shows Tableau's result.
