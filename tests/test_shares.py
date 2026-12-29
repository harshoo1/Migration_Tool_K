"""Percent of total on stacked bars. Expected values are worked out by hand.

Sales by year: 95, 35 and 65, together 195. Item a: 10, 20 and 30. Tableau counts the colour along with the axis:
seen on https://public.tableau.com/views/12-3_GameLogDashboard_17534330076730/GameDashboard
"""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, MONTH, YEAR, calc, moving, sheet

CALC = "[d].[tc]"


def bars(name, across, direction, on_side=False, mark="Bar", inside="", color=ITEM, kind="PctTotal", tag="color", filters=""):
    dims, number = [across] if across else [], ["tc"]
    x = sheet(name, dims if on_side else number, number if on_side else dims, inside or calc(kind, direction), filters)
    return x.replace("<mark class='Automatic'/>", f"<mark class='{mark}'/>").replace("<text column='[d].[sum:Sales:qk]'/><text column='[d].[tc]'/>", f"<{tag} column='[d].[{color}]'/>")


SHEETS = {
    # "Columns" goes down the sheet and "Rows" across it.
    "each bar is 100": bars("each bar is 100", YEAR, "Columns"), "all bars are 100": bars("all bars are 100", YEAR, "Rows"),
    "on its side": bars("on its side", YEAR, "Rows", on_side=True), "on its side, down": bars("on its side, down", YEAR, "Columns", on_side=True),
    "automatic": bars("automatic", YEAR, "Columns", mark="Automatic"),
    "two years": bars("two years", YEAR, "Rows", filters="<filter class='categorical' column='[d].[none:Year:ok]'><groupfilter function='union'>"
                      + "".join(f"<groupfilter function='member' level='[none:Year:ok]' member='{y}'/>" for y in (2020, 2021)) + "</groupfilter></filter>"),
    # Refused, because no published dashboard has shown yet what Tableau does:
    "coloured lines": bars("coloured lines", YEAR, "Rows", mark="Line"), "running": bars("running", YEAR, "Rows", inside=calc("CumTotal", "Rows", aggregation="Sum")),
    "moving": bars("moving", YEAR, "Rows", inside=moving(-1, 0)), "by detail": bars("by detail", YEAR, "Rows", tag="lod"),
    "over dates": bars("over dates", MONTH, "Rows", mark="Automatic"),
}
REFUSED = list(SHEETS)[6:]


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shares")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


@pytest.mark.parametrize("name, wholes", [
    ("each bar is 100", {"2020": 95, "2021": 35, "2022": 65}), ("on its side", {"2020": 95, "2021": 35, "2022": 65}),
    ("automatic", {"2020": 95, "2021": 35, "2022": 65}), ("all bars are 100", dict.fromkeys(("2020", "2021", "2022"), 195)),
    ("on its side, down", dict.fromkeys(("2020", "2021", "2022"), 195)), ("two years", {"2020": 130, "2021": 130}),
])
def test_shares(done, name, wholes):
    assert done[1][name]["status"] != "manual", done[1][name]
    r = base.numbers(done, name)
    for (item, year), sales in {("a", "2020"): 10, ("a", "2021"): 20, ("d", "2020"): 40, ("b", "2021"): 5, ("c", "2022"): 20}.items():
        if year in wholes:
            assert r[(item, year)] == round(sales / wholes[year], 6)
    assert sum(v or 0 for v in r.values()) == pytest.approx(len(set(wholes.values())), abs=1e-5)


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_sheets_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
