"""Bars and a line on one chart. Sales by item: a 60, b 50, c 40, d 40, e 5. The number of rows with sales: 3, 3, 3, 3, 1."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, MONTH, SUM, YEAR

COUNT = "cnt:Sales:qk"


def chart(name, bars="Bar", line="Line", across=(ITEM,), sync=False, color="", on_side=False, line_color=""):
    dims = " * ".join(f"[d].[{x}]" for x in across)
    numbers = f"([d].[{SUM}] + [d].[{COUNT}])"
    axis = "x" if on_side else "y"

    def pane(field, mark, color):
        shown = f"<color column='[d].[{color}]'/>" if color else ""
        return f"<pane {axis}-axis-name='[d].[{field}]'><mark class='{mark}'/><encodings>{shown}</encodings></pane>"
    x = base.sheet(name, [], []).replace("</datasource-dependencies>", f"<column-instance column='[Sales]' derivation='Count' name='[{COUNT}]' type='quantitative'/></datasource-dependencies>")
    start, end = x.index("<panes>"), x.index("</panes>")
    x = x[:start] + f"<panes><pane><mark class='{bars}'/></pane>" + pane(SUM, bars, color) + pane(COUNT, line, line_color) + x[end:]
    scale = "<style><style-rule element='axis'><encoding attr='space' synchronized='true'/></style-rule></style>" if sync else ""
    x = x.replace("<rows></rows>", f"<rows>{dims if on_side else numbers}</rows>").replace("<cols></cols>", f"<cols>{numbers if on_side else dims}</cols>")
    return x.replace("<panes>", scale + "<panes>")


SHEETS = {
    "bars and line": chart("bars and line"), "one scale": chart("one scale", sync=True), "line first": chart("line first", "Line", "Bar"),
    "automatic bars": chart("automatic bars", "Automatic"), "automatic line": chart("automatic line", "Bar", "Automatic", across=(MONTH,)),
    # One small chart for each colour:
    "coloured": chart("coloured", across=(YEAR,), color=ITEM, line_color=ITEM),
    # One kind of chart is used, and the report says so:
    "on its side": chart("on its side", on_side=True), "two areas": chart("two areas", "Area", "Line"),
}
COMBINED = list(SHEETS)[:5]


def with_lines(name, **options):
    """Two reference lines at a fixed number: 20 for the bars, 2 for the line."""
    lines = "".join(f"<reference-line axis-column='[d].[{f}]' formula='constant' id='r{n}' label-type='none' scope='per-table' value='{v}' value-column='[d].[{f}]'/>"
                    for n, (f, v) in enumerate(((SUM, 20), (COUNT, 2))))
    return chart(name, **options).replace("<encodings></encodings></pane>", f"<encodings></encodings>{lines}</pane>", 1)


SHEETS |= {"lines, two scales": with_lines("lines, two scales"), "lines, one scale": with_lines("lines, one scale", sync=True)}


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("combo")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    visuals = {}
    for p in out.rglob("visual.json"):
        v = json.loads(p.read_text())["visual"]
        title = v.get("visualContainerObjects", {}).get("title", [{}])[0].get("properties", {}).get("text")
        if title:
            visuals[title["expr"]["Literal"]["Value"].strip("'")] = v
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}, visuals


def names(v, role):
    return [p["nativeQueryRef"] for p in v["query"]["queryState"][role]["projections"]]


@pytest.mark.parametrize("name", COMBINED)
def test_combined_charts(done, name):
    v = done[2][name]
    assert v["visualType"] == "lineClusteredColumnComboChart" and done[1][name]["status"] == "converted"
    bar, line = names(v, "Y"), names(v, "Y2")
    assert (bar, line) == ((["Count of Sales"], ["Sum of Sales"]) if name == "line first" else (["Sum of Sales"], ["Count of Sales"]))
    assert v["objects"]["valueAxis"][0]["properties"]["secShow"]["expr"]["Literal"]["Value"] == ("false" if name == "one scale" else "true")


def test_numbers(done):
    _, *rows = csv.reader(open(done[0] / "checks" / "bars and line.expected.csv", encoding="utf-8"))
    assert {r[0]: (float(r[1]), float(r[2])) for r in rows} == {"a": (60, 3), "b": (50, 3), "c": (40, 3), "d": (40, 3), "e": (5, 1)}


@pytest.mark.parametrize("name", list(SHEETS)[6:8])
def test_others_say_that_one_kind_is_used(done, name):
    assert "Combo" not in done[1][name]["type"] and done[1][name]["status"] in ("check", "manual") and done[1][name]["notes"]


def test_colours_become_small_charts(done):
    v = done[2]["coloured"]
    assert v["visualType"] == "lineClusteredColumnComboChart" and names(v, "Rows") == ["Item"] and "Series" not in v["query"]["queryState"]
    assert any("one small chart for each" in x for x in done[1]["coloured"]["looks"])


def test_reference_lines(done):
    def places(name):
        return [x["properties"]["value"]["expr"]["Literal"]["Value"] for x in done[2][name]["objects"]["y1AxisReferenceLine"]]
    assert places("lines, one scale") == ["20.0D", "2.0D"] and done[1]["lines, one scale"]["status"] == "converted"
    assert places("lines, two scales") == ["20.0D"]
    assert any("second scale" in n for n in done[1]["lines, two scales"]["notes"])
