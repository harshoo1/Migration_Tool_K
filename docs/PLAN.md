# Plan

The tool converts with written rules first, uses Claude Code only where no rule fits, and counts a visual as done only when its numbers match Tableau. The target is at least 95% of visuals proven, with everything else listed openly.

The state of each phase is in [STATUS.md](STATUS.md), the open tasks in [TASKS.md](TASKS.md).

## How accuracy is measured

Zero errors cannot be promised for every workbook, because some Tableau features have no Power BI equivalent. What can be enforced is zero silent errors: every item is either proven or listed with a reason.

- **Number accuracy:** visuals whose data matches Tableau, divided by all visuals in the workbook. Visuals that are not supported stay in the total.
- **Match rule:** same rows and same values within the rounding tolerance, in the saved view and with other filter values.
- **Look and behaviour:** scored separately, on chart type, fields, sorting, colours, labels, layout, filters and actions.
- **Gate:** at least 95% number accuracy on every supported workbook, not only on average.
- **Honest testing:** some workbooks are held back and never used while building.

## Phases

Each phase ends at a gate.

| Phase | What gets built | Gate |
|---|---|---|
| 1. Plan | This plan, the accuracy definition, the scope | Plan agreed |
| 2. Test bench | Sample workbooks, reference numbers, the comparison tool | The comparison catches errors planted on purpose |
| 3. One simple workbook, end to end | A thin version of every step | Opens in Power BI, all its numbers match |
| 4. Data and model | Sources, tables, relationships, missing files | Row counts and totals match on every sample |
| 5. Formulas | Rule library, then Claude Code for the rest | At least 95% of formulas proven, none silently wrong |
| 6. Visuals and dashboards | Charts, layout, filters, actions, formatting | At least 95% of visuals proven, look agreed |
| 7. Pilot | Held-back workbooks, scorecard, user guide | At least 95% on unseen workbooks |
| 8. Power BI to Tableau | The reverse direction, planned separately | Set after phase 7 |

Quote 95% as a target until phase 7 has measured it.

## What gets converted

| Tableau | Power BI | Difficulty |
|---|---|---|
| Connections, custom SQL, extracts | Power Query sources and tables | Medium |
| Joins, relationships, blends | Model relationships or merged tables | High for blends |
| Row-level and aggregate formulas | DAX columns and measures | Low |
| FIXED, INCLUDE, EXCLUDE | DAX with explicit filter handling | High |
| Table calculations | DAX measures | High |
| Parameters, sets, groups | Parameter tables, slicers, columns | Medium |
| Worksheets and dashboards | Visuals and report pages | Medium |
| Actions, tooltips, stories | Interactions, drill-through, tooltip pages, bookmarks | Medium to high |

Not in the first version: Tableau Prep flows and server permissions. Row-level security would be converted but always signed off by a person.

## What others offer

Figures are each author's own and were not tested. None publishes a test method behind a claim of 95% or more.

| Tool | Claim | Gap |
|---|---|---|
| [Pulse Convert](https://natlawreview.com/press-releases/pulse-convert-redefines-tableau-power-bi-migration-75-90-accuracy-free-5) | 75 to 90% | Does not say how accuracy is measured |
| [BiChart](https://bichart.ai/tableau-to-power-bi) | Up to 99% on its top tier | No method given |
| [TableauToPowerBI](https://github.com/cyphou/TableauToPowerBI) (MIT) | 30 of 44 test files | Some complex formulas come out blank |
| [Tableau Migration Accelerator](https://github.com/rasgiza/tableau-migration-accelerator) (MIT) | About 80% automated | Table calculations are left as stubs |
| [t2pbi](https://github.com/AGiorni/tableau-to-powerbi-migrator) | Own score 72 to 89% | Does not compare data with Tableau |
