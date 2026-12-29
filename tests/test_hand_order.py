"""Calculations along an order set by hand, and hidden values. Uses the rows of test_top_moving; values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import BACK, FOUR, ITEM, SUM, TYPED, YEAR, YEAR_2020, calc, moving, only, sheet, top

FORMULAS = {"per item": "AVG({FIXED [Item] : SUM([Sales])})", "before last": "b~[Year] < {MAX([Year])}", "before N": "b~[Year] <= {MAX([Year])} - [Parameters].[N]",
            "in last": "b~[Year] = {MAX([Year])}",
            "last year": "SUM(IF [Year] = {MAX([Year])} THEN [Sales] END)", "share": "SUM([Sales]) / SUM({SUM([Sales])})",
            "town": 's~CASE [Item] WHEN "a" THEN "Newark" WHEN "b" THEN "New York" WHEN "c" THEN "Oslo" WHEN "d" THEN "Bern" ELSE "Of" END',
            "code": 's~[Item] + "1"', "capitals": 's~IF [Item] = "a" THEN "Zed" ELSE "apple" END',
            "before": "LOOKUP(SUM([Sales]), -1)", "place": "INDEX()", "run": "RUNNING_SUM(SUM([Sales]))"}
CHANGE = calc("Difference", "Columns", BACK, diff_options="Relative")
PARETO = calc("CumTotal", "Columns", aggregation="Sum") + calc("PctTotal", "Columns")
AVERAGE = moving(-1, 0).replace("'Rows'", "'Columns'")
DOWN = TYPED.format("Columns")


def order(*items, direction="ASC"):
    inner = "".join(f"<bucket>&quot;{i}&quot;</bucket>" for i in items)
    return f"<manual-sort column='[d].[{ITEM}]' direction='{direction}'><dictionary>{inner}</dictionary></manual-sort>"


def without(item, kind="kind='hide'"):
    return (f"<filter class='categorical' column='[d].[{ITEM}]' {kind}><groupfilter function='except'>"
            f"<groupfilter function='level-members' level='[{ITEM}]'/><groupfilter function='member' level='[{ITEM}]' member='&quot;{item}&quot;'/>"
            "</groupfilter></filter>")


LAST = ("<filter class='categorical' column='[d].[none:before last:nk]' context='true'>"
        "<groupfilter function='member' level='[none:before last:nk]' member='true'/></filter>")


IN_LAST = LAST.replace("before last", "in last").replace(" context='true'", "")


def known(text):
    """Declare the fields that LAST and IN_LAST filter by."""
    end = "</datasource-dependencies>"
    return text.replace(end, "".join(f"<column-instance column='[{n}]' derivation='None' name='[none:{n}:nk]' type='nominal'/>"
                                     for n in ("before last", "before N", "in last", "town", "code", "capitals")) + end)


def by_total(direction="DESC"):
    return f"<computed-sort column='[d].[{ITEM}]' direction='{direction}' using='[d].[{SUM}]'/>"


# Without d no two totals are equal: a 60, b 50, c 40, e 5.
NO_TIE = only("a", "b", "c", "e")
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
    "place by total": sheet("place by total", [ITEM], calc=DOWN, filters=NO_TIE + by_total(), column="place"),
    "before by total": sheet("before by total", [ITEM], calc=DOWN, filters=NO_TIE + by_total("ASC"), column="before"),
    "running by total": sheet("running by total", [ITEM], calc=calc("CumTotal", "Columns"), filters=NO_TIE + by_total()),
    "pareto": sheet("pareto", [ITEM], calc=PARETO, filters=NO_TIE + by_total()),
    "pareto by hand": sheet("pareto by hand", [ITEM], calc=PARETO, filters=HAND),
    "pareto in a year": sheet("pareto in a year", [ITEM], [YEAR], PARETO, FOUR + order("b", "a", "d", "c")),
    "pareto along years": sheet("pareto along years", [ITEM], [YEAR], PARETO.replace("Columns", "Rows")),
    "along names": known(sheet("along names", ["none:town:nk"], calc=PARETO)),
    "place along names": known(sheet("place along names", ["none:town:nk"], calc=DOWN, column="place")),
    "change along names": sheet("change along names", [ITEM], [YEAR], CHANGE, FOUR),
    "average along names": sheet("average along names", [ITEM], calc=AVERAGE),
    "before along names": sheet("before along names", [ITEM], calc=DOWN, column="before"),
    "top 2 with place": sheet("top 2 with place", [ITEM], calc=DOWN, filters=top(2) + by_total(), column="place"),
    "context, same numbers": sheet("context, same numbers", [], calc="", filters=only("a", "b", extra="context='true'"), column="per item"),
    "context by a fixed formula": known(sheet("context by a fixed formula", [ITEM], calc="", filters=LAST)),
    "context, other numbers": sheet("context, other numbers", [], calc="", filters=YEAR_2020.format("context='true'"), column="per item"),
    "context, last year": known(sheet("context, last year", [ITEM], calc="", filters=LAST, column="last year")),
    "context, by a parameter": known(sheet("context, by a parameter", [ITEM], calc="", filters=LAST.replace("before last", "before N"), column="last year")),
    "context, share": sheet("context, share", [ITEM], calc="", filters=only("a", "b", extra="context='true'"), column="share"),
    "context, then a filter": known(sheet("context, then a filter", [ITEM], calc="", filters=LAST + IN_LAST)),
    # Refused, because the result would be a guess:
    "context, category": known(sheet("context, category", ["none:in last:nk"], calc="", filters=LAST)),
    "along codes": known(sheet("along codes", ["none:code:nk"], calc=PARETO)),
    "along capitals": known(sheet("along capitals", ["none:capitals:nk"], calc=DOWN, column="place")),
    "pareto, two directions": sheet("pareto, two directions", [ITEM], [YEAR], calc("CumTotal", "Rows") + calc("PctTotal", "Columns"), FOUR),
    "percent, then running": sheet("percent, then running", [ITEM], calc=calc("PctTotal", "Columns") + calc("CumTotal", "Columns"), filters=HAND),
    "pareto, tie": sheet("pareto, tie", [ITEM], calc=PARETO, filters=by_total()),
    "place by total, tie": sheet("place by total, tie", [ITEM], calc=DOWN, filters=by_total(), column="place"),
    "place by total, by year": sheet("place by total, by year", [ITEM], [YEAR], DOWN, FOUR + by_total(), "place"),
    "value missing": sheet("value missing", [ITEM], calc=CHANGE, filters=BAD),
    "turned round": sheet("turned round", [ITEM], calc=CHANGE, filters=order("e", "a", "c", "b", "d", direction="DESC")),
    "unknown kind": sheet("unknown kind", [ITEM], filters=without("a", "kind='other'")),
}
REFUSED = list(SHEETS)[31:]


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


def test_calculations_follow_the_order_of_a_total(done):
    assert values(done, "place by total") == {"a": 1, "b": 2, "c": 3, "e": 4}
    assert values(done, "before by total") == {"e": None, "c": 5, "b": 40, "a": 50}
    assert values(done, "running by total") == {"a": 60, "b": 110, "c": 150, "e": 155}
    assert values(done, "top 2 with place") == {"a": 1, "b": 2}


def test_pareto(done):
    assert values(done, "pareto") == {"a": 0.387097, "b": 0.709677, "c": 0.967742, "e": 1}  # of 155
    assert values(done, "pareto by hand") == {"e": 0.025641, "a": 0.333333, "c": 0.538462, "b": 0.794872, "d": 1}  # of 195
    r = values(done, "pareto in a year")  # 2020: b 30, a 10, d 40, c 10, of 90
    assert [r[i + "2020"] for i in "badc"] == [0.333333, 0.444444, 0.888889, 1]
    r = values(done, "pareto along years")
    assert [r["a" + y] for y in ("2020", "2021", "2022")] == [0.166667, 0.5, 1] and (r["e2020"], r["e2022"]) == (1, None)


def test_along_names(done):
    def by_town(name):
        assert done[1][name]["status"] == "converted", done[1][name]
        head, *rows = csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8"))
        town, last = head.index("town"), max(i for i, h in enumerate(head) if h != "town")
        return {r[town]: round(float(r[last]), 6) for r in rows}
    # Bern 40, New York 50, Newark 60, Of 5, Oslo 40. Together 195.
    assert by_town("along names") == {"Bern": 0.205128, "New York": 0.461538, "Newark": 0.769231, "Of": 0.794872, "Oslo": 1}
    assert by_town("place along names") == {"Bern": 1, "New York": 2, "Newark": 3, "Of": 4, "Oslo": 5}
    r = values(done, "change along names")  # 2020: a 10, b 30, c 10, d 40
    assert [r[i + "2020"] for i in "abcd"] == [None, 20, -20, 30]
    assert values(done, "average along names") == {"a": 60, "b": 55, "c": 45, "d": 40, "e": 22.5}
    assert values(done, "before along names") == {"a": None, "b": 60, "c": 50, "d": 40, "e": 40}


def test_fixed_formulas_come_after_context_filters(done):
    assert values(done, "context, same numbers") == {"": 55}  # a 60 and b 50
    assert values(done, "context, other numbers") == {"": 19}  # 2020 only: a 10, b 30, c 10, d 40, e 5. Over all rows it is 39.
    # The filter leaves 2020 and 2021, so the last year is 2021, not 2022.
    assert values(done, "context, last year") == {"a": 20, "b": 5, "c": 10, "d": 0, "e": None}
    assert values(done, "context, then a filter") == {"a": 20, "b": 5, "c": 10, "d": 0}
    assert values(done, "context, by a parameter") == values(done, "context, last year")  # the parameter is 1
    assert values(done, "context, share") == {"a": 0.545455, "b": 0.454545}  # of 110, not of 195


def test_a_fixed_formula_inside_a_context_filter_reads_all_rows(done):
    # 2020 and 2021 only. Read after its own filter, the last year would be 2021 and only 2020 would stay.
    assert values(done, "context by a fixed formula") == {"a": 30, "b": 35, "c": 20, "d": 40, "e": 5}


def test_hidden_values_still_count(done):
    assert values(done, "hidden, change") == {"a": 55, "c": -20, "b": 10, "d": -10}
    assert values(done, "filtered, change") == {"a": None, "c": -20, "b": 10, "d": -10}
    assert values(done, "hidden, share") == {k: round(v / 195, 6) for k, v in {"b": 50, "c": 40, "d": 40, "e": 5}.items()}
    assert values(done, "hidden only") == {"b": 50, "c": 40, "d": 40, "e": 5}


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_orders_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
