"""Numbers in a table that are split by a field on Detail or Colour. Expected values are worked out by hand.

Sales by item: a 60, b 50, c 40, d 40, e 5, together 195. By item and year there are 14 numbers, one of them empty.
"""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, SUM, YEAR, calc, sheet


def beside(xml, field, tag="lod"):
    return xml.replace("<encodings>", f"<encodings><{tag} column='[d].[{field}]'/>")


HIDE = (f"<filter class='categorical' column='[d].[{ITEM}]' kind='hide'><groupfilter function='except'><groupfilter function='level-members' level='[{ITEM}]'/>"
        f"<groupfilter function='union'>" + "".join(f"<groupfilter function='member' level='[{ITEM}]' member='&quot;{i}&quot;'/>" for i in "bcde") + "</groupfilter></groupfilter></filter>")
SHARE = calc("PctTotal", "Field", f"<order field='[d].[{ITEM}]'/>")
RING = sheet("ring", []).replace("<panes>", f"<panes><pane><mark class='Pie'/><encodings><color column='[d].[{ITEM}]'/></encodings></pane>")
SHEETS = {
    "on detail": beside(sheet("on detail", [ITEM]), YEAR), "on colour": beside(sheet("on colour", [ITEM]), YEAR, "color"),
    "already there": beside(sheet("already there", [ITEM]), ITEM, "color"), "alone": beside(sheet("alone", []), ITEM),
    "one share": beside(sheet("one share", [], (), SHARE, HIDE), ITEM), "ring": RING,
}


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("split")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name):
    assert done[1][name]["status"] != "manual", done[1][name]["notes"]
    return list(csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8")))


@pytest.mark.parametrize("name", ["on detail", "on colour"])
def test_each_number_keeps_its_own_row(done, name):
    head, *found = rows(done, name)
    assert set(head[:2]) == {"Item", "Year"} and len(found) == 14
    at = head.index("Item"), head.index("Year")
    assert {(r[at[0]], r[at[1]]): r[2] for r in found}[("b", "2020")] == "30"
    assert any("column of its own" in x for x in done[1][name]["looks"])


def test_a_field_that_is_written_is_not_repeated(done):
    assert rows(done, "already there")[0] == ["Item", "Sales"] and not any("column of its own" in x for x in done[1]["already there"]["looks"])


def test_a_sheet_with_nothing_on_its_axes(done):
    assert {r[0]: float(r[1]) for r in rows(done, "alone")[1:]} == {"a": 60, "b": 50, "c": 40, "d": 40, "e": 5}


def test_one_share_with_the_others_hidden(done):
    ((item, total, share),) = rows(done, "one share")[1:]
    assert item == "a" and float(total) == 60 and float(share) == pytest.approx(60 / 195)


def test_the_total_inside_a_ring_stays_whole(done):
    assert [float(x) for x in rows(done, "ring")[1]] == [195] and any("other marks" in x for x in done[1]["ring"]["looks"])
