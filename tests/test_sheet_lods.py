"""INCLUDE and EXCLUDE: totals with one field more or fewer than the sheet shows. Expected values are worked out by hand.

Sales by item (a, b, c, d, e) in 2020: 10, 30, 10, 40, 5 = 95. In 2021: 20, 5, 10, 0, no row = 35. In 2022: 30, 15, 20, 0, empty = 65.
"""

import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import FOUR, ITEM, MONTH, SUM, YEAR, sheet, top

FORMULAS = {
    "average item": "AVG({INCLUDE [Item] : SUM([Sales])})", "largest item": "MAX({INCLUDE [Item] : SUM([Sales])})",
    "by name and month": "AVG({INCLUDE [Item], MONTH([Date]) : SUM([Sales])})", "nothing added": "SUM({INCLUDE : SUM([Sales])})",
    "all items": "SUM({EXCLUDE [Item] : SUM([Sales])})", "mean of all items": "AVG({EXCLUDE [Item] : AVG([Sales])})",
    "share": "SUM([Sales]) / SUM({EXCLUDE [Item] : SUM([Sales])})", "all months": "MIN({EXCLUDE DATETRUNC('month', [Date]) : SUM([Sales])})",
    "all items, all years": "SUM({EXCLUDE [Item], [Year] : SUM([Sales])})", "against the average": "SUM([Sales]) - AVG({INCLUDE [Item] : SUM([Sales])}) * 2",
    "by a moved date": "AVG({INCLUDE [Date] + [Parameters].[N] : SUM([Sales])})",
    "row mixed in": "SUM({INCLUDE [Item] : SUM([Sales])} * [Sales])", "how many": "COUNTD({INCLUDE [Item] : SUM([Sales])})",
    "both": "SUM({INCLUDE [Item] : SUM([Sales])} - {EXCLUDE [Year] : SUM([Sales])})",
}


def show(name, rows, cols=(), filters="", field=""):
    return sheet(name, rows, cols, "", filters, field or name)


SHEETS = {
    "average item": show("average item", [], [YEAR]), "average of all": show("average of all", [], field="average item"),
    "average of four": show("average of four", [], [YEAR], FOUR, "average item"), "average by item": show("average by item", [ITEM], field="average item"),
    "largest item": show("largest item", [], [YEAR]), "by name and month": show("by name and month", [], [YEAR]),
    "nothing added": show("nothing added", [ITEM]),
    "all items": show("all items", [ITEM]), "all items of a year": show("all items of a year", [ITEM], [YEAR], field="all items"),
    "all of four items": show("all of four items", [ITEM], filters=FOUR, field="all items"), "not shown": show("not shown", [], [YEAR], field="all items"),
    "mean of all items": show("mean of all items", [ITEM]), "share": show("share", [ITEM], [YEAR]), "all months": show("all months", [], [MONTH]),
    "all items, all years": show("all items, all years", [ITEM], [YEAR]), "against the average": show("against the average", [], [YEAR]),
    "top item": show("top item", [ITEM], filters=top("[Parameters].[N]"), field="average item"),
    # Refused:
    "by a moved date": show("by a moved date", [], [YEAR]),
    "row mixed in": show("row mixed in", [], [YEAR]), "how many": show("how many", [], [YEAR]), "both": show("both", [], [YEAR]),
    "all after a parameter": show("all after a parameter", [ITEM], filters=top("[Parameters].[N]"), field="all items"),
    "beside a rank": show("beside a rank", [ITEM], field="all items").replace("<text column='[d].[tc]'/>", "<text column='[d].[tc]'/><text column='[d].[rank]'/>").replace(
        "</datasource-dependencies>", "<column-instance column='[Sales]' derivation='Sum' name='[rank]' type='quantitative'>"
        + base.calc("Rank", "Columns", rank_options="Competition,Descending") + "</column-instance></datasource-dependencies>"),
}
REFUSED = ["by a moved date", "row mixed in", "how many", "both", "all after a parameter", "beside a rank"]


def book(folder: Path) -> Path:
    return base.book(folder, FORMULAS, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lods")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


@pytest.mark.parametrize("name, expected", [
    ("average item", {("2020",): 19, ("2021",): 8.75, ("2022",): 16.25}),  # an empty total does not count
    ("average of all", {(): 39}), ("average of four", {("2020",): 22.5, ("2021",): 8.75, ("2022",): 16.25}),
    ("average by item", {("a",): 60, ("b",): 50, ("c",): 40, ("d",): 40, ("e",): 5}),
    ("largest item", {("2020",): 40, ("2021",): 20, ("2022",): 30}),
    ("by name and month", {("2020",): 19, ("2021",): 8.75, ("2022",): 16.25}),
    ("nothing added", {("a",): 60, ("b",): 50, ("c",): 40, ("d",): 40, ("e",): 5}),
    ("all items", {(i,): 195 for i in "abcde"}), ("all of four items", {(i,): 190 for i in "abcd"}),
    ("not shown", {("2020",): 95, ("2021",): 35, ("2022",): 65}),
    ("mean of all items", {(i,): 15 for i in "abcde"}),  # 195 over 13 numbers
    ("all months", {(m,): 195 for m in ("2020-01", "2020-02", "2020-03", "2020-05")}),
    ("against the average", {("2020",): 57, ("2021",): 17.5, ("2022",): 32.5}),
    ("top item", {("a",): 60}),
])
def test_numbers(done, name, expected):
    assert done[1][name]["status"] != "manual", done[1][name]
    assert base.numbers(done, name) == expected


def test_cells_of_a_table(done):
    years = {"2020": 95, "2021": 35, "2022": 65}
    r = base.numbers(done, "all items of a year")
    assert r == {(i, y): t for i in "abcde" for y, t in years.items() if (i, y) != ("e", "2021")}
    assert set(base.numbers(done, "all items, all years").values()) == {195}
    r = base.numbers(done, "share")
    assert (r[("a", "2020")], r[("c", "2022")], r[("e", "2022")]) == (round(10 / 95, 6), round(20 / 65, 6), None)


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_sheets_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
