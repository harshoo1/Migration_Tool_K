"""Filters by a condition or without a range, and calculations along a field named without its sheet name. Worked out by hand.

Sales by item: a 60, b 50, c 40, d 40, e 5. By item in 2020: 10, 30, 10, 40, 5. By year: 95, 35, 65.
"""

import json
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, YEAR, YEAR_2020, calc, sheet


def by(formula, name=ITEM, extra="", inner="level-members"):
    return (f"<filter class='categorical' column='[d].[{name}]' {extra}><groupfilter expression={quoteattr(formula)} function='filter'>"
            f"<groupfilter function='{inner}' level='[{name}]'/></groupfilter></filter>")


def without(low, high, name=YEAR):
    return (f"<filter class='categorical' column='[d].[{name}]'><groupfilter function='except'><groupfilter function='level-members' level='[{name}]'/>"
            f"<groupfilter from='{low}' function='range' level='[{name}]' to='{high}'/></groupfilter></filter>")


def share(*fields):
    return calc("PctTotal", "Field", inside="".join(f"<order field='[d].[{f}]'/>" for f in fields))


SHEETS = {
    "total over 40": sheet("total over 40", [ITEM], filters=by("SUM([Sales]) > 40")),
    "before other filters": sheet("before other filters", [ITEM], filters=by("SUM([Sales]) > 40") + YEAR_2020.format("")),
    "by text": sheet("by text", [ITEM], filters=by("CONTAINS([Item], 'a') OR [Item] = 'c'")),
    "by parameter": sheet("by parameter", [YEAR], filters=by("[Year] > 2018 + [Parameters].[N]", YEAR)),
    "total by parameter": sheet("total by parameter", [ITEM], filters=by("SUM([Sales]) > 30 * [Parameters].[N]")),
    "not shown": sheet("not shown", [YEAR], filters=by("SUM([Sales]) > 40")),
    "without a range": sheet("without a range", [YEAR], filters=without(2020, 2021)),
    "plain name": sheet("plain name", [ITEM], [YEAR], share("Item")), "sheet name": sheet("sheet name", [ITEM], [YEAR], share(ITEM)),
    "both names": sheet("both names", [ITEM], [YEAR], share("Item", YEAR)),
    # Refused:
    "another field": sheet("another field", [ITEM], filters=by("[Sales] > 10")), "text range": sheet("text range", [YEAR], filters=without("&quot;a&quot;", "&quot;b&quot;", ITEM)),
    "with context": sheet("with context", [ITEM], filters=by("SUM([Sales]) > 40") + YEAR_2020.format("context='true'")),
    "inside a choice": sheet("inside a choice", [ITEM], filters=by("SUM([Sales]) > 40", inner="member")),
    "not there": sheet("not there", [ITEM], [YEAR], share("Date")), "twice": sheet("twice", [ITEM], [YEAR], share("Item", ITEM)),
}
REFUSED = list(SHEETS)[10:]


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("conditions")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


@pytest.mark.parametrize("name, expected", [
    ("total over 40", {("a",): 60, ("b",): 50}), ("before other filters", {("a",): 10, ("b",): 30}),  # d has 40 in 2020, and 40 in all
    ("by text", {("a",): 60, ("c",): 40}), ("by parameter", {("2020",): 95, ("2021",): 35, ("2022",): 65}),
    ("total by parameter", {("a",): 60, ("b",): 50, ("c",): 40, ("d",): 40}),
    ("not shown", {("2020",): 40, ("2021",): 25, ("2022",): 45}), ("without a range", {("2022",): 65}),
])
def test_filters(done, name, expected):
    assert done[1][name]["status"] != "manual", done[1][name]
    assert base.numbers(done, name, "") == expected


def test_a_field_named_without_its_sheet_name(done):
    r = base.numbers(done, "plain name")
    assert r == base.numbers(done, "sheet name") and r[("a", "2020")] == round(10 / 95, 6) and r[("c", "2021")] == round(10 / 35, 6)
    assert base.numbers(done, "both names")[("a", "2020")] == round(10 / 195, 6)


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_sheets_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
