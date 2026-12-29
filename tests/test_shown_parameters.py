"""Parameters written on a sheet, tooltip filters, range filters without limits and empty sheets. Uses the rows of test_top_moving."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, SUM, YEAR, sheet

NAMES = {"1": "One", "2": "Two"}  # 4 has no display name
SHOWN = "<text column='[Parameters].[N]'/>"
TOOLTIP = ("<filter class='categorical' column='[d].[Tooltip (Item,Year)]'><groupfilter function='crossjoin'>"
           "<groupfilter function='level-members' level='[Item]'/><groupfilter function='level-members' level='[Year]'/></groupfilter></filter>")
RANGE = "<filter class='quantitative' column='[d].[sum:Sales:qk]' included-values='{}'/>"
EMPTY = "<worksheet name='nothing'><table><view/><panes><pane><mark class='Automatic'/></pane></panes><rows/><cols/></table></worksheet>"


def titled(name):
    x = sheet(name, [ITEM])
    return x.replace("<table>", "<layout-options><title><formatted-text><run>Shown: </run><run>&lt;[Parameters].[N]&gt;</run></formatted-text></title></layout-options><table>", 1)


SHEETS = {
    "parameter": sheet("parameter", [ITEM]).replace("<encodings>", "<encodings>" + SHOWN),
    "in the title": titled("in the title"),
    "tooltip": sheet("tooltip", [ITEM], filters=TOOLTIP),
    "no limits": sheet("no limits", [ITEM, YEAR], filters=RANGE.format("in-range")),
    "no limits, empty kept": sheet("no limits, empty kept", [ITEM, YEAR], filters=RANGE.format("in-range-or-null")),
    "nothing": EMPTY,
}


def book(folder: Path) -> Path:
    path = base.book(folder, {}, SHEETS)
    text = path.read_text()
    for v, name in NAMES.items():
        text = text.replace(f"<member value='{v}'/>", f"<member value='{v}' alias='{name}'/>")
    path.write_text(text)
    return path


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shown")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name, case=""):
    file = {x["case"]: x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name}[case]
    head, *found = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    return head, found


def test_a_parameter_is_shown_by_its_name(done):
    for case, text in (("", "One"), ("How many = 2", "Two"), ("How many = 4", "4")):
        head, found = rows(done, "parameter", case)
        assert {r[head.index("How many")] for r in found} == {text} and len(found) == 5


def test_a_parameter_in_the_title(done):
    assert not any("title" in n.lower() for n in done[1]["in the title"]["notes"])
    model = next(done[0].rglob("model.bim")).read_text(encoding="utf-8")
    assert "Title of in the title" in model and "Shown: " in model


def test_a_tooltip_sheet_becomes_a_page(done):
    assert done[1]["tooltip"]["status"] == "check" and len(rows(done, "tooltip")[1]) == 5


def test_a_range_without_limits_removes_only_empty_totals(done):
    # Item e has a row without sales in 2022.
    assert len(rows(done, "no limits")[1]) == 13
    assert done[1]["no limits, empty kept"]["status"] == "manual"


def test_an_empty_sheet_is_left_out(done):
    assert "nothing" not in done[1]


def parameter_table(done):
    model = json.loads(next(done[0].rglob("model.bim")).read_text(encoding="utf-8"))["model"]
    return next(t for t in model["tables"] if any(c["name"] == "How many" for c in t["columns"]))


def test_the_list_shows_the_names(done):
    value, name, order = parameter_table(done)["columns"]
    assert [value["name"], name["name"], order["name"]] == ["How many", "How many name", "How many order"]
    assert name["sortByColumn"] == order["name"] and value["isHidden"] and order["isHidden"] and "isHidden" not in name
    slicers = [p.read_text(encoding="utf-8") for p in done[0].rglob("visual.json") if '"slicer"' in p.read_text(encoding="utf-8")]
    assert any("How many name" in s and "'One'" in s for s in slicers)
    queries = "".join(p.read_text(encoding="utf-8") for p in (done[0] / "checks").rglob("*.dax"))
    assert 'TREATAS({"Two"}' in queries and 'TREATAS({"4"}' in queries  # the check on the engine picks by name too


def test_names_must_differ():
    from migrator.model import Parameter
    p = Parameter("N", "N", "integer", "1", "list", ["1", "2"], {"1": "Same", "2": "same"})
    assert not p.by_name
    p.labels["2"] = "Other"
    assert p.by_name and p.shown("3") == "3"
