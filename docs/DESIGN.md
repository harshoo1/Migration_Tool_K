# System design: Tableau to Power BI

One click turns a Tableau workbook into a Power BI project, with a report saying what was converted, what needs checking and what could not be done.

## Principles

1. **Rules first.** Fixed code does the conversion, so the same workbook always gives the same result.
2. **Refuse, don't guess.** A formula is fully understood or marked "Not converted". Nothing is half-translated.
3. **Claude Code fills gaps only.** It sees a formula when no rule fits. Its answer is checked and labelled unproven.
4. **Converted is not proven.** A sheet counts as accurate only after its numbers were compared in Power BI.

## What happens after the click

| Step | What it does | Code |
|---|---|---|
| 1. Find the workbook | Takes a file, a folder of workbooks, or a link | `package.py` |
| 2. Read the workbook | Unpacks it and reads fields, formulas, sheets, filters, layout | `workbook.py` |
| 3. Read the data | Opens the binary data files, or reads the Excel and CSV files, and checks how related tables match | `data.py`, `files.py`, `links.py` |
| 4. Convert the formulas | Tableau formula to DAX, by rule, then Claude Code if allowed | `formula.py`, `to_dax.py`, `claude_bridge.py` |
| 5. Convert the sheets | Picks a visual, places fields, carries filters over | `sheets.py` |
| 6. Work out expected numbers | Asks Tableau's own data engine for each sheet's numbers | `to_sql.py` |
| 7. Write the project | Data model, pages, visuals, images, then compares rows and totals with Tableau's data | `semantic.py`, `report.py`, `totals.py` |
| 8. Check the files | Validates every file and every name used in a formula | `check.py` |

## How each file is read

Files are recognised by their first bytes, not by their extension.

| File | What it is | How it is read |
|---|---|---|
| `.twbx` | Zip package | Unpacked into the work folder; unsafe paths refused |
| `.twb` | XML | Parsed directly |
| `.hyper` | Tableau's binary database, as an extract or read directly by the workbook | Tableau's official Hyper API, on a copy, so values are exact |
| `.tde` | Older binary format | Not readable outside Tableau: the report says to save it again in Tableau |
| Excel, CSV | Used when there is no extract | Read with the types and layout the workbook recorded. A changed or missing file stops the read. Joins on equal fields, unions, merged fields of a union and pivots are supported (see below) |
| Images | PNG, JPG | Copied into the report |
| Result cache | Tableau's saved query results | Not converted. The sample's cache is used in the tests to confirm our numbers |

## How related tables are converted

Tableau (2020.2 and later) keeps related tables apart, so an order's sales count once even if it has five lines. Power BI does the same with a relationship that filters both ways, so each table stays its own table.

- **Matches are counted in the data**, not taken from the workbook's settings. That decides which side of the relationship is unique.
- **Rows without a match.** Tableau shows them under Null. Power BI does so only on the unique side. A sheet that would lose rows is marked "Not converted".
- **Keys.** Several fields, a formula, or empty keys get one added key column. Keys that differ only by upper or lower case are refused, because Power BI would merge them.

After writing, the data is unpacked again and its rows and totals are compared with Tableau's data. `checks/_data_totals.dax` returns the same totals from Power BI.

**Files without an extract** are put together like this (`files.py`, `Loader`):

- **Union:** all rows of all tables. Columns are matched by name, whatever the case. A table without the column gives empty values. The file name (`Table Name` of text files) and the `Sheet` of Excel files are filled in. `Path`, and `Table Name` of Excel files, are not known, so sheets that use them are not converted.
- **Merged fields:** the first value that is not empty.
- **Pivot:** one row for each pivoted column, also when its value is empty.
- **With an extract none of this is needed:** Tableau has stored the finished rows, whether they came from files, a database or a custom SQL query. That is why an extract is the way out for everything below that cannot be read.

**A formula that reads several tables**, such as `IF [Is Subscription] THEN [Revenue] END` with the product in one table and the order in the other, is worked out on the table whose rows each lead to exactly one row of the others (`Fields.hosted`). The other values are looked up from there: RELATED in DAX, a subquery in the SQL. Table calculations over several tables use the same table as their source. This is done only when the data shows that the key is unique on the other side and that no row of either table is without a match. Otherwise Tableau's join could keep or drop rows, so the formula is refused.

## How formulas are converted

The formula becomes a tree, and the tree becomes DAX. The two languages differ in ways that change numbers without any error, so these are handled on purpose:

