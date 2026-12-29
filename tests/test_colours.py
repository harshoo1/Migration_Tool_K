"""Colours that follow a number, on tables and bars. Expected colours are worked out by hand.

Sales by item: a 60, b 50, c 40, d 40, e 5. By item and year there are 14 cells; item e has an empty one in 2022.
"""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_lines import chart
from test_top_moving import ITEM, SUM, YEAR, sheet

FORMULAS = {"past 40": "SUM([Sales]) - 40", "word": "IF SUM([Sales]) > 45 THEN 'High' ELSE 'low' END", "is high": "SUM([Sales]) > 45",
            "best": "IF SUM([Sales]) = WINDOW_MAX(SUM([Sales])) THEN 'High' ELSE 'low' END"}
KINDS = {"past 40": ("qk", "integer"), "word": ("nk", "string"), "is high": ("nk", "boolean"), "best": ("nk", "string")}
WORDS = {"&quot;High&quot;": "#112233", "&quot;low&quot;": "#AABBCC"}


def coloured(xml, by, palette, marks="Automatic", text=True):
    """The sheet with a field on Colour. palette: settings and colours of a scale, or a colour for each value."""
    name = f"[d].[usr:{by}:{KINDS[by][0]}]"
    if isinstance(palette, dict):
        inside, settings = "".join(f"<map to='{c}'><bucket>{k}</bucket></map>" for k, c in palette.items()), "type='palette'"
    else:
        settings, kind, colours = palette
        inside = f"<color-palette custom='true' type='{kind}'>" + "".join(f"<color>{c}</color>" for c in colours) + "</color-palette>"
    calc = "<table-calc ordering-type='Columns'/>" if "WINDOW" in FORMULAS[by] else ""
    xml = xml.replace("</datasource-dependencies>", f"<column-instance column='[{by}]' derivation='User' name='[usr:{by}:{KINDS[by][0]}]' type='x'>{calc}</column-instance></datasource-dependencies>")
    xml = xml.replace("</view>", f"</view><style><style-rule element='mark'><encoding attr='color' field='{name}' {settings}>{inside}</encoding></style-rule></style>")
    if not text:
        xml = xml.replace(f"<text column='[d].[{SUM}]'/>", "")
    return xml.replace("<encodings>", f"<encodings><color column='{name}'/>").replace("class='Automatic'", f"class='{marks}'")


TWO = "type='custom-interpolated' center='0.0' num-steps='2'", "ordered-diverging", ["#AA0000", "#777777", "#00AA00"]
SLIDING = "type='custom-interpolated'", "ordered-sequential", ["#EEEEEE", "#999999", "#000000"]
SHEETS = {
    "two steps": coloured(sheet("two steps", [ITEM]), "past 40", TWO),
    "turned round": coloured(sheet("turned round", [ITEM]), "past 40", (TWO[0] + " reverse='true'", *TWO[1:])),
    "words": coloured(sheet("words", [ITEM]), "word", WORDS), "yes or no": coloured(sheet("yes or no", [ITEM]), "is high", {"true": "#112233", "false": "#AABBCC"}),
    "matrix": coloured(sheet("matrix", [ITEM], [YEAR]), "past 40", TWO), "best one": coloured(sheet("best one", [ITEM]), "best", WORDS),
    "squares": coloured(sheet("squares", [ITEM], [YEAR]), "past 40", SLIDING, "Square"), "bars": coloured(chart("bars"), "word", WORDS),
    "sliding bars": coloured(chart("sliding bars"), "past 40", SLIDING),
    # The numbers convert, and the report says that the colours are missing:
    "five steps": coloured(sheet("five steps", [ITEM]), "past 40", (TWO[0].replace("'2'", "'5'"), *TWO[1:])),
    "shapes": coloured(sheet("shapes", [ITEM]), "past 40", TWO, "Shape"),
}
MISSING = ["five steps", "shapes"]


def book(folder: Path) -> Path:
    return base.book(folder, {n: {'string': 's~', 'boolean': 'b~'}.get(KINDS[n][1], '') + f for n, f in FORMULAS.items()}, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("colours")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    visuals = {}
    for p in out.rglob("visual.json"):
        v = json.loads(p.read_text())["visual"]
        if "title" in v.get("visualContainerObjects", {}) and "text" in v["visualContainerObjects"]["title"][0]["properties"]:
            visuals[v["visualContainerObjects"]["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"].strip("'")] = v
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}, visuals


def colours(done, name):
    file = {x["sheet"]: x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["case"] == "colours"}[name]
    _, *rows = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    return {tuple(r[:-2]): r[-1] for r in rows}


@pytest.mark.parametrize("name, expected", [
    ("two steps", ["#00AA00", "#00AA00", "\\N", "\\N", "#AA0000"]),  # c and d are exactly in the middle
    ("turned round", ["#AA0000", "#AA0000", "\\N", "\\N", "#00AA00"]),
    ("words", ["#112233", "#112233", "#AABBCC", "#AABBCC", "#AABBCC"]), ("yes or no", ["#112233", "#112233", "#AABBCC", "#AABBCC", "#AABBCC"]),
    ("bars", ["#112233", "#112233", "#AABBCC", "#AABBCC", "#AABBCC"]),
])
def test_each_value_has_its_colour(done, name, expected):
    assert colours(done, name) == dict(zip([("a",), ("b",), ("c",), ("d",), ("e",)], expected))


def test_an_empty_cell_has_no_colour(done):
    found = colours(done, "matrix")
    assert len(found) == 14 and found[("e", "2022")] == "\\N" and found[("e", "2020")] == "#AA0000"


@pytest.mark.parametrize("name, where, what", [
    ("two steps", "values", "fontColor"), ("matrix", "values", "fontColor"), ("best one", "values", "fontColor"), ("squares", "values", "backColor"),
    ("bars", "dataPoint", "fill"), ("sliding bars", "dataPoint", "fill"),
])
def test_the_visual_uses_the_colour(done, name, where, what):
    (look,) = done[2][name]["objects"][where]
    source = look["properties"][what]["solid"]["color"]["expr"]
    assert ("FillRule" in source) == (name in ("squares", "sliding bars")) and ("metadata" in look["selector"]) == (where == "values")
    assert not any("olour" in x for x in done[1][name]["looks"])


def test_colours_that_are_not_carried_over_are_named(done):
    for name in MISSING:
        assert "values" not in done[2][name].get("objects", {}) and any("Cell colours" in x for x in done[1][name]["looks"])
        assert done[1][name]["status"] != "manual"
