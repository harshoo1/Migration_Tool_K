# Working on this project

A tool that converts Tableau workbooks to Power BI projects. A sheet is accurate only when its numbers were compared with Tableau's.

## Start of every session

1. Read `docs/STATUS.md`: where the project stands and what is open.
2. Asked to continue, or "what is next"? Use the skill `continue-work`. It picks a task from `docs/TASKS.md`.
3. Before you change how something is converted, read `docs/DESIGN.md` and `docs/DECISIONS.md`. The second lists mistakes already made once.

These files are the project's memory. Nobody can see your chat, so anything the next developer needs must be written there, in the same commit as the work.

## Rules

- Accuracy means the numbers in Power BI match Tableau. Looks are scored separately. Never call a sheet accurate before its numbers were compared.
- Rules first. Add a rule to `migrator/to_dax.py` or `migrator/sheets.py` before relying on Claude for something.
- If a conversion is uncertain, raise `Unsupported` or mark the sheet. Never guess, and never drop a filter silently.
- Every new rule needs a test in `tests/` with expected values worked out by hand, and an SQL twin in `migrator/to_sql.py` when possible.
- Keep it simple. No feature nobody asked for.
- Any screen is dark blue and white.
- This repository is public. Never commit a workbook, client data or personal details. `sample_dashboards/` is ignored on purpose.

## Before each commit

1. `.venv/bin/python -m pytest` passes.
2. `docs/DESIGN.md` is true, above all the "Not converted yet" list.
3. `docs/STATUS.md` and `docs/TASKS.md` say what you finished and what you found.
4. One commit per finished piece. Work on your own branch and open a pull request to `main`.
5. After a push, `.venv/bin/python tools/numbers_result.py` shows the check on Microsoft's engine. A rule is proven only when that matches.

Setup, branches and commands: `CONTRIBUTING.md`.