- **Null.** In Tableau, null + 1 is null. In DAX it is 1. Every value that can be null is guarded.
- **Text.** Tableau compares text exactly. DAX ignores case. Exact functions are used, and data that differs only by case is reported.
- **Parameters.** Power BI columns are fixed at refresh, so formulas that read a parameter are worked out inside measures instead.
- **Names.** Power BI treats `NAME` and `Name` as the same. The sample has both in one table, so names are made unique.

## How table calculations and bins are converted

- **Percent of total** and **running total** are converted when it is certain which fields they run along: the sheet's rows, columns, whole table, or named fields. A running total must follow a number or a date.
- Percent of total on **stacked bars**: the colour counts along with the axis, so "down" on a sheet with nothing on Rows gives 100% for each bar.
- A sheet is refused when the direction is unclear, for example on lines split by colour, or when the visual does not show the same fields.
- **Blends.** The first source listed on a sheet is the primary one and decides which rows show. A total of the second source is worked out by itself, for the values of the linking fields on the sheet (`TREATAS`). Fields that are not linked do not filter it, as in Tableau. Links are refused if their values differ only by case, or are empty on both sides.
- **Maps** become Azure Maps visuals, as dots or as coloured areas. Several place fields are joined into one, such as "Madrid, Spain", so that each dot stays one row. Power BI finds places by name itself, so every such sheet is marked "Check".
- **Bins** become columns. A bin sized by a parameter is fixed at the saved size, and the sheet is marked "Check".

