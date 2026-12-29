"""Reference lines across a chart. Expected values are worked out by hand.

Sales by item: a 60, b 50, c 40, d 40, e 5. By item and year there are 14 marks, one of them empty, with a total of 195.
"""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import FOUR, ITEM, SUM, YEAR, calc, sheet, top

AXIS = f"[d].[{SUM}]"


def chart(name, *lines, across=(ITEM,), on_side=False, filters="", mark="Bar", color="", inside=""):
    """lines: attributes of each reference line."""
    dims, number = list(across), [SUM]
    x = sheet(name, dims if on_side else number, number if on_side else dims, None, filters)
    drawn = "".join("<reference-line " + " ".join(f"{k.replace('_', '-')}='{v}'" for k, v in {
        "axis_column": AXIS, "value_column": AXIS, "scope": "per-table", "id": f"r{n}", "label_type": "none", **line}.items())
        + f">{inside}</reference-line>" for n, line in enumerate(lines))
    split = f"<color column='[d].[{color}]'/>" if color else ""
    return x.replace("<mark class='Automatic'/>", f"<mark class='{mark}'/>").replace(f"<text column='{AXIS}'/>", split).replace("</pane>", drawn + "</pane>")


def one(how, **more):
    return {"formula": how, **more}


SHEETS = {
    "average": chart("average", one("average", label_type="custom", label="Avg. &lt;Value&gt;", probability="95")),
    "on its side": chart("on its side", one("average"), on_side=True),
    "others": chart("others", one("min"), one("max"), one("sum"), one("median")),
    "fixed": chart("fixed", one("constant", value="45.5", label_type="custom", label="Target")),
    "of four": chart("of four", one("average"), filters=FOUR), "one pane": chart("one pane", one("average", scope="per-pane")),
    "every mark": chart("every mark", one("average"), across=(YEAR, ITEM)), "coloured": chart("coloured", one("average"), across=(YEAR,), color=ITEM),
    "by parameter": chart("by parameter", one("average"), filters=top("[Parameters].[N]")),
    # The chart converts, and the report names the missing line:
    "each pane": chart("each pane", one("average", scope="per-pane"), across=(YEAR, ITEM)), "each cell": chart("each cell", one("average", scope="per-cell")),
    "a total": chart("a total", one("total")), "a band": chart("a band", one("max", fill_above="true")),
    "a distribution": chart("a distribution", one("average"), inside="<reference-line-value percentage='60'/>"),
    "another number": chart("another number", one("average", value_column="[d].[other]")), "a table": sheet("a table", [ITEM]).replace(
        "</pane>", f"<reference-line axis-column='{AXIS}' value-column='{AXIS}' formula='average' scope='per-table'/></pane>"),
}
MISSING = list(SHEETS)[9:]


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lines")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    visuals = [json.loads(p.read_text()) for p in out.rglob("visual.json")]
    return (out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]},
            {v["visual"]["visualContainerObjects"]["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"].strip("'"): v["visual"]
             for v in visuals if "title" in v["visual"].get("visualContainerObjects", {}) and "text" in v["visual"]["visualContainerObjects"]["title"][0]["properties"]})


def lines(done, name):
    """{(case): number} of every line of a sheet that is worked out from data."""
    index = json.loads((done[0] / "checks" / "_index.json").read_text())
    return {x["case"]: float(list(csv.reader(open(done[0] / "checks" / f"{x['file']}.expected.csv", encoding="utf-8")))[1][0])
            for x in index if x["sheet"] == name and x["case"].endswith(" line")}


@pytest.mark.parametrize("name, expected", [
    ("average", {"average line": 39}), ("on its side", {"average line": 39}), ("one pane", {"average line": 39}),
    ("others", {"min line": 5, "max line": 60, "sum line": 195, "median line": 40}), ("of four", {"average line": 47.5}),
    ("every mark", {"average line": 15}), ("coloured", {"average line": 15}), ("fixed", {}),
    ("by parameter", {"average line": 60, "How many = 2, average line": 55, "How many = 4, average line": 47.5}),
])
def test_numbers(done, name, expected):
    assert lines(done, name) == expected and not any("reference line" in n for n in done[1][name]["notes"])


def test_where_lines_are_drawn(done):
    look = done[2]["average"]["objects"]
    (line,) = look["y1AxisReferenceLine"]
    assert "xAxisReferenceLine" not in look and line["properties"]["dataLabelText"]["expr"]["Literal"]["Value"] == "'ValueAndName'"
    assert line["properties"]["displayName"]["expr"]["Literal"]["Value"] == "'Avg.'" and "Measure" in line["properties"]["value"]["expr"]
    assert list(k for k in done[2]["on its side"]["objects"] if "Reference" in k) == ["xAxisReferenceLine"]
    (line,) = done[2]["fixed"]["objects"]["y1AxisReferenceLine"]
    assert line["properties"]["value"]["expr"]["Literal"]["Value"] == "45.5D" and len(done[2]["others"]["objects"]["y1AxisReferenceLine"]) == 4


@pytest.mark.parametrize("name", MISSING)
def test_a_missing_line_is_named(done, name):
    assert lines(done, name) == {} and done[1][name]["status"] == "check"
    assert any(n.startswith("A reference line is missing") for n in done[1][name]["notes"])
