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
| `.hyper` | Tableau's binary database | Tableau's official Hyper API, on a copy, so values are exact |
| `.tde` | Older binary format | Not readable outside Tableau: the report says to save it again in Tableau |
| Excel, CSV | Used when there is no extract | Read with the types and layout the workbook recorded. A changed or missing file stops the read. Joins on equal fields are supported |
| Images | PNG, JPG | Copied into the report |
| Result cache | Tableau's saved query results | Not converted. The sample's cache is used in the tests to confirm our numbers |

## How related tables are converted

Tableau (2020.2 and later) keeps related tables apart, so an order's sales count once even if it has five lines. Power BI does the same with a relationship that filters both ways, so each table stays its own table.

- **Matches are counted in the data**, not taken from the workbook's settings. That decides which side of the relationship is unique.
- **Rows without a match.** Tableau shows them under Null. Power BI does so only on the unique side. A sheet that would lose rows is marked "Not converted".
- **Keys.** Several fields, a formula, or empty keys get one added key column. Keys that differ only by upper or lower case are refused, because Power BI would merge them.

After writing, the data is unpacked again and its rows and totals are compared with Tableau's data. `checks/_data_totals.dax` returns the same totals from Power BI.

## How formulas are converted

The formula becomes a tree, and the tree becomes DAX. The two languages differ in ways that change numbers without any error, so these are handled on purpose:

- **Null.** In Tableau, null + 1 is null. In DAX it is 1. Every value that can be null is guarded.
- **Text.** Tableau compares text exactly. DAX ignores case. Exact functions are used, and data that differs only by case is reported.
- **Parameters.** Power BI columns are fixed at refresh, so formulas that read a parameter are worked out inside measures instead.
- **Names.** Power BI treats `NAME` and `Name` as the same. The sample has both in one table, so names are made unique.

## How table calculations and bins are converted

- **Percent of total** and **running total** are converted when it is certain which fields they run along: the sheet's rows, columns, whole table, or named fields. A running total must follow a number or a date.
- A sheet is refused when the direction is unclear, for example across a chart that is also split by colour, or when the visual does not show the same fields.
- **Blends.** The first source listed on a sheet is the primary one and decides which rows show. A total of the second source is worked out by itself, for the values of the linking fields on the sheet (`TREATAS`). Fields that are not linked do not filter it, as in Tableau. Links are refused if their values differ only by case, or are empty on both sides.
- **Maps** become Azure Maps visuals, as dots or as coloured areas. Several place fields are joined into one, such as "Madrid, Spain", so that each dot stays one row. Power BI finds places by name itself, so every such sheet is marked "Check".
- **Bins** become columns. A bin sized by a parameter is fixed at the saved size, and the sheet is marked "Check".

- **Moving calculations and differences** need the same rows in both tools. Tableau can fill missing cells and dates, so the data is tested first: a sheet with a gap is refused.
- **Rank** counts the values before each one. A rank that must break ties is refused if there are ties.
- **Top N.** Tableau picks the N values before it applies the sheet's other filters, so each value's place is worked out over the whole table, in a column. A tie for the last place is refused, because Tableau does not say which value it keeps.
- **Level of detail (FIXED).** Tableau takes each result once, however many rows it covers: SUM of `{FIXED : MAX(x)}` is that maximum, not the maximum times the rows. So totals run over the distinct keys, not over the rows. A total of a formula that mixes a FIXED result with row values is refused, because it is not certain how often Tableau counts it.
- **One value for the whole sheet.** A formula that reads only parameters or constants belongs to no table. It is worked out on the largest table. As text it becomes a measure, and as a filter it shows or hides the whole sheet. An axis such as MIN(1), drawn only to hold text in place, is left out.
- **Filters on totals** become a measure that is 1 where the total passes, used as a filter on the visual. With a table calculation on the same sheet they are refused, because Tableau filters first.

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

`.github/workflows/check-numbers.yml` runs on GitHub's Windows machine at every push that changes the code, the tests or the sample. It converts the sample, five small test workbooks and five public tutorial workbooks (fetched for the check, not kept here), loads each model into Microsoft Analysis Services, runs every query in `checks/` and compares each value with the expected one (`verify.py`). The result is saved on the `numbers-check` branch.

- Expected numbers come from the workbook's data through Tableau's data engine (Hyper), not from a Tableau screen.
- A sheet that reads a list parameter is also tried with 10 other values of that list.
- Numbers must agree to 9 digits. A row Power BI leaves out because all its numbers are empty is counted in the result.
- Analysis Services runs the same formula language as Power BI but is not Power BI itself. It loads the model and queries, not the report pages, so looks and clicks are not checked.

## Not converted yet

- Table calculations that restart in each pane, percentile, difference from the first or a fixed value, two steps in one, and most typed ones (a typed rank, running sum or window with plain numbers alone in its formula is converted), INCLUDE and EXCLUDE
- Blends whose second source has related tables, or that show its categories, its distinct counts or its own formulas; links through formulas, renamed values or another date level
- Row formulas that mix fields of two related tables, relationships other than equal fields, filters on a related data source
- Files combined by a union or pivot, custom SQL, the Data Interpreter, named Excel ranges
- Clusters
- Live database connections
- Maps with several layers, territories made by grouping places, maps split by a field that is not a place
- Gantt and density charts, stories, most dashboard actions
- Filters on table calculations and relative dates, bottom N, top N by percent or together with a context filter
- Reference lines worked out from data

## Where this stands in the plan

The phases and their gates are in the [project plan](https://claude.ai/artifact/Y5AJ5hsbRqKAoEa4vJ9SA9).

| Plan phase | State |
|---|---|
| 2. Test bench | Expected numbers and comparison queries are produced. Running them in Power BI online is not built |
| 3. One simple workbook, end to end | Built on the sample. Microsoft's report validator (preview) finds no errors in it. The gate is open: it has not been opened in Power BI |
| 4. Data and model | Extracts, Excel and CSV files, joins, related tables, missing files and data totals done. Database connections, unions and pivots are not. The gate is open: nothing was refreshed in Power BI |
| 5. Formulas | Row, aggregate, FIXED and parameter formulas, bins, top N, percent of total, running total, rank, difference and moving calculations done. Other table calculations are not |
| 6. Visuals and dashboards | Common charts, tables, filters and layout done. Simple maps done. Actions and stories are not |
| 7 and 8 | Not started |
