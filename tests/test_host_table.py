"""Formulas over several related tables. Each order leads to one person, so the formula is worked out on the orders.

Sales by customer: ann 100 in the North and 20 in the South, bob 10 and 50 in the North, cat 70, 5 and 15 in the South.
Joe has the North at a rate of 2, Sue the South at a rate of 3.
"""

import json
from pathlib import Path

import pytest

import test_whole_sheet as base
from migrator.pipeline import run
from test_whole_sheet import BOSS, CUST, ORDERS, TABLES, YEAR, sheet

PEOPLE = "Region,Boss,Rate\nNorth,Joe,2\nSouth,Sue,3\n"
FORMULAS = {
    "pay": ("integer", "SUM([Sales] * [Rate])"),
    "joes": ("integer", "COUNTD(IF [Boss] = 'Joe' THEN [Cust] END)"),
    "first boss": ("string", "{FIXED [Cust] : MIN([Boss])}"),
    "label": ("string", "[Boss] + ' ' + [Cust]"),
    "per boss": ("integer", "{FIXED [Boss] : SUM([Sales])}"),
    "cy": ("integer", f"IF YEAR([Date]) = {YEAR} THEN [Sales] * [Rate] END"),
    "per boss cy": ("integer", "{FIXED [Boss] : SUM([cy])}"),
    "left over": ("real", "SUM([per boss] - {FIXED [Boss] : MIN([Rate])})"),
    "switched": ("integer", "SUM(IF [On] THEN [Sales] END)"),
    "mixed cust": ("integer", "COUNTD([Cust]) * 100 + SUM([Sales])"),
    "big cust": ("integer", "SUM(IF {FIXED [Cust] : SUM([Sales])} > 80 THEN [Sales] END)"),
    "latest": ("integer", "SUM(IF YEAR([Date]) = YEAR({MAX([Date])}) THEN [Sales] END)"),
    "avg cust": ("real", "AVG({INCLUDE [Cust] : SUM([Sales])})"), "both bosses": ("integer", "SUM({EXCLUDE [Boss] : SUM([Sales])})"),
    "place": ("integer", "RANK(SUM([Sales]))"),
    "on": ("boolean", "TRUE"), "off": ("boolean", "FALSE"), "up": ("integer", "SUM([Sales])"),
}
def top(count, by, how="none:Boss:nk"):
    return base.top(count, by).replace("none:Cust:nk", how)


JOE = "<filter class='categorical' column='[d].[none:Boss:nk]'><groupfilter function='member' level='[none:Boss:nk]' member='&quot;Joe&quot;'/></filter>"
def first(field, value):
    return (f"<filter class='categorical' column='[d].[none:{field}:nk]' context='true'><groupfilter function='member' level='[none:{field}:nk]' "
            f"member='&quot;{value}&quot;'/></filter>")


PLAIN = "derivation='Sum' name='[sum:Sales:qk]' type='quantitative'></column-instance>"
SHEETS = {
    "pay": sheet("pay", [CUST], ["usr:pay:qk"]), "pay in all": sheet("pay in all", [], ["usr:pay:qk"]),
    "pay by boss": sheet("pay by boss", [BOSS], ["usr:pay:qk"]), "pay under joe": sheet("pay under joe", [CUST], ["usr:pay:qk"], filters=JOE),
    "joes": sheet("joes", [CUST], ["usr:joes:qk"]), "joes in all": sheet("joes in all", [], ["usr:joes:qk"]),
    "first boss": sheet("first boss", ["none:first boss:nk"], ["sum:Sales:qk"]),
    "label": sheet("label", ["none:label:nk"], ["sum:Sales:qk"]),
    "per boss": sheet("per boss", [CUST], ["sum:per boss:qk"]), "per boss in all": sheet("per boss in all", [], ["sum:per boss:qk"]),
    "cy": sheet("cy", [CUST], ["sum:cy:qk"]), "per boss cy": sheet("per boss cy", [CUST], ["sum:per boss cy:qk"]),
    "left over": sheet("left over", [], ["usr:left over:qk"]),
    "rates": sheet("rates", [CUST], ["sum:Rate:qk"]),
    "rank of bosses": sheet("rank of bosses", [BOSS], ["usr:place:qk"]),
    "part": sheet("part", [BOSS], ["sum:Sales:qk"]).replace(PLAIN, PLAIN.replace("></", "><table-calc ordering-type='Columns' type='PctTotal'/></")),
    "avg cust": sheet("avg cust", [BOSS], ["usr:avg cust:qk"]), "both bosses": sheet("both bosses", [BOSS], ["usr:both bosses:qk"]),
    "best boss": sheet("best boss", [BOSS], ["sum:Sales:qk"], filters=top(1, "SUM([Sales])")),
    "most customers": sheet("most customers", [BOSS], ["sum:Sales:qk"], filters=top(1, "[mixed cust]")),
    "best payer": sheet("best payer", [CUST], ["usr:pay:qk"], filters=base.top(1, "[pay]")),
    "best by pay": sheet("best by pay", [BOSS], ["sum:Sales:qk"], filters=top(1, "[pay]")),
    "best by customers": sheet("best by customers", [BOSS], ["sum:Sales:qk"], filters=top(1, "[big cust]")),
    "best latest": sheet("best latest", [BOSS], ["sum:Sales:qk"], filters=top(1, "[latest]")),
    "best of the south": sheet("best of the south", [CUST], ["sum:Sales:qk"], filters=base.top(1, "SUM([Sales])") + first("Region", "South")),
    "best payer of the south": sheet("best payer of the south", [CUST], ["usr:pay:qk"], filters=base.top(1, "SUM([Sales])") + first("Region", "South")),
    "best pay in the south": sheet("best pay in the south", [CUST], ["sum:Sales:qk"], filters=base.top(1, "[pay]") + first("Region", "South")),
    # Refused: the filter that comes first is on another table, or the total holds a FIXED formula.
    "best under sue": sheet("best under sue", [CUST], ["sum:Sales:qk"], filters=base.top(1, "SUM([Sales])") + first("Boss", "Sue")),
    "best big in the south": sheet("best big in the south", [CUST], ["sum:Sales:qk"], filters=base.top(1, "[big cust]") + first("Region", "South")),
    # Refused: a rate counts once for each boss, so orders do not decide it.
    "best rate": sheet("best rate", [CUST], ["sum:Sales:qk"], filters=base.top(1, "SUM([Rate])")),
    # Refused: every order matches both rows of the switch, so there is no single row to look up.
    "switched": sheet("switched", [CUST], ["usr:switched:qk"]),
}


