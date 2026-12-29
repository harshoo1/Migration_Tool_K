"""Formulas with table calculations inside them. Uses the rows of test_top_moving; values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import FOUR, ITEM, MONTH, SUM, TYPED, YEAR, only, sheet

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
    # Windows that depend on the row:
    "middle": "RUNNING_SUM(SUM([Sales])) - SUM([Sales]) / 2",
    "so far": "RUNNING_SUM(SUM([Sales])) / TOTAL(SUM([Sales]))",
    "run avg": "RUNNING_AVG(SUM([Sales]))",
    "record": 's~IF SUM([Sales]) = RUNNING_MAX(SUM([Sales])) THEN "record" ELSE "" END',
    "low and count": "RUNNING_MIN(SUM([Sales])) * 100 + RUNNING_COUNT(SUM([Sales]))",
    "run of ratio": "RUNNING_SUM(SUM([Sales]) / COUNT([Sales]))",
    "against two": "SUM([Sales]) - WINDOW_AVG(SUM([Sales]), -1, 0)",
    "around": "0 + WINDOW_SUM(SUM([Sales]), -1, 1)",
    "still to come": "WINDOW_SUM(SUM([Sales]), 0, LAST()) - SUM([Sales])",
    "since first": "WINDOW_SUM(SUM([Sales]), FIRST(), 0) + 0",
    "past only": "0 + WINDOW_SUM(SUM([Sales]), -2, -1)",
    # One table calculation inside another:
    "run of ranks": "RUNNING_SUM(RANK(SUM([Sales])))",
    "run of shares": "RUNNING_SUM(SUM([Sales]) / TOTAL(SUM([Sales])))",
    "highest run": "WINDOW_MAX(RUNNING_SUM(SUM([Sales]))) + 0",
    "three deep": "RUNNING_SUM(WINDOW_AVG(RUNNING_SUM(SUM([Sales])), -1, 0))",
    "rank before": "LOOKUP(RANK(SUM([Sales])), -1)",
    "run before": "LOOKUP([through run], -1) + [through run]", "through run": "RUNNING_SUM(SUM([Sales])) * 2",
    "in first part": "WINDOW_SUM(IF RUNNING_SUM(SUM([Sales])) / TOTAL(SUM([Sales])) <= 0.8 THEN 1 ELSE 0 END)",
    "rank of run": "RANK(RUNNING_SUM(SUM([Sales])))",
    "run of gaps": "RUNNING_SUM(LOOKUP(SUM([Sales]), -1))",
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


def side_by_side(name, field, down=()):
    """Several numbers beside each other, one of them a table calculation: Tableau's Measure Names and Measure Values."""
    chosen = "".join(f"<groupfilter function='member' level='[:Measure Names]' member='&quot;[d].[{n}]&quot;'/>" for n in (SUM, "tc"))
    only_these = f"<filter class='categorical' column='[d].[:Measure Names]'><groupfilter function='union'>{chosen}</groupfilter></filter>"
    x = sheet(name, [ITEM], [":Measure Names"], TYPED.format("Columns"), only_these, field)
    return x.replace(f"<text column='[d].[{SUM}]'/><text column='[d].[tc]'/>", "<text column='[d].[Multiple Values]'/>")


SHEETS = {
    "side by side": side_by_side("side by side", "share"), "side by side, by name": side_by_side("side by side, by name", "middle"),
    **{n: items(n) for n in ("mark", "from average", "share", "size", "in top 2", "above", "through another", "count")},
    **{n: grid(n) for n in ("best", "latest", "place", "growth", "next")},
    **{n: grid(n) for n in ("middle", "so far", "run avg", "record", "low and count", "run of ratio", "against two", "around", "still to come", "since first")},
    "over months": sheet("over months", [], [MONTH], TYPED.format("Rows"), only("c"), "middle"),
    "mark in year": grid("mark", "mark in year", "Columns"),
    # An empty cell does not change a maximum, so it is allowed here.
    "best with a gap": grid("best", "best with a gap", filters=""),
    "size behind": behind("size", "size behind"),
    "filled behind": behind("filled", "filled behind"),
    "unique behind": behind("in unique 2", "unique behind"),
    **{n: items(n) for n in ("nested", "run of ranks", "run of shares", "rank before", "in first part", "rank of run")},
    **{n: grid(n) for n in ("highest run", "three deep", "run before")},
    "place along text": sheet("place along text", [ITEM], calc=TYPED.format("Columns"), column="place"),
    "running along text": sheet("running along text", [ITEM], calc=TYPED.format("Columns"), column="middle"),
    # Refused, because the result would be a guess:
    **{n: items(n) for n in ("five unique", "median", "row field", "run of gaps")},
    "size with a gap": grid("size", "size with a gap", filters=""),
    "filled with a gap": grid("filled", "filled with a gap", filters=""),
    "size behind, by year": behind("size", "size behind, by year", [YEAR]),
    "past only": grid("past only"),
    "running with a gap": grid("middle", "running with a gap", filters=""),
    "around missing months": sheet("around missing months", [], [MONTH], TYPED.format("Rows"), only("c"), "around"),
    "place with a gap": grid("place", "place with a gap", filters=""),
}
REFUSED = list(SHEETS)[42:]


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


