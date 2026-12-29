"""Formulas with table calculations inside them. Uses the rows of test_top_moving; values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import FOUR, ITEM, TYPED, YEAR, sheet

FORMULAS = {
    "mark": 's~IF SUM([Sales]) = WINDOW_MAX(SUM([Sales])) THEN "Max" ELSEIF SUM([Sales]) = WINDOW_MIN(SUM([Sales])) THEN "Min" ELSE "Other" END',
    "from average": "SUM([Sales]) - WINDOW_AVG(SUM([Sales]), FIRST(), LAST())",
    "share": "SUM([Sales]) / TOTAL(SUM([Sales]))",
    "size": "SIZE()",
    "best": "IF SUM([Sales]) = WINDOW_MAX(SUM([Sales])) THEN SUM([Sales]) END",
    "latest": "IF LAST() = 0 THEN SUM([Sales]) END",
    "place": "INDEX() * 10 + LAST() - FIRST() * 100",
    "growth": "(ZN(SUM([Sales])) - LOOKUP(ZN(SUM([Sales])), -1)) / ABS(LOOKUP(ZN(SUM([Sales])), -1))",
    "next": "LOOKUP(SUM([Sales]), 1)",
    "in top 2": "b~RANK_DENSE(SUM([Sales])) <= 2",
    "above": 's~IF SUM([Sales]) > WINDOW_AVG(SUM([Sales])) * [Parameters].[N] THEN "yes" ELSE "no" END',
    "through another": 'IF [mark] = "Max" THEN 1 ELSE 0 END',
    "count": "WINDOW_COUNT(SUM([Sales])) + WINDOW_SUM(SUM([Sales]))",
    "five unique": "b~RANK_UNIQUE(SUM([Sales])) <= 5",
    "nested": "WINDOW_SUM(RANK(SUM([Sales])))",
    "filled": "WINDOW_AVG(ZN(SUM([Sales])))",
    "median": "SUM([Sales]) - WINDOW_MEDIAN(SUM([Sales]))",
    "row field": "INDEX() + [Sales]",
    "enough": "b~[Sales] >= [Parameters].[N] * 15",
    "in unique 2": "b~RANK_UNIQUE(ZN(SUM([Sales]))) <= 2",
}
# Keeps the rows of 15 and more, or of 30 and more if the parameter is 2.
ENOUGH = ("<filter class='categorical' column='[d].[none:enough:nk]'><groupfilter function='member' level='[none:enough:nk]' member='true'/></filter>")


def behind(name, title, cols=()):
    """A sheet whose rows are filtered by a parameter."""
    return sheet(title, [ITEM], cols, TYPED.format("Rows" if cols else "Columns"), ENOUGH, name).replace(
        "</datasource-dependencies>", "<column-instance column='[enough]' derivation='None' name='[none:enough:nk]' type='nominal'/></datasource-dependencies>")


def items(name):
    return sheet(name, [ITEM], calc=TYPED.format("Columns"), column=name)


def grid(name, title=None, direction="Rows", filters=FOUR):
    return sheet(title or name, [ITEM], [YEAR], TYPED.format(direction), filters, name)


SHEETS = {
    **{n: items(n) for n in ("mark", "from average", "share", "size", "in top 2", "above", "through another", "count")},
    **{n: grid(n) for n in ("best", "latest", "place", "growth", "next")},
    "mark in year": grid("mark", "mark in year", "Columns"),
    # An empty cell does not change a maximum, so it is allowed here.
    "best with a gap": grid("best", "best with a gap", filters=""),
    "size behind": behind("size", "size behind"),
    "filled behind": behind("filled", "filled behind"),
    "unique behind": behind("in unique 2", "unique behind"),
    # Refused, because the result would be a guess:
    **{n: items(n) for n in ("five unique", "nested", "median", "row field")},
    "place along text": sheet("place along text", [ITEM], calc=TYPED.format("Columns"), column="place"),
    "size with a gap": grid("size", "size with a gap", filters=""),
    "filled with a gap": grid("filled", "filled with a gap", filters=""),
    "size behind, by year": behind("size", "size behind, by year", [YEAR]),
    "place with a gap": grid("place", "place with a gap", filters=""),
}
REFUSED = list(SHEETS)[18:]


def book(folder: Path) -> Path:
    return base.book(folder, FORMULAS, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("typed")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def values(done, name, case=""):
    """{item: value} or {(item, year): value}, without the plain total shown beside it."""
    assert done[1][name]["status"] == "converted", done[1][name]
    file = {x["case"]: x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name}[case]
    head, *rows = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    dims = [head.index(h) for h in ("Item", "Year") if h in head]
    value = next(i for i, h in enumerate(head) if i not in dims and h != "Sales")

    def read(v):
        try:
            return None if v == "\\N" else round(float(v), 6)
        except ValueError:
            return v
    return {r[dims[0]] if len(dims) == 1 else tuple(r[i] for i in dims): read(r[value]) for r in rows}


def test_against_the_whole_list(done):
    # Totals: a 60, b 50, c 40, d 40, e 5. Together 195, on average 39.
    assert values(done, "mark") == {"a": "Max", "b": "Other", "c": "Other", "d": "Other", "e": "Min"}
    assert values(done, "from average") == {"a": 21, "b": 11, "c": 1, "d": 1, "e": -34}
    assert values(done, "share") == {k: round(v / 195, 6) for k, v in {"a": 60, "b": 50, "c": 40, "d": 40, "e": 5}.items()}
    assert values(done, "size") == dict.fromkeys("abcde", 5)
    assert values(done, "count") == dict.fromkeys("abcde", 200)
    assert values(done, "through another") == {"a": 1, "b": 0, "c": 0, "d": 0, "e": 0}
    assert {k: str(v).lower() for k, v in values(done, "in top 2").items()} == {"a": "true", "b": "true", "c": "false", "d": "false", "e": "false"}


def test_parameter_in_the_formula(done):
    assert values(done, "above") == {"a": "yes", "b": "yes", "c": "yes", "d": "yes", "e": "no"}
    assert set(values(done, "above", "How many = 2").values()) == {"no"}


def test_rows_behind_a_parameter_are_not_counted(done):
    # Rows of 15 and more: a 50, b 45, c 20, d 40, on average 38.75. Of 30 and more: a 30, b 30, d 40, on average 33.33.
    assert values(done, "size behind") == dict.fromkeys("abcd", 4)
    assert values(done, "size behind", "How many = 2") == dict.fromkeys("abd", 3)
    assert values(done, "filled behind") == dict.fromkeys("abcd", 38.75)
    assert values(done, "filled behind", "How many = 2") == dict.fromkeys("abd", 33.333333)
    assert {k: str(v).lower() for k, v in values(done, "unique behind").items()} == {"a": "true", "b": "true", "c": "false", "d": "false"}


def table(**rows):
    return {(i, str(2020 + n)): v for i, vs in rows.items() for n, v in enumerate(vs)}


def test_from_row_to_row(done):
    assert values(done, "best") == table(a=[None, None, 30], b=[30, None, None], c=[None, None, 20], d=[40, None, None])
    assert values(done, "latest") == table(a=[None, None, 30], b=[None, None, 15], c=[None, None, 20], d=[None, None, 0])
    assert values(done, "place") == table(**{i: [12, 121, 230] for i in "abcd"})
    assert values(done, "growth") == table(a=[None, 1, 0.5], b=[None, -0.833333, 2], c=[None, 0, 1], d=[None, -1, None])
    assert values(done, "next") == table(a=[20, 30, None], b=[5, 15, None], c=[10, 20, None], d=[0, 0, None])


def test_restarts_for_each_year(done):
    r = values(done, "mark in year")
    assert [r[(i, "2020")] for i in "abcd"] == ["Min", "Other", "Min", "Max"]
    assert [r[(i, "2022")] for i in "abcd"] == ["Max", "Other", "Other", "Min"]
    assert values(done, "best with a gap")[("e", "2020")] == 5


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_formulas_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
