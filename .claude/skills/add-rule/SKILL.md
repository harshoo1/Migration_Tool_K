---
name: add-rule
description: How to add or change a conversion rule in this project (a formula, table calculation, filter or chart), with its proof. Use before editing migrator/to_dax.py, to_sql.py, fields.py, sheets.py, semantic.py or workbook.py.
---

# Add a conversion rule

1. **Find out what Tableau does.** Use Tableau's own help pages, not memory or tutorials. If it stays unclear for some case, refuse that case.
2. **See how workbooks store it.** Look at the XML of real files (`.twbx` is a zip), and at Tableau's schema: https://github.com/tableau/tableau-document-schemas
3. **Read it strictly** in `workbook.py`. An attribute you do not know means "not supported", never "ignore".
4. **Write the DAX** in `to_dax.py` (formulas) or `sheets.py` (what depends on the sheet). List new DAX functions in `check.py`.
5. **Write the SQL twin** in `to_sql.py` or `sheets.py`. It must come from Tableau's meaning, not from your DAX: if both share one misunderstanding, the check passes and the number is wrong.
6. **Guard the data.** If the rule is right only for some data (no ties, no gaps), add a query to `Visual.must_hold`. A sheet whose query is not true is refused.
7. **Test** with a few rows and values worked out by hand, plus one test per case you refuse. `tests/test_whole_sheet.py` and `tests/test_top_moving.py` show how. Their `book()` workbooks also run on Microsoft's engine.
   A new test workbook must be added to `BOOKS` and the convert step in `.github/workflows/check-numbers.yml`.
8. **Look at real workbooks:** `.venv/bin/python tools/try_all.py` before and after. Check one changed sheet by an independent calculation, for example plain Python over the data. A total far too large usually means rows were counted twice.
9. **Prove it:** push, then `.venv/bin/python tools/numbers_result.py`.
