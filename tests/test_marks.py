"""Gantt bars used as thin lines, and colour on only some of the marks. Uses the rows of test_top_moving."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, SUM, YEAR, calc, sheet

FORMULAS = {"target": "SUM([Sales]) * 2", "largest": "MAX([Sales])",
            "unit": "s~IF [Parameters].[N] = 1 THEN '$' ELSE '' END", "last day": "d~{FIXED : MAX([Date])}", "own unit": "s~IF [Sales] > 20 THEN '$' ELSE '' END"}
DETAIL = "<lod column='[d].[none:{}:nk]'/>"
BIG, TARGET = "usr:largest:qk", "usr:target:qk"
COLOR = f"<color column='[d].[{ITEM}]'/>"


SAME = "<style><style-rule element='axis'><encoding attr='space' scope='rows' synchronized='true' type='space'/></style-rule></style>"


def chart(name, panes, rows, cols=(YEAR,), style=""):
    """panes: (mark, the axis it is drawn on, its encodings)."""
    extra = "".join(f"<column-instance column='[{n}]' derivation='User' name='[usr:{n}:qk]' type='quantitative'/>"
                    f"<column-instance column='[{n}]' derivation='None' name='[none:{n}:nk]' type='nominal'/>" for n in FORMULAS)
    body = "".join(f"<pane y-axis-name='[d].[{axis}]'><mark class='{mark}'/><encodings>{e}</encodings></pane>" for mark, axis, e in panes)
    x = sheet(name, rows, cols).replace("</datasource-dependencies>", extra + "</datasource-dependencies>")
    return x[:x.index("<panes>")] + f"{style}<panes>{body}</panes>" + x[x.index("</panes>") + 8:]


SHEETS = {
    "bar and target": chart("bar and target", [("Bar", SUM, ""), ("GanttBar", TARGET, "")], [SUM, TARGET]),
    "same scale": chart("same scale", [("Bar", SUM, ""), ("GanttBar", TARGET, "")], [SUM, TARGET], style=SAME),
    "ticks": chart("ticks", [("GanttBar", SUM, "")], [SUM]),
    "one colour of bars": chart("one colour of bars", [("Bar", SUM, COLOR)], [SUM]),
    "two numbers by colour": chart("two numbers by colour", [("Bar", SUM, COLOR), ("Bar", BIG, COLOR)], [SUM, BIG]),
    "two numbers, colour on the rows": chart("two numbers, colour on the rows", [("Bar", SUM, COLOR), ("Bar", BIG, COLOR)], [ITEM, SUM, BIG]),
    "one unit": chart("one unit", [("Line", SUM, DETAIL.format("unit") + DETAIL.format("last day"))], [SUM]),
    "share with a unit": sheet("share with a unit", [ITEM], calc=calc("PctTotal", "Columns")).replace("</datasource-dependencies>",
        "<column-instance column='[unit]' derivation='None' name='[none:unit:nk]' type='nominal'/></datasource-dependencies>").replace("<encodings>", "<encodings>" + DETAIL.format("unit")),
    # Refused, because the numbers or the picture would be wrong:
    "real gantt": chart("real gantt", [("GanttBar", SUM, f"<size column='[d].[{TARGET}]'/>")], [SUM]),
    "colour on the bars only": chart("colour on the bars only", [("Bar", SUM, COLOR), ("GanttBar", BIG, "")], [SUM, BIG]),
    "colour on the line only": chart("colour on the line only", [("Line", BIG, COLOR), ("Circle", BIG, "")], [BIG, BIG]),
    "unit of each row": chart("unit of each row", [("Line", SUM, DETAIL.format("own unit"))], [SUM]),
    "two numbers, two splits": chart("two numbers, two splits", [("Bar", SUM, COLOR), ("Bar", BIG, COLOR)], ["tmn:Date:ok", SUM, BIG]),
}
REFUSED = list(SHEETS)[8:]


def book(folder: Path) -> Path:
    return base.book(folder, FORMULAS, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("marks")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name):
    assert done[1][name]["status"] != "manual", done[1][name]
    head, *found = csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8"))
    return head, sorted(found)


def test_target_line_keeps_both_numbers(done):
    # Sales by year: 95, 35, 65. The target is twice that.
    assert rows(done, "bar and target") == (["Year", "Sales", "target"], [["2020", "95", "190"], ["2021", "35", "70"], ["2022", "65", "130"]])
    assert rows(done, "ticks")[1] == [["2020", "95"], ["2021", "35"], ["2022", "65"]]
    assert len(rows(done, "one colour of bars")[1]) == 14


def test_a_field_with_one_value_splits_nothing(done):
    assert rows(done, "one unit")[1] == [["2020", "95"], ["2021", "35"], ["2022", "65"]]
    head, found = rows(done, "share with a unit")
    at = [n for n, h in enumerate(head) if h.startswith("Percent")][0]
    assert sorted(round(float(r[at]) * 195) for r in found) == [5, 40, 40, 50, 60]


def test_several_numbers_by_colour_become_small_charts(done):
    head, found = rows(done, "two numbers by colour")
    assert head == ["Year", "Sales", "largest", "Item"] and ["2020", "10", "10", "a"] in found and len(found) == 14
    assert sorted(rows(done, "two numbers, colour on the rows")[1]) == found
    for file in done[0].rglob("visual.json"):
        text = file.read_text(encoding="utf-8")
        if "'two numbers" in text:
            state = json.loads(text)["visual"]["query"]["queryState"]
            assert "Rows" in state and "Series" not in state


def test_synchronized_axes_are_one_axis(done):
    assert rows(done, "same scale") == rows(done, "bar and target")
    assert done[1]["same scale"]["status"] == "converted"
    assert done[1]["bar and target"]["status"] == "check"


@pytest.mark.parametrize("name", REFUSED)
def test_wrong_charts_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