REFUSED = ("switched", "best rate", "best under sue", "best big in the south")


def book(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    tables = {**TABLES, "people": (PEOPLE, ["Region:string", "Boss:string", "Rate:integer"])}
    return base.book(folder, FORMULAS, SHEETS, tables)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("host")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


@pytest.mark.parametrize("name", SHEETS)
def test_status(done, name):
    assert (done[1][name]["status"] == "manual") == (name in REFUSED), done[1][name]


@pytest.mark.parametrize("name, expected", [
    ("pay", {"ann": 260, "bob": 120, "cat": 270}), ("pay in all", {"": 650}), ("pay by boss", {"Joe": 320, "Sue": 330}),
    ("pay under joe", {"ann": 200, "bob": 120}),
    ("joes", {"ann": 1, "bob": 1, "cat": 0}), ("joes in all", {"": 2}),
    ("first boss", {"Joe": 180, "Sue": 90}),
    ("label", {"Joe ann": 100, "Joe bob": 60, "Sue ann": 20, "Sue cat": 90}),
    ("per boss", {"ann": 270, "bob": 160, "cat": 110}), ("per boss in all", {"": 270}),  # once for each boss
    ("cy", {"ann": 60, "bob": 100, "cat": 270}), ("per boss cy", {"ann": 430, "bob": 100, "cat": 330}),
    ("left over", {"": 265}),  # 160 - 2 and 110 - 3
    ("rates", {"ann": 5, "bob": 2, "cat": 3}),  # a rate counts once for each boss
    ("part", {"Joe": 0.592593, "Sue": 0.407407}),  # 160 and 110 of 270
    ("avg cust", {"Joe": 80, "Sue": 55}), ("both bosses", {"Joe": 270, "Sue": 270}),
    ("best boss", {"Joe": 160}), ("most customers", {"Joe": 160}), ("best payer", {"cat": 270}), ("best by pay", {"Sue": 110}),
    ("best by customers", {"Sue": 110}),  # bob does not count: Joe 100, Sue 20 + 90
    ("best latest", {"Sue": 110}),  # 2024: Joe 50, Sue 110
    ("best of the south", {"cat": 90}), ("best pay in the south", {"cat": 90}), ("best payer of the south", {"cat": 270}),  # over all regions ann is first
    ("rank of bosses", {"Joe": 1, "Sue": 2}),
])
def test_numbers(done, name, expected):
    assert {r[0] if len(r) > 1 else "": round(float(r[-1]), 6) for r in base.rows(done, name)} == expected


def test_an_order_without_a_person_is_refused(tmp_path):
    # Tableau might keep or drop that order, so the formula is not converted.
    book(tmp_path)
    (tmp_path / "orders.csv").write_text(ORDERS + "O7,West,ann,2024-03-01,2024-03-02,5\n")
    r = run(str(tmp_path / "w.twb"), str(tmp_path / "out"), lambda **_: None, use_claude=False)[0]
    sheets = {s["sheet"]: s["status"] for s in json.loads((Path(r["folder"]) / "migration_report.json").read_text())["sheet_details"]}
    assert sheets["pay"] == sheets["label"] == sheets["best boss"] == "manual" and sheets["rates"] != "manual"
