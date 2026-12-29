"""Calculations along an order set by hand, and hidden values. Uses the rows of test_top_moving; values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import BACK, FOUR, ITEM, TYPED, YEAR, calc, moving, sheet

FORMULAS = {"before": "LOOKUP(SUM([Sales]), -1)", "place": "INDEX()", "run": "RUNNING_SUM(SUM([Sales]))"}
CHANGE = calc("Difference", "Columns", BACK, diff_options="Relative")
AVERAGE = moving(-1, 0).replace("'Rows'", "'Columns'")
DOWN = TYPED.format("Columns")


def order(*items, direction="ASC"):
    inner = "".join(f"<bucket>&quot;{i}&quot;</bucket>" for i in items)
    return f"<manual-sort column='[d].[{ITEM}]' direction='{direction}'><dictionary>{inner}</dictionary></manual-sort>"


def without(item, kind="kind='hide'"):
    return (f"<filter class='categorical' column='[d].[{ITEM}]' {kind}><groupfilter function='except'>"
            f"<groupfilter function='level-members' level='[{ITEM}]'/><groupfilter function='member' level='[{ITEM}]' member='&quot;{item}&quot;'/>"
            "</groupfilter></filter>")


HAND, BAD = order("e", "a", "c", "b", "d"), order("a", "b", "c")
SHEETS = {
    "change": sheet("change", [ITEM], calc=CHANGE, filters=HAND),
    "change, other order": sheet("change, other order", [ITEM], calc=CHANGE, filters=order("a", "b", "c", "d", "e")),
    "average": sheet("average", [ITEM], calc=AVERAGE, filters=HAND),
    "run": sheet("run", [ITEM], calc=DOWN, filters=HAND, column="run"),
    "before": sheet("before", [ITEM], calc=DOWN, filters=HAND, column="before"),
    "place": sheet("place", [ITEM], calc=DOWN, filters=HAND, column="place"),
    "change in year": sheet("change in year", [ITEM], [YEAR], CHANGE, FOUR + order("b", "a", "d", "c")),
    "hidden, change": sheet("hidden, change", [ITEM], calc=CHANGE, filters=HAND + without("e")),
    "filtered, change": sheet("filtered, change", [ITEM], calc=CHANGE, filters=HAND + without("e", "")),
    "hidden, share": sheet("hidden, share", [ITEM], calc=calc("PctTotal", "Columns"), filters=without("a")),
    "hidden only": sheet("hidden only", [ITEM], filters=without("a")),
    # Refused, because the result would be a guess:
    "value missing": sheet("value missing", [ITEM], calc=CHANGE, filters=BAD),
    "turned round": sheet("turned round", [ITEM], calc=CHANGE, filters=order("e", "a", "c", "b", "d", direction="DESC")),
    "unknown kind": sheet("unknown kind", [ITEM], filters=without("a", "kind='other'")),
}
REFUSED = list(SHEETS)[11:]


def book(folder: Path) -> Path:
    return base.book(folder, FORMULAS, SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("order")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def values(done, name):
    """The last number of each row, by item (and year)."""
    assert done[1][name]["status"] == "converted", done[1][name]
    file = next(x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name)
    head, *found = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    dims = [head.index(h) for h in ("Item", "Year") if h in head]
    last = max(i for i in range(len(head)) if i not in dims)
    return {"".join(r[i] for i in dims): None if r[last] == "\\N" else round(float(r[last]), 6) for r in found}


def test_calculations_follow_the_order(done):
    # Totals in the order set by hand: e 5, a 60, c 40, b 50, d 40.
    assert values(done, "change") == {"e": None, "a": 55, "c": -20, "b": 10, "d": -10}
    assert values(done, "change, other order") == {"a": None, "b": -10, "c": -10, "d": 0, "e": -35}
    assert values(done, "average") == {"e": 5, "a": 32.5, "c": 50, "b": 45, "d": 45}
    assert values(done, "run") == {"e": 5, "a": 65, "c": 105, "b": 155, "d": 195}
    assert values(done, "before") == {"e": None, "a": 5, "c": 60, "b": 40, "d": 50}
    assert values(done, "place") == {"e": 1, "a": 2, "c": 3, "b": 4, "d": 5}
    r = values(done, "change in year")
    assert [r[i + "2020"] for i in "badc"] == [None, -20, 30, -30]


def test_hidden_values_still_count(done):
    assert values(done, "hidden, change") == {"a": 55, "c": -20, "b": 10, "d": -10}
    assert values(done, "filtered, change") == {"a": None, "c": -20, "b": 10, "d": -10}
    assert values(done, "hidden, share") == {k: round(v / 195, 6) for k, v in {"b": 50, "c": 40, "d": 40, "e": 5}.items()}
    assert values(done, "hidden only") == {"b": 50, "c": 40, "d": 40, "e": 5}


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_orders_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
