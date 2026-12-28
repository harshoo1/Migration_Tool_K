# Working on this project

- Accuracy means the numbers in Power BI match Tableau. Looks are scored separately. Never call a sheet accurate before its numbers were compared.
- Rules first. Add a rule to `migrator/to_dax.py` or `migrator/sheets.py` before relying on Claude for something.
- If a conversion is uncertain, raise `Unsupported` or mark the sheet. Never guess, and never drop a filter silently.
- Every new rule needs a test in `tests/`, and an SQL twin in `migrator/to_sql.py` when possible.
- Run `.venv/bin/python -m pytest` before each commit. One commit per finished piece.
- Keep `docs/DESIGN.md` true when behaviour changes, above all the "Not converted yet" list.
