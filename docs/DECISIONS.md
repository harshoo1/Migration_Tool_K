# Decisions and lessons

Newest last. Add a line when something is decided, or when a mistake taught something the code does not show.

## Decided by the project owner

| Date | Decision |
|---|---|
| 2026-12-28 | Accuracy means visuals whose numbers match Tableau. Looks and behaviour are scored separately |
| 2026-12-28 | Tableau to Power BI first. Power BI to Tableau is a later phase |
| 2026-12-28 | One click: a small window asks for the dashboard (file, folder or link) and the results folder, shows live progress, works with Python rules and calls Claude Code if it is installed |
| 2026-12-28 | No guessing, no useless features, keep it simple, check continuously, work in phases with commits and documents |
| 2026-12-28 | Any screen is dark blue (KPMG-like) and white |
| 2026-12-28 | The Urban Audit sample may be public |
| 2026-12-29 | The other dashboards stay on the owner's computer and are not pushed |
| 2026-12-29 | Everything needed to continue lives in this repository, so that several developers and their Claude can work on it |

## Decided while building

| Decision | Why |
|---|---|
| Numbers are checked on SQL Server Analysis Services, on GitHub's Windows machine | The owner has no Windows computer and no access to Power BI online. Analysis Services runs the same formula language |
| Expected numbers come from SQL on Tableau's Hyper engine | Tableau answers extract-based sheets the same way, and it does not depend on the DAX |
| The output is a PBIP project: TMSL `model.bim` (level 1600) and a PBIR report | Text files that can be validated and compared |
| Data is packed in the model | The report needs no file paths or gateway |
| No `WINDOW` or `OFFSET` in DAX | It is not certain that Analysis Services 2022 has them, and then the rule could not be proven |
| Claude gets formulas and field names, never rows | Client data must not leave the computer |

## Lessons