def by_year(done, name):
    """{item: [2020, 2021, 2022]}"""
    got = values(done, name)
    return {i: [got[i, y] for y in ("2020", "2021", "2022")] for i in "abcd"}


def test_windows_that_depend_on_the_row(done):
    # Sales by year: a 10, 20, 30; b 30, 5, 15; c 10, 10, 20; d 40, 0, 0.
    assert by_year(done, "middle") == {"a": [5, 20, 45], "b": [15, 32.5, 42.5], "c": [5, 15, 30], "d": [20, 40, 40]}
    assert by_year(done, "so far") == {"a": [0.166667, 0.5, 1], "b": [0.6, 0.7, 1], "c": [0.25, 0.5, 1], "d": [1, 1, 1]}
    assert by_year(done, "run avg") == {"a": [10, 15, 20], "b": [30, 17.5, 16.666667], "c": [10, 10, 13.333333], "d": [40, 20, 13.333333]}
    assert by_year(done, "record") == {"a": ["record"] * 3, "b": ["record", "", ""], "c": ["record"] * 3, "d": ["record", "", ""]}
    assert by_year(done, "low and count") == {"a": [1001, 1002, 1003], "b": [3001, 502, 503], "c": [1001, 1002, 1003], "d": [4001, 2, 3]}
    assert by_year(done, "run of ratio") == {"a": [10, 30, 60], "b": [30, 35, 50], "c": [10, 20, 40], "d": [40, 40, 40]}
    assert by_year(done, "against two") == {"a": [0, 5, 5], "b": [0, -12.5, 5], "c": [0, 0, 5], "d": [0, -20, 0]}
    assert by_year(done, "around") == {"a": [30, 60, 50], "b": [35, 50, 20], "c": [20, 40, 30], "d": [40, 40, 0]}
    assert by_year(done, "still to come") == {"a": [50, 30, 0], "b": [20, 15, 0], "c": [30, 20, 0], "d": [0, 0, 0]}
    assert by_year(done, "since first") == {"a": [10, 30, 60], "b": [30, 35, 50], "c": [10, 20, 40], "d": [40, 40, 40]}


def test_a_calculation_among_several_numbers(done):
    def table(name):
        assert done[1][name]["status"] == "converted", done[1][name]
        _, *rows = csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8"))
        return {r[0]: [round(float(x), 6) for x in r[1:]] for r in rows}
    assert table("side by side") == {k: [v, round(v / 195, 6)] for k, v in {"a": 60, "b": 50, "c": 40, "d": 40, "e": 5}.items()}
    assert table("side by side, by name") == {"a": [60, 30], "b": [50, 85], "c": [40, 130], "d": [40, 170], "e": [5, 192.5]}


def test_one_calculation_inside_another(done):
    # Totals: a 60, b 50, c 40, d 40, e 5. Ranks: 1, 2, 3, 3, 5. Running: 60, 110, 150, 190, 195.
    assert values(done, "nested") == dict.fromkeys("abcde", 14)
    assert values(done, "run of ranks") == {"a": 1, "b": 3, "c": 6, "d": 9, "e": 14}
    assert values(done, "run of shares") == {k: round(v / 195, 6) for k, v in {"a": 60, "b": 110, "c": 150, "d": 190, "e": 195}.items()}
    assert values(done, "rank before") == {"a": None, "b": 1, "c": 2, "d": 3, "e": 3}
    assert values(done, "in first part") == dict.fromkeys("abcde", 3)
    assert values(done, "rank of run") == {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1}
    assert by_year(done, "highest run") == {"a": [60] * 3, "b": [50] * 3, "c": [40] * 3, "d": [40] * 3}
    assert by_year(done, "three deep") == {"a": [10, 30, 75], "b": [30, 62.5, 105], "c": [10, 25, 55], "d": [40, 80, 120]}
    assert by_year(done, "run before") == {"a": [None, 80, 180], "b": [None, 130, 170], "c": [None, 60, 120], "d": [None, 160, 160]}


def test_along_names(done):
    assert values(done, "place along text") == {"a": 14, "b": 123, "c": 232, "d": 341, "e": 450}
    assert values(done, "running along text") == {"a": 30, "b": 85, "c": 130, "d": 170, "e": 192.5}


def test_running_over_missing_months(done):
    # Item c: January 10, February 10, May 20. The missing months do not change what came before.
    head, *rows = csv.reader(open(done[0] / "checks" / "over months.expected.csv", encoding="utf-8"))
    n = head.index("middle")
    assert sorted(float(r[n]) for r in rows) == [5, 15, 30]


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
