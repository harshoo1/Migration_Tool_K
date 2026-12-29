"""Totals of formulas that hold FIXED results. Uses the rows of test_top_moving.

How often Tableau counts them was read off published dashboards (docs/DECISIONS.md). By item, the sums are
a 60, b 50, c 40, d 40, e 5, the largest values 30, 30, 20, 40, 5 and the rows 3, 3, 3, 3, 2. Item e has no 2021.
"""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, YEAR, YEAR_2020, only, sheet

TOTAL, LARGEST = "{FIXED [Item] : SUM([Sales])}", "{FIXED [Item] : MAX([Sales])}"
FORMULAS = {
    "total": TOTAL,
    "each": "[total] / {FIXED [Item] : COUNT([Year])}",
    "pure": "AVG([each])",
    "with row": "AVG(IF [Year] >= 2021 THEN [total] END)",
    "no keys": "SUM({MAX([Year])} - {MIN([Year])})",
    "longer": f"SUM([total] - {LARGEST}) / COUNTD([Item])",
    "share": "SUM([total]) / SUM([Sales])",
    "middle": f"INT(MEDIAN([total] - {LARGEST})) + 1",
    "own key": "AVG(IF [Item] = 'a' THEN [total] END)",
    "other keys": "AVG([total] / {FIXED [Year] : SUM([Sales])})",
}
NAMES = ["pure", "with row", "no keys", "longer", "share", "middle"]


def show(name, column, rows=(), cols=(), filters=""):
    return sheet(name, rows, cols, "", filters, column)


SHEETS = {
    **{n: show(n, n) for n in NAMES},
    **{f"{n} by year": show(f"{n} by year", n, cols=[YEAR]) for n in NAMES},
    "longer by item": show("longer by item", "longer", [ITEM]),
    "pure of three": show("pure of three", "pure", filters=only("a", "b", "e")),
    "longer of three": show("longer of three", "longer", filters=only("a", "b", "e")),
    "pure in 2020": show("pure in 2020", "pure", filters=YEAR_2020.format("context='true'")),
    "share in 2020": show("share in 2020", "share", filters=YEAR_2020.format("context='true'")),
    # Refused: no Tableau example shows how often these count.
    "own key": show("own key", "own key"),
    "other keys": show("other keys", "other keys"),
}
REFUSED = ["own key", "other keys"]


def book(folder: Path) -> Path:
    return base.book(folder, FORMULAS, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("mixed")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


@pytest.mark.parametrize("name", SHEETS)
def test_status(done, name):
    assert (done[1][name]["status"] == "manual") == (name in REFUSED), done[1][name]


@pytest.mark.parametrize("name, expected", [
    ("pure", 13.166667),  # (20 + 16.67 + 13.33 + 13.33 + 2.5) / 5, and 13.93 if each row counted
    ("with row", 42.777778),  # 190 of four rows in 2021 and 195 of five in 2022, over nine rows
    ("no keys", 2), ("longer", 14), ("share", 1), ("middle", 21),
    ("pure of three", 13.055556), ("longer of three", 16.666667),
    ("pure in 2020", 19), ("share in 2020", 1),  # Tableau filters first, so the sums are 10, 30, 10, 40 and 5
])
def test_total(done, name, expected):
    assert base.numbers(done, name) == {(): expected}


@pytest.mark.parametrize("name, expected", [
    ("pure", (13.166667, 15.833333, 13.166667)), ("with row", (None, 47.5, 39)), ("no keys", (2, 2, 2)),
    ("longer", (14, 17.5, 14)), ("share", (2.052632, 5.428571, 3)), ("middle", (21, 21, 21)),
])
def test_by_year(done, name, expected):
    assert base.numbers(done, f"{name} by year") == dict(zip([("2020",), ("2021",), ("2022",)], expected))


def test_by_item(done):
    assert base.numbers(done, "longer by item") == {("a",): 30, ("b",): 20, ("c",): 20, ("d",): 0, ("e",): 0}