- **Moving calculations and differences** need the same rows in both tools. Tableau can fill missing cells and dates, so the data is tested first: a sheet with a gap is refused.
- **Formulas with table calculations inside**, such as `IF SUM([Sales]) = WINDOW_MAX(SUM([Sales])) THEN "Max" END`. Each total becomes a measure, each table calculation is worked out from those, and the formula around them follows the usual rules. WINDOW_SUM, AVG, MIN, MAX and COUNT over all rows, TOTAL, INDEX, SIZE, FIRST, LAST, LOOKUP and the ranks have a rule. So do the RUNNING functions and windows that depend on the row, such as `WINDOW_AVG(…, -2, 0)` or `WINDOW_SUM(…, 0, LAST())`, if the window contains the current row. INDEX, FIRST, LAST, LOOKUP and these windows need an order both tools share (see below). The windows are also refused over empty numbers.
- **A date part the reader chooses,** as in `DATETRUNC([a parameter], [Date])`, becomes one branch for each value in the parameter's list (`Fields.chosen_parts`). A parameter that accepts any text is refused.
- **A table calculation inside another one** is a step (`SheetConverter.step_of`): a measure of its own in DAX, one more layer in the SQL. All levels must have the same settings. A window around a step first works the step out over the whole list and then cuts the window, because `ALLSELECTED` inside a measure sees only the rows of the loop around it.
- **Calculations along text** follow the alphabet, if nobody set another order. That is allowed only when the values are plain letters and single spaces and their order does not depend on capitals. Digits, signs and accents are refused: Tableau reads "Item 10" as coming after "Item 2", and Power BI does not.
- **Rank** counts the values before each one. A rank that must break ties is refused if there are ties.
- **Top N.** Tableau picks the N values before it applies the sheet's other filters, so each value's place is worked out over the whole table, in a column. A tie for the last place is refused, because Tableau does not say which value it keeps. The order may be a total of another related table if each of its rows leads to one value (see "How related tables are converted"). If the order changes with a parameter or reads FIXED results by a field, the values are picked inside each measure (`TopSet`) instead of in a column.
- **Level of detail (FIXED).** Tableau takes each result once, however many rows it covers: SUM of `{FIXED : MAX(x)}` is that maximum, not the maximum times the rows. So totals run over the distinct keys, not over the rows. The same holds for a formula made only of FIXED results, such as the days between two of them. As soon as a field of the row takes part, even only in a condition, each row counts (`Fields.counted_once`). Refused: FIXED results of different fields in one total, and a FIXED result mixed with nothing but the field it is fixed on, because no Tableau screen has shown us how often those count.
- **A running total as a percent of the total** (the line of a Pareto chart) has a rule when both steps run along the same field. Any other pair of table calculations on one number is refused.
- **Bars and a line on one chart** become Power BI's combined chart when the sheet has exactly two numbers on upright axes, one drawn as bars and one as a line. The line gets its own scale unless Tableau synchronizes the axes. Any other mix is drawn as one kind of chart, with a note in the report.
- **Top N and bottom N** keep the values Tableau picks before the sheet's other filters, but after its context filters. Without a context filter or parameter the place is a column (`Place of …`), otherwise the measures pick the values (`TopSet`). A tie for the last place is refused, and for bottom N also a value without a total.
- **Filters by a condition.** A formula on the filtered field itself is a test on each row. A formula on a total is worked out for each value of the field like a FIXED formula, because Tableau applies both at the same moment: after context filters, before the others. Refused: a condition that reads another field of the row, or one on a total beside a context filter.
- **Reference lines** at a constant, or at the average, median, sum, smallest or largest of the numbers shown, over the whole chart. A constant line of the visual holds a measure that goes over the marks (`SheetConverter.line`). Each is compared as a case of its own. Any other line is left out and named in the report, and the chart stays.
- **INCLUDE and EXCLUDE** depend on the fields of the sheet, so they are never columns: each measure that totals them works them out. INCLUDE totals each value of the added fields first (`SUMMARIZE`), EXCLUDE takes the field away and keeps the sheet's filters (`ALLSELECTED`). In the expected numbers they are columns of their own (`ToSql.lods`). Refused: as a category, mixed with a field of the row or with FIXED, beside a table calculation or a blend, grouped by a formula that reads a parameter, and EXCLUDE on a sheet filtered by a parameter or by today's date. ATTR of such a formula compares the results of the mark: one value is shown, several give `*` for text and nothing for numbers.
- **One value for the whole sheet.** A formula that reads only parameters or constants belongs to no table. It is worked out on the largest table. As text it becomes a measure, and as a filter it shows or hides the whole sheet. An axis such as MIN(1), drawn only to hold text in place, is left out. In a source of several related tables the sum of a constant counts once, not once per row; beside a category it is refused.
- **Filters on the data source** remove the rows from the data itself, before anything is worked out, as Tableau does. They can use a field or its year, quarter, month or day. The converted data no longer holds the removed rows.
- **Filters on totals** become a measure that is 1 where the total passes, used as a filter on the visual. With a table calculation on the same sheet they are refused, because Tableau filters first.
- **Filters on table calculations**, such as `RANK(SUM([Sales])) <= 10`. Tableau hides the rows after everything is worked out, so percent of total and other calculations still see all rows. They become a measure that is 1 where the calculation passes, used as a filter on the visual. In a matrix, or next to another table calculation, the numbers themselves are emptied instead (measures named "… (filtered)"), because a filter on the visual would give a different result there.
- **Gantt bars without a size** are thin lines at a value, mostly a target drawn on a bar. The target becomes a bar of its own next to the first, so both numbers stay visible. Alone, the lines become dots.
- **Two axes that Tableau synchronizes** have the same scale, so the single axis in Power BI is the same picture. Axes that are not synchronized are marked "Check", because one of the numbers can look too small.
- **A field on Detail, Colour, Shape or Size of a table** splits its numbers in Tableau even if it is not written, so it becomes a column (`text_table`). This holds for fields on the same marks as the number (`Worksheet.beside_text`). Fields on other marks, such as the ring around a total, are left out and named in the report. Values hidden on such a field are hidden after the table calculations, as on an axis.
- **Numbers written on the marks** of a chart are shown when Tableau writes them on every mark and they are the numbers of the axis. Another number goes to the tooltip. Numbers on some marks only (the largest, the ends of a line) and text on marks are left out, and the report says so.
- **Colours that follow a number** on tables and bars become a measure that gives the colour code (`SheetConverter.colour`). Done: a colour for each word or yes and no, two colours around a fixed middle, and a sliding scale from the smallest to the largest number. A number exactly in the middle gets no colour, because it is not known which one Tableau gives it. This is the last step of a sheet and never refuses one. The colour stays empty where the numbers are empty, or it would add rows. The colour codes are compared on the engine as well (the case "colours"), except beside table calculations.
- **The order on screen** is always written into the visual (`SheetConverter.sort`), because Power BI left to itself puts the largest bar first. A total sorts by its measure. A number that only sorts is added to the tooltip. What cannot be followed is alphabetical, and the report says so.
- **An order by hand of a text field** is kept by the model (`Model.ordered_column`): the sheet shows a copy of the column, sorted by a hidden column with the place of each value. Values outside the order come last. A copy is needed because a column cannot be sorted by one that is worked out from itself. Power BI also groups by the hidden column, so a calculation clears both (`Field.every`), and the check queries group by both too. On a sheet with INCLUDE or EXCLUDE the order is not kept, and the report says so.
- **An order set by hand** (`manual-sort`) decides which value comes before which in a calculation along that field. The sheet is refused if a value is missing from the list or the order is turned round.
- **An order by a total** (`computed-sort`, `shelf-sort-v2`) is followed the same way, for one field alone on the sheet. The sheet is refused if two totals are equal or one is empty, because the order of a tie is not known. If the total changes with a parameter, only the saved value and a few others are tested, so the sheet is marked "Check".
- **Context filters and FIXED formulas.** Tableau applies a context filter before a FIXED formula. The usual DAX works the formula out over all rows, so the expected numbers are worked out both ways (`after_context`). If they differ or cannot be tested, the sheet is converted again (`convert(ws, late=True)`): its measures then apply the context filters themselves (`ToDax(context=…)`), and are named "… (this sheet's filter)". A FIXED formula inside the context filter itself reads all rows in both tools. Refused if a category on the sheet depends on such a formula.
- **A category that changes with a parameter**, such as "Region or Segment", cannot be a column, because columns are fixed when the data is loaded. `Model.axis` makes a calculated table with every value the formula can give, for each parameter value a reader can pick. The measures of the sheet keep only the rows whose value is shown (`OnAxis`). Refused with more than 50 combinations of parameter values, with renamed values, as text in a cell, or in moving calculations along dates.
- **Thousands separators.** REGEXP_REPLACE has one rule: the usual pattern that writes 1234567 as 1,234,567. It is marked "Check", because Tableau's help does not say that every match is replaced; examples by users do. Other patterns are refused.
- **Relative dates**, such as "last 3 months", keep whole periods, the current one included ([help page](https://help.tableau.com/current/pro/desktop/en-us/qs_relative_dates.htm)). Around a fixed day they become a range of dates. Around today they work inside the measures, so they move on by themselves. The sources disagree on `include-future` (see DECISIONS), so a sheet is refused if its data has dates after that day in the current period.
- **Today's date.** A formula with TODAY() gives other numbers each day. Expected numbers are worked out for the day of the conversion, and `verify.py` refuses to compare them on another day. In Power BI a column that reads TODAY() moves on only when the data is refreshed; the report says so.
- **Month and year** (`MY`, stored in filters as 202307) is the same as the first day of the month, shown as month and year.
- **PROPER** makes a letter a capital after anything that is no letter or digit, as [Tableau's help](https://help.tableau.com/current/pro/desktop/en-us/functions_functions_string.htm) says.
- **Days added to a time** can be parts of a day. The difference of two dates is a number of days.
- **Hidden values** (Tableau's Hide, a filter with `kind='hide'`) still count in table calculations ([help page](https://help.tableau.com/current/pro/desktop/en-us/filtering.htm)), so they are taken away after the calculation. Any other `kind` of filter is refused.
- **DATEPARSE** knows `yyyy`, `MM` and `dd` in any order, and a month name alone (`MMMM`, `MMM`), which lands in the year 1900. Dates that do not exist, such as month 13, become empty. The expected numbers use `tableau.dateparse`, Tableau's own function inside Hyper.
- **Rows behind a parameter.** A filter by a parameter works inside the measures, so the rows it removes still exist in the model. Table calculations that count rows therefore use the measure "Rows that pass the parameter". Refused if the calculation restarts, or goes from row to row along dates.
- **Parameters on a sheet or in a title** are measures. A value with a display name shows that name, as in Tableau. The list the reader picks from shows the names too, in Tableau's order: the parameter table has a column with the names and a hidden one with the order (`Parameter.by_name`). If two values share a name, the list shows the stored values and the report says so.
- **Sheets used as tooltips** become pages of their own, marked "Check". Sheets with nothing on them are left out and not counted.
- **A range filter without limits** (`in-range`) removes only empty values. Tableau stores `in-range-or-null` when they stay, which is still refused.
- **A pie with a slice for each of several numbers** becomes one bar divided into 100%, because a Power BI pie needs a category. If the numbers behind the slices cannot be read, the sheet is refused.
- **A field with one value** on every row, such as a "$" chosen by a parameter or `{FIXED : MAX([Date])}`, splits no marks when it is on Detail or Label.
- **Weeks** follow the first day that the data source names, Sunday or Monday. If the workbook names none, Sunday is assumed and the sheet is marked "Check". 1 January is always in week 1, so the first and last week of a year can be short ([help page](https://help.tableau.com/current/pro/desktop/en-us/dates_calendar.htm)).
- **Several numbers split by colour.** A Power BI chart with a legend takes only one number ([help page](https://learn.microsoft.com/en-us/power-bi/visuals/power-bi-line-chart)), so the colour field becomes small multiples. If the sheet already repeats its chart for another field, it is refused.
- **Colour on only some marks.** A sheet with several axes can split one of them by colour and not the other. Power BI would split both, so it is refused, unless the marks are bars of sums, whose totals stay the same.

## When Claude Code is used

It is called only if it is installed, signed in and ticked in the window. It gets the formula, field names and types, and the skill file `.claude/skills/tableau-to-dax`. It never gets rows of data, and it runs without tools. An answer that names a field that does not exist is rejected.

## The window

A small local page, opened as an app window in Chrome or Edge, or in the default browser. It is dark blue and white. It asks for the dashboard and the results folder, then shows the eight steps and a live log. Only this computer can reach it.

## What comes out

| Item | Use |
|---|---|
| `<name>.pbip` | Open this in Power BI Desktop |
| `<name>.Report`, `<name>.SemanticModel` | The report and data model as text files |
| `MIGRATION_REPORT.md` | Status of every sheet and formula |
| `checks/` | Expected numbers for each sheet, and the query that returns the same table from Power BI |
| `_work/` | Background files: the unpacked workbook, what was read, Claude's answers |

Data is packed inside the model, so the report needs no file paths or gateway. Very large tables are written as CSV files instead.

## When something is missing

| Problem | What the tool does |
|---|---|
| Data file missing, damaged or `.tde` | Creates the table empty, marks its sheets "Not converted" |
| Database connection without an extract | Same, and asks for an extract |
| Excel or CSV file missing or changed | Same, and names the file and what changed |
| Data source filter it cannot apply | Marks every sheet of that source "Not converted" |
| Formula with no rule | Asks Claude Code, or marks it "Not converted" along with every sheet that uses it |
| Filter it cannot convert | Marks the sheet "Not converted", because its numbers would be wrong |
| Damaged workbook or a link that needs sign-in | Stops with a message saying what to do |

## Checking the numbers on a real DAX engine

`.github/workflows/check-numbers.yml` runs on GitHub's Windows machine at every push that changes the code, the tests or the sample. It converts the sample, seven small test workbooks and five public tutorial workbooks (fetched for the check, not kept here), loads each model into Microsoft Analysis Services, runs every query in `checks/` and compares each value with the expected one (`verify.py`). The result is saved on a branch of its own, `numbers-check-<branch>`, and `tools/numbers_result.py` shows it.

- Expected numbers come from the workbook's data through Tableau's data engine (Hyper), not from a Tableau screen.
- A sheet that reads a list parameter is also tried with 10 other values of that list.
- Numbers must agree to 9 digits. A row Power BI leaves out because all its numbers are empty is counted in the result.
- Analysis Services runs the same formula language as Power BI but is not Power BI itself. It loads the model and queries, not the report pages, so looks and clicks are not checked.

## Not converted yet

- Table calculations that restart in each pane, percentile, difference from the first or a fixed value, two steps in one other than a running percent of total, medians, windows that leave out the current row, nested table calculations with different settings, INCLUDE and EXCLUDE in the cases named above
- Blends whose second source has related tables, or that show its categories, its distinct counts or its own formulas; links through formulas, renamed values or another date level
- Row formulas over several related tables when a key repeats on both sides or some rows have no match, relationships other than equal fields, filters on a related data source
- Without an extract: custom SQL, database connections, unions by a name pattern (wildcard), joins by a formula, percent signs in number columns, the Data Interpreter, named Excel ranges
- Clusters
- Data sources whose fiscal year does not start in January
- Maps with several layers, territories made by grouping places, maps split by a field that is not a place
- Gantt bars with a length (such as time lines and waterfalls), density charts, stories, most dashboard actions
- Relative date filters by hour or minute, or on the data source around today; filters on a row number along text with digits or signs, or on a calculation with its own sort order, top N by percent, as a context filter itself, together with another top N, or after a context filter when a FIXED formula or fields of several related tables are involved
- A category that uses a FIXED formula whose result changes with a context filter of the sheet
- On screen: orders of several fields at once by a total, numbers ordered by hand; colours that follow a number on lines, shapes and charts with several numbers, in more than two steps, or on a scale with a middle; colours of a table that follow a field
- Reference lines for each pane or cell, on the second scale of a chart with bars and a line, at Tableau's "Total", from another number than the one on the axis, bands and distributions

The state of each phase is in [STATUS.md](STATUS.md), the open work in [TASKS.md](TASKS.md).
