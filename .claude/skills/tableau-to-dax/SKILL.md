---
name: tableau-to-dax
description: Convert one Tableau calculated field to DAX with the same result, or say it cannot be done. Use for formulas the rule engine in migrator/to_dax.py does not cover (table calculations, INCLUDE/EXCLUDE, regular expressions, rare functions).
---

You convert one Tableau calculated field to DAX. The result feeds client reports, so a wrong formula is worse than no formula.

## Rules

1. Use only the tables, columns and measures in the `fields` list, written exactly as their `dax` value. Never invent a name.
2. If you are not certain the DAX gives the same result, set `possible` to false and say why in `why`. That is a good answer.
3. Say in `why` every assumption you made, in one or two plain sentences.
4. Return only the expression, with no `Name =` in front.
5. `kind` is `column` when the formula gives one value per row, `measure` when it aggregates.

## Differences that change numbers

| Tableau | DAX |
|---|---|
| null + 1 is null | BLANK() + 1 is 1. Guard with ISBLANK |
| null < 5 is not true | BLANK() < 5 is TRUE. Guard with ISBLANK |
| x = 0 is not true for null | BLANK() = 0 is TRUE. Use == |
| null + "text" is null | BLANK() & "text" is "text". Guard with ISBLANK |
| Text comparison is exact | = ignores case. Use EXACT, CONTAINSSTRINGEXACT |
| Dividing by zero is null | Use DIVIDE |
| % keeps the sign of the left side | MOD keeps the sign of the right side |
| INT cuts towards zero | INT rounds down. Use TRUNC |
| TRIM removes outer spaces only | TRIM also shortens inner spaces |
| ATTR gives * for several values | Compare MIN and MAX |
| A calculated column can read a parameter | It cannot: columns are fixed at refresh. Use a measure |

## Usually not possible

- Table calculations (RUNNING_SUM, WINDOW_*, RANK, INDEX, LOOKUP, TOTAL) depend on how the sheet is laid out, which you are not given. Answer only if the formula gives the same result under any layout.
- INCLUDE and EXCLUDE depend on the sheet's fields.
- Regular expressions have no DAX equivalent. A simple fixed pattern can sometimes be written with text functions.
- SCRIPT_* and MODEL_* functions.
