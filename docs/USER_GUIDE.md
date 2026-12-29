# User guide

How to convert a Tableau dashboard and what to check afterwards.

**Before you rely on it:** the tool has not been tried in Power BI Desktop yet, only on Microsoft's calculation engine. On dashboards it had never seen, about 3 in 10 sheets converted at the first try. The report says which ones, and why the others did not.

## 1. Convert

1. Start the tool: `./start.sh` on Linux or macOS, double-click `start.bat` on Windows. It needs Python 3.11 or newer. The first start installs what it needs.
2. **Tableau dashboard:** choose a `.twbx` or `.twb` file, a folder with several, or paste a Tableau Public link.
   A `.twbx` is best, because it holds the data. For a `.twb`, keep its data files next to it.
3. **Save results in:** choose a folder. On Windows take a short one, such as `C:\pbi`: the results have long paths, and Windows allows 260 characters. Each run gets a new folder there, and nothing is overwritten.
4. Press **Convert to Power BI** and follow the steps on the screen.

The option **Use Claude Code for formulas no rule covers** works only if the `claude` command is installed and signed in (the desktop app alone does not count); otherwise the window says so and rules are used alone. It sends the formula, and the names of all fields and parameters of that data source, to Claude. It does not send the rows of your data. Check such formulas yourself: they are marked "Written by Claude, review".

## 2. Read the report

Open `MIGRATION_REPORT.md` in the results folder first.

| Status | Meaning | What to do |
|---|---|---|
| Converted | A rule covers everything on the sheet | Compare a few numbers with Tableau |
| Converted, check | It works, but something may differ | Read the note, then compare |
| Not converted | The tool is not sure, so it did not guess | Build this sheet by hand; the note gives the reason |

Notes that start with "Looks" are about the appearance, not the numbers.

"Converted" does not mean the numbers were compared. The report says at the top whether that happened.

## 3. Open it in Power BI

This needs Power BI Desktop, which runs only on Windows. Use a current version.

1. Copy the whole results folder of the workbook to that computer, not only the `.pbip` file.
2. Open the file that ends in `.pbip`.
3. Press **Refresh**. The project opens without data until then. The data is inside the project, so there is nothing to connect.
4. Maps need Azure Maps to be allowed in Power BI.

The data is a copy from the day of the conversion. It does not follow later changes in the source.

## 4. Check the numbers

The `checks` folder holds, for each sheet that converted, a file `<sheet>.expected.csv` with the numbers the tool worked out from Tableau's data. Compare them with the Power BI visual, and compare at least the main totals with Tableau itself.

If a number is wrong, that is a fault of the tool. Report the sheet, both numbers and the note in the report.

## Keep the results private

The results hold your data: in the model, in `checks`, and in `_work`, which has a copy of the unpacked workbook. Delete `_work` and `checks` before you pass the project on. The model still holds the data.
