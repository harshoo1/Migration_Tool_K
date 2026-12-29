"""Filters on table calculations. Uses the rows of test_top_moving; values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import FOUR, ITEM, SUM, TYPED, YEAR, calc, sheet

FORMULAS = {
    "in top 2": "b~RANK_DENSE(SUM([Sales])) <= 2",
    "place": "RANK(SUM([Sales]))",
    "mark": 's~IF SUM([Sales]) = WINDOW_MAX(SUM([Sales])) THEN "Max" ELSE "Other" END',
    "last": "b~LAST() = 0",
    "above": 's~IF SUM([Sales]) > WINDOW_AVG(SUM([Sales])) * [Parameters].[N] THEN "yes" ELSE "no" END',
    "through another": 's~IF [place] <= 2 THEN "Show" ELSE "Hide" END',
    "unique": "b~RANK_UNIQUE(SUM([Sales])) <= 3",
    "line": "INDEX()",
}


def hide(column, *keep, direction="Columns", without=False, low=None, high=None):
    """(the calculation, the filter on it), to be put into a sheet."""
    instance = f"<column-instance column='[{column}]' derivation='User' name='[flt]' type='nominal'>{TYPED.format(direction)}</column-instance>"
    if low is not None:
        return instance, (f"<filter class='quantitative' column='[d].[flt]' included-values='in-range'><min>{low}</min><max>{high}</max></filter>")
    kept = "".join(f"<groupfilter function='member' level='[flt]' member='{k}'/>" for k in keep)
    group = f"<groupfilter function='union'>{kept}</groupfilter>"
    if without:
        group = f"<groupfilter function='except'><groupfilter function='level-members' level='[flt]'/>{group}</groupfilter>"
    return instance, f"<filter class='categorical' column='[d].[flt]'>{group}</filter>"


def made(name, rows, cols, hidden, shown=None, filters=""):
    instance, flt = hidden
    x = sheet(name, rows, cols, shown, filters + flt)
    return x.replace("</datasource-dependencies>", instance + "</datasource-dependencies>")


TOP2 = hide("in top 2", "true")
FROM_20 = f"<filter class='quantitative' column='[d].[{SUM}]' included-values='in-range'><min>20</min></filter>"
SHARE = calc("PctTotal", "Columns")
SHEETS = {
    "top 2": made("top 2", [ITEM], [], TOP2),
    "third to fifth": made("third to fifth", [ITEM], [], hide("place", low=3, high=5)),
    "all but the largest": made("all but the largest", [ITEM], [], hide("mark", "&quot;Max&quot;", without=True)),
    "through another": made("through another", [ITEM], [], hide("through another", "&quot;Hide&quot;")),
    "above": made("above", [ITEM], [], hide("above", "&quot;yes&quot;")),
    "names only": made("names only", [ITEM], [], TOP2).replace(f"<text column='[d].[{SUM}]'/>", ""),
    "share of all": made("share of all", [ITEM], [], TOP2, SHARE),
    "last year": made("last year", [ITEM], [YEAR], hide("last", "true", direction="Rows"), filters=FOUR),
    "best of each year": made("best of each year", [ITEM], [YEAR], hide("place", low=1, high=1)),
    # A filter on a total in a matrix: cells are hidden, not whole rows.
    "from 20": sheet("from 20", [ITEM], [YEAR], filters=FROM_20),
    "lines of a list": made("lines of a list", [ITEM], [], hide("line", low=1, high=2)),
    # Refused, because the result would be a guess:
    "unique with ties": made("unique with ties", [ITEM], [], hide("unique", "true")),
    "after a total": made("after a total", [ITEM], [], TOP2, filters=FROM_20),
    "another direction": made("another direction", [ITEM], [YEAR], hide("place", low=1, high=1, direction="Pane")),
}
REFUSED = list(SHEETS)[11:]


def book(folder: Path) -> Path:
    return base.book(folder, FORMULAS, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("hidden")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name, case=""):
    """The rows left on a sheet: item, year if shown, then its numbers."""
    assert done[1][name]["status"] == "converted", done[1][name]
    file = {x["case"]: x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name}[case]
    _, *found = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    return sorted(tuple(x if x.isalpha() else round(float(x), 6) for x in r) for r in found)


def test_the_filter_keeps_what_passes(done):
    # Totals: a 60, b 50, c 40, d 40, e 5.
    assert rows(done, "top 2") == [("a", 60), ("b", 50)]
    assert rows(done, "third to fifth") == [("c", 40), ("d", 40), ("e", 5)]
    assert rows(done, "all but the largest") == [("b", 50), ("c", 40), ("d", 40), ("e", 5)]
    assert rows(done, "through another") == [("c", 40), ("d", 40), ("e", 5)]
    assert rows(done, "lines of a list") == [("a", 60), ("b", 50)]
    assert rows(done, "names only") == [("a",), ("b",)]


def test_the_filter_follows_a_parameter(done):
    assert rows(done, "above") == [("a", 60), ("b", 50), ("c", 40), ("d", 40)]  # the average is 39
    assert rows(done, "above", "How many = 2") == []


def test_other_calculations_still_see_every_row(done):
    assert rows(done, "share of all") == [("a", 60, round(60 / 195, 6)), ("b", 50, round(50 / 195, 6))]


def test_a_matrix_hides_cells(done):
    assert rows(done, "last year") == [("a", 2022, 30), ("b", 2022, 15), ("c", 2022, 20), ("d", 2022, 0)]
    assert rows(done, "best of each year") == [("a", 2021, 20), ("a", 2022, 30), ("d", 2020, 40)]
    assert rows(done, "from 20") == [("a", 2021, 20), ("a", 2022, 30), ("b", 2020, 30), ("c", 2022, 20), ("d", 2020, 40)]


def test_where_the_filter_sits(done):
    """On the visual when that is safe, otherwise inside its numbers."""
    found = {}
    for file in done[0].rglob("visual.json"):
        text = file.read_text(encoding="utf-8")
        for name in SHEETS:
            if f"'{name}'" in text:
                found[name] = "filterConfig" in text and "Filter on" in text, "(filtered)" in text
    assert found["top 2"] == found["names only"] == (True, False)
    assert found["share of all"] == found["best of each year"] == found["from 20"] == (False, True)


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_filters_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
