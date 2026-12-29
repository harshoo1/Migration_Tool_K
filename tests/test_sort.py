"""The order of the values on a chart. Sales by item: a 60, b 50, c 40, d 40, e 5."""

import csv
import json
import re
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_lines import chart
from test_top_moving import ITEM, SUM, YEAR, moving, sheet

LARGEST = f"<computed-sort column='[d].[{ITEM}]' direction='DESC' using='[d].[{SUM}]'/>"
SHELF = f"<shelf-sorts><shelf-sort-v2 dimension-to-sort='[d].[{ITEM}]' direction='ASC' is-on-innermost-dimension='true' measure-to-sort-by='[d].[{SUM}]' shelf='columns'/></shelf-sorts>"
OTHER = f"<computed-sort column='[d].[{ITEM}]' direction='DESC' using='[d].[usr:per item:qk]'/>"
BACKWARDS = f"<natural-sort column='[d].[{ITEM}]' direction='DESC'/>"


def by_hand(*items):
    return f"<manual-sort column='[d].[{ITEM}]' direction='ASC'><dictionary>" + "".join(f"<bucket>&quot;{i}&quot;</bucket>" for i in items) + "</dictionary></manual-sort>"


def with_other(xml):
    """The sheet also knows a total that it does not show."""
    return xml.replace("</datasource-dependencies>", "<column-instance column='[per item]' derivation='User' name='[usr:per item:qk]' type='quantitative'/></datasource-dependencies>")


SHEETS = {
    "no order": chart("no order"), "largest first": chart("largest first", filters=LARGEST), "from the axis": chart("from the axis", filters=SHELF),
    "by hand": chart("by hand", filters=by_hand("c", "a", "e", "b")), "by a hidden total": with_other(chart("by a hidden total", filters=OTHER)),
    "backwards": chart("backwards", filters=BACKWARDS), "table": sheet("table", [ITEM], filters=LARGEST),
    "table by hand": sheet("table by hand", [ITEM], filters=by_hand("c", "a")),
    "matrix by hand": sheet("matrix by hand", [YEAR], [ITEM], filters=by_hand("c", "a", "e", "b", "d")),
    "two fields by hand": chart("two fields by hand", across=(YEAR, ITEM), filters=by_hand("d", "a")),
    # Refused: the calculation would run the other way.
    "running backwards": sheet("running backwards", [], [YEAR], moving(-1, 0), f"<natural-sort column='[d].[{YEAR}]' direction='DESC'/>"),
    # In alphabetical order, and the report says so:
    "two orders": chart("two orders", filters=LARGEST + BACKWARDS),
    "two fields": chart("two fields", across=(YEAR, ITEM), filters=LARGEST),
}


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sort")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    orders = {}
    for p in out.rglob("visual.json"):
        v = json.loads(p.read_text())["visual"]
        if "sortDefinition" in v.get("query", {}):
            title = v["visualContainerObjects"]["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"].strip("'")
            orders[title] = [(next(iter(x["field"].values()))["Property"], x["direction"]) for x in v["query"]["sortDefinition"]["sort"]]
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}, orders


@pytest.mark.parametrize("name, field, direction", [
    ("no order", "Item", "Ascending"), ("largest first", "Sum of Sales", "Descending"), ("from the axis", "Sum of Sales", "Ascending"),
    ("by hand", "Item (in order)", "Ascending"), ("by a hidden total", "per item", "Descending"), ("backwards", "Item", "Descending"),
    ("table", "Sum of Sales", "Descending"),
])
def test_order(done, name, field, direction):
    ((got, way),) = done[2][name]
    assert got.startswith(field) and way == direction and not any("alphabetical" in x for x in done[1][name]["looks"])


@pytest.mark.parametrize("name", ["two orders", "two fields"])
def test_an_order_that_is_not_carried_over_is_named(done, name):
    assert all(way == "Ascending" for _, way in done[2][name]) and any("alphabetical" in x for x in done[1][name]["looks"])


def test_a_calculation_along_a_reversed_field_is_refused(done):
    assert done[1]["running backwards"]["status"] == "manual"


def in_order(done, table_column):
    model = json.loads(next(done[0].rglob("model.bim")).read_text(encoding="utf-8"))["model"]
    columns = {c["name"]: c for t in model["tables"] for c in t["columns"]}
    copy = columns[table_column]
    return copy["expression"], columns[copy["sortByColumn"]]


@pytest.mark.parametrize("name, places", [
    ("by hand", '"c", 1, "a", 2, "e", 3, "b", 4, 5)'), ("table by hand", '"c", 1, "a", 2, 3)'), ("matrix by hand", '"c", 1, "a", 2, "e", 3, "b", 4, "d", 5, 6)'), ("two fields by hand", '"d", 1, "a", 2, 3)'),
])
def test_an_order_by_hand_is_kept_by_the_model(done, name, places):
    assert not any("alphabetical" in x for x in done[1][name]["looks"]) and done[1][name]["status"] == "converted"
    used = next(p.read_text(encoding="utf-8") for p in done[0].rglob("visual.json") if f"'{name}'" in p.read_text(encoding="utf-8"))
    column = re.search(r'"Property": "(Item \(in order\)[^"]*)"', used).group(1)
    shown, place = in_order(done, column)
    assert shown.endswith("[Item]") and place["expression"].endswith(places) and place["isHidden"]


def test_the_numbers_stay_with_their_values(done):
    head, *rows = csv.reader(open(done[0] / "checks" / "table by hand.expected.csv", encoding="utf-8"))
    assert {r[0]: float(r[1]) for r in rows} == {"a": 60, "b": 50, "c": 40, "d": 40, "e": 5}


def test_the_check_groups_by_the_hidden_column_as_power_bi_does(done):
    query = (done[0] / "checks" / "table by hand.dax").read_text(encoding="utf-8")
    grouped, shown = query.split("\n),\n")
    assert "SUMMARIZECOLUMNS" in grouped and "(place)" in grouped and "(place)" not in shown
