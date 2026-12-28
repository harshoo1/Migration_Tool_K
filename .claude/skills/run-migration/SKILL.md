---
name: run-migration
description: Run the Tableau to Power BI migration tool on a workbook, folder or link and read the result. Use when asked to migrate, convert or test a Tableau dashboard in this project.
---

# Run a migration

```bash
.venv/bin/python -m migrator run "<file, folder or link>" --out "<results folder>"
```

Add `--no-claude` to use rules only. Without arguments, `python -m migrator` opens the window.

## Read the result

1. Open `MIGRATION_REPORT.md` in the new folder. "File problems" must be 0.
2. Sheets marked "Not converted" come first: their numbers are wrong or missing.
3. Formulas marked "Written by Claude, review" are unproven until someone compares their numbers.
4. `checks/<sheet>.expected.csv` holds the numbers Tableau's own engine gives. `checks/<sheet>.dax` returns the same table from Power BI.

## Never

- Never call a sheet accurate because it converted. It is accurate only after its numbers were compared in Power BI.
- Never edit the generated project to hide a problem. Fix the rule, add a test, run again.
