---
name: visual-mapping
description: How Tableau sheets become Power BI visuals in this project. Use when changing migrator/sheets.py or migrator/report.py, adding a chart type, or explaining why a sheet became a certain visual.
---

# Sheet to visual mapping

`migrator/sheets.py` picks the visual. `migrator/report.py` writes it. Keep the two apart: deciding never touches JSON, and writing never decides.

| Tableau sheet | Power BI visual |
|---|---|
| No measure on an axis, categories on rows only | `tableEx` |
| No measure on an axis, categories on columns too | `pivotTable` |
| Measures on both axes | `scatterChart` |
| Automatic or Line mark with a date category | `lineChart` |
| Line with Circle on a dual axis, same measure | `lineChart` with markers |
| Bar, or Automatic without a date | `columnChart` / `barChart`, stacked by colour |
| Bar where the colour is also an axis level | `clusteredColumnChart` / `clusteredBarChart` |
| Area | `stackedAreaChart` |
| Pie | `pieChart` |
| Circle, Shape or Square with one measure axis | `lineChart` with markers and no line |
| Empty sheet with a title | `tableEx` holding the title text |
| Map, Gantt, Density, Polygon | Not converted: marked by hand |

## Rules for adding a mapping

1. Anything that can change a number sets `manual` or `check` on the visual. Anything that only changes looks goes in `looks`.
2. Never drop a filter silently. An unknown filter makes the sheet `manual`.
3. Filters driven by a parameter go into the measures (`gated`), because calculated columns are fixed at refresh.
4. Fill `Field.sql` as well, so the sheet keeps its expected numbers.
5. Add a test, then run the sample and read `MIGRATION_REPORT.md`.
