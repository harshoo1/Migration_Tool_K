# First check on Windows (task 14)

Nobody has opened a result in Power BI Desktop yet, and `start.bat` has never been run. This check shows whether both work. No Power BI account is needed.

## 1. Install

- [Python 3.12](https://www.python.org/downloads/), 64-bit, with the "py launcher" option left on
- [Git](https://git-scm.com/download/win)
- [Power BI Desktop](https://aka.ms/pbidesktopstore), the current version
- [Tableau Public](https://public.tableau.com/app/discover), the free desktop app, to see the original
- Optional: Claude Code

## 2. Get the project

Use short folders. The results have long paths, and Windows allows 260 characters in total.

```bat
cd C:\
git clone https://github.com/harshoo1/Migration_Tool_K.git
mkdir C:\pbi
```

If `C:\` is not writable, use another short folder.

## 3. Convert the sample

1. Double-click `C:\Migration_Tool_K\start.bat`. The first start installs what it needs, then the window opens.
2. Choose the `.twbx` file in `C:\Migration_Tool_K\sample_dashboards\Tableau_samples`.
3. Save the results in `C:\pbi` and press **Convert to Power BI**.
4. Expect 16 of 16 sheets converted.

If the window does not start, copy the error text and use this instead:

```bat
cd C:\Migration_Tool_K
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
for %f in (sample_dashboards\Tableau_samples\*.twbx) do .venv\Scripts\python -m migrator run "%f" --out C:\pbi
```

## 4. Open it in Power BI Desktop

1. In the new folder under `C:\pbi`, open the file that ends in `.pbip`.
2. If an error appears, copy its full text. That is the most useful result of all.
3. Press **Refresh**. The project opens without data until then.
4. Open the same `.twbx` in Tableau Public and put both next to each other.

## 5. Compare

| Look at | Question |
|---|---|
| Each visual | Does it show, without an error icon? |
| Numbers | Same as in Tableau for two or three cities? `checks\*.expected.csv` holds the expected numbers for the saved choice |
| City choice and other filters | Do they change all visuals, with the same numbers as Tableau? |
| Charts | Same type, order, colours, labels, target lines? |
| Layout | Is everything in its place and readable? |

Then do the same with one or two other dashboards. These stay on your computer: never commit a workbook, its results or screenshots of private data, because the repository is public.

## 6. Report

Write one line per problem: dashboard, sheet, what Tableau shows, what Power BI shows. Keep a screenshot of both. Add the findings to `docs/STATUS.md` and new tasks to `docs/TASKS.md`, in a branch `task/14-windows-check`.

With Claude Code: open `C:\Migration_Tool_K` and say "do task 14 with me".