- **FIXED results count once.** Tableau takes each result of a FIXED formula once, not once per row ([help page](https://help.tableau.com/current/pro/desktop/en-us/calculations_calculatedfields_lod_overview.htm)). An early rule summed it over the rows and showed 2,670,828 instead of 262. The SQL twin had the same mistake, so the check could not see it. Derive the SQL from Tableau's meaning, and look at whether the size of a number makes sense.
- **How often FIXED results count inside a formula** is not in Tableau's help. It was read off two published dashboards on 2026-12-29, where the two readings give different numbers. [Software Retail Analytics](https://public.tableau.com/views/SoftwareRetailAnalytics/d2_CustomerInsights): only FIXED results, once for each customer (45 days, churn 100%, order value $666.25; by row it would be 41, 1,202% and $662.48). [E-Commerce Software Sales](https://public.tableau.com/views/E-CommerceSoftwareSalesDashboard/Dashboard): with a condition on the row, once for each row (67 days, and nine changes by channel, payment and country that agree to the decimal, such as Canada +12.9%; once for each customer gives +6.9%).
- **A constant belongs to no related table.** On the churn ring of the first dashboard, SUM of a field that is 1.0 equals 1 and not the 48,000 rows: the ring is exactly half full. We had summed it over the rows.
- **Look for the published dashboard.** A downloaded workbook often names its address (`derived-from`). Its screen shows Tableau's own numbers, which settles a doubt that neither the help nor our numbers check can.
- **A note in the report is not a check.** Until 2026-12-29 a FIXED formula next to a context filter was converted with a note to check it. The pilot led us to test it: 10 sheets of two dashboards had wrong numbers, and 6 more could not be tested. The numbers check could not see it, because the SQL made the same mistake as the DAX. If a difference can be tested in the data, test it; if not, refuse.
- **Hyper's `regexp_replace` changes only the first match** unless a fourth argument `'g'` is given. Expected numbers use `'g'`; whether Tableau does is to be confirmed on a Tableau screen (task 15).
- **Read the DAX of a new rule.** The rule for context filters first applied such a filter twice when it read a parameter. The expected numbers were right, so nothing showed it on this computer; only the generated text did. Give every variant of a rule (here: with a parameter) its own test sheet, so that Microsoft's engine sees it.
- **Hyper rounds the average of whole numbers to six decimals.** Expected averages are therefore worked out on real numbers (`total_of`). Do not loosen the comparison instead.
- **Hyper has some of Tableau's own functions** in the schema `tableau`, such as `tableau.dateparse` and `tableau.regexp_replace`. Use them for expected numbers instead of an imitation. That showed our DATEPARSE turning month 13 into January of the next year.
- **NULLIF is not in Tableau's help**, but published workbooks use it. It is read as in SQL: empty if both values are equal, else the first. Global Software uses it for refund rates, and the customer groups that follow from them (99.90% repeat customers) agree with [Tableau's screen](https://public.tableau.com/views/SoftwareRetailAnalytics/d2_CustomerInsights) on 2026-12-29.
- **A table calculation can name its field in two ways:** by the name on the sheet (`none:product:nk`) or by the plain field (`product`). Only the first was read until 2026-12-29, and sheets were refused without need.
- **Percent of total after a running total divides by the total of the values, not by the sum of the running totals.** Tableau's help page for the Pareto chart shows the line ending at 100%, with the first bar near its own share of about 14%.
- **An unsorted text field runs in alphabetical order.** Tableau's help describes the order (ICU, numbers inside text read as numbers) but not the default. The [E-Commerce dashboard](https://public.tableau.com/views/E-CommerceSoftwareSalesDashboard/Dashboard) shows it: `INDEX()` numbers Canada 1, Netherlands 2, Spain 3, though Spain has the largest value.
- **Look a field up in the sheet's own list, never by taking its name apart.** Measure Values named fields like `usr:Max Sales:qk`, and the tool lost the table calculation behind such a name until 2026-12-29.
- **Two-step colours use the two ends of the palette, and `reverse` swaps them.** Seen on a [published dashboard](https://public.tableau.com/views/EmailMarketingCampaignDashboard_16951221887730/OverviewDashboard): with the middle at 0, growth of "sent" by -3.6% is red and "bounced" by +0.4 points is red too, whose scale is reversed. All 23 figures of the first four boxes that are not empty have the colour this rule gives.
- **On stacked bars, a percent of total counts the colour along with the axis.** Guides disagree or are vague. A [published dashboard](https://public.tableau.com/views/12-3_GameLogDashboard_17534330076730/GameDashboard) shows it: in "Items by Level", along Table (Down), 6, 4 and 5 users of different colours are 37.5%, 25% and 31.25%, all of the same 16. In "User Status by Tutorial", along Table (Across), each bar is a whole: 337 of 676 users is 50%, so a distinct count divides by the distinct total and not by the sum of the parts.
- **`include-future` of a relative date filter is unclear.** A [guide of 2016](https://tableauandbehold.com/2016/06/29/how-tds-twb-files-work-xml/) says true means "to date". The name, Tableau's help and a published workbook ([Sales Summary](https://public.tableau.com/views/ExecutiveSalesforce_10_01_2/SalesSummary), which adds its own filter to hide later dates) point to the opposite. Until a Tableau screen settles it, a sheet where the two readings differ is refused. With that, 2015 Q2 (4,978K, 192, 193 and 12,959) and six older quarters agree with its screen.
- **Tutorials contradict each other** on such details. Only Tableau's help and real files count.
- **"Converted" has been wrong before.** Sheets with nothing on them were once reported as converted. Read the generated output, not only the counts.
- **Top N comes before other filters** in Tableau, and FIXED comes before dimension filters ([order of operations](https://help.tableau.com/current/pro/desktop/en-us/order_of_operations.htm)). Power BI applies all of them together.
- **A filter on a measure works on whole rows of a matrix** in Power BI, not on its cells ([SQLBI](https://www.sqlbi.com/articles/applying-a-measure-filter-in-power-bi/)). Our filters on totals were wrong there until 2026-12-29, and the numbers check could not see it, because its query tests every cell. Sources also disagree on whether ALLSELECTED sees such a filter. So in both cases the filter goes inside the measures.
- **Matching numbers do not prove a chart can be drawn.** Until 2026-12-29 charts got a legend and several numbers together, which Power BI does not accept. The numbers check runs a query, not the chart, so it passed.
- **Two tables can sort text by different rules** (for example `en_US_CI` and `binary`). Hyper then refuses to join them until both use `COLLATE "binary"`.
- **Tableau accepts one-word field names without brackets**, as in `Party+[Gender]`.
- **Fields of a formula can be missing or unconverted.** Check `Model.blocked` before using one, or the measure names something that does not exist.
- **Analysis Services on GitHub:** the instance name CHECK is reserved, so it is called NUMBERS, and it is found through the SQL Browser service.
- **SUMMARIZECOLUMNS leaves out rows whose numbers are all empty.** The comparison counts them instead of failing.
- **A table with a field on Detail was converted with its total, and nothing said so** until 2026-12-29. Tableau writes one number for each value of that field. When a rule leaves a field out, the report must name it.
- **Unions and pivots were read off real files,** because Tableau's schema and help do not say it all (2026-12-29). A pivot in the Urban Audit extract has 906 rows for every pivoted column, empty values included, and takes its labels from `<tag>`, not from the file's heading. A [public workbook with a union](https://github.com/geetikrishna97/Relationship-Joins-Union-Using-Tableau) has an extract where `Sheet` holds the sheet name and merged fields the first value that is not empty. A [union of 12 trip files](https://github.com/windyguo2046/Tableau-Citibike-HW20) lists one column "Birth Year" for files that say "birth year", but two for "Start Time" and "starttime": case does not matter, spaces do.
- **One text connection serves its whole folder.** It is named after one file, and `table='[june#csv]'` says which file is meant. Until 2026-12-29 the tool read the named file for every table: a join of two files with the same headings would have read one file twice, without a word.
- **"90%" in a number column** is refused. A public workbook has such a column, but nothing in it shows whether Tableau reads 90, 0.9 or nothing.
- **One sheet must never stop a workbook.** A parameter on the Colour of a map raised a `KeyError`, and a dashboard of 46 sheets gave nothing. `SheetConverter.convert` now reports a fault as a gap of that sheet. `tools/try_all.py` lists such sheets under "The tool has a fault": fix them first.
- **Passing file checks is not enough.** Other tools produced models that passed validation and were still refused by Power BI Desktop. Ours has not been opened in Power BI yet.
