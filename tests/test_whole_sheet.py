"""Formulas with one value for the whole sheet, filters on totals, and level-of-detail
formulas over related tables. Expected values are worked out by hand from the rows below."""

import csv
import json
from pathlib import Path

import pytest

from migrator import formula as F
from migrator.pipeline import run

# Sales in 2024 by customer: ann 20, bob 50, cat 90. In 2023: ann 100, bob 10, cat none.
ORDERS = """Order,Region,Cust,Date,Ship,Sales
O1,North,ann,2023-01-05,2023-01-07,100
O2,North,bob,2023-01-20,2023-01-21,10
O3,South,ann,2024-01-10,2024-01-15,20
O4,South,cat,2024-02-03,2024-02-04,70
O5,North,bob,2024-02-10,2024-02-10,50
O6,South,cat,2024-02-12,2024-02-15,5
O6,South,cat,2024-02-12,2024-02-15,15
"""
PEOPLE = "Region,Boss\nNorth,Joe\nSouth,Sue\n"
SWITCH = "On,Label\ntrue,left\nfalse,right\n"
TABLES = {"orders": (ORDERS, ["Order:string", "Region:string", "Cust:string", "Date:date", "Ship:date", "Sales:integer"]),
          "people": (PEOPLE, ["Region:string", "Boss:string"]), "switch": (SWITCH, ["On:boolean", "Label:string"])}
YEAR, VIEW = "[Parameters].[Y]", "[Parameters].[V]"
MONTHLY = "{FIXED DATETRUNC('month', [Date]) : COUNTD([Order])}"
FORMULAS = {  # name: (type, formula)
    "cy": ("integer", f"IF YEAR([Date]) = {YEAR} THEN [Sales] ELSE 0 END"),
    "on": ("boolean", f"{VIEW} = TRUE"), "off": ("boolean", f"{VIEW} = FALSE"),
    "heading": ("string", f"IF {VIEW} THEN 'Sales' ELSE 'Profit' END"),
    "space": ("string", "''"), "one": ("integer", "MIN(1)"),
    "monthly": ("integer", MONTHLY),
    "busiest": ("integer", f"{{FIXED : MAX(IF YEAR([Date]) = {YEAR} THEN {MONTHLY} END)}}"),
    "all cy": ("integer", "{SUM([cy])}"), "cust cy": ("integer", "{FIXED [Cust] : SUM([cy])}"),
    "days": ("integer", f"IF YEAR([Date]) = {YEAR} THEN DATEDIFF('day', [Date], [Ship]) END"),
    "half": ("real", "0.5"), "lost": ("real", "[Gone] + 1"),
    "share": ("real", "IF [Region] = 'North' THEN {FIXED [Cust] : SUM([Sales])} END"),
    "latest": ("integer", "IF [Date] = {MAX([Date])} THEN [Sales] END"),
    "month before": ("integer", "IF DATETRUNC('month', [Date]) = DATEADD('month', -1, {MAX(DATETRUNC('month', [Date]))}) THEN [Sales] END"),
    "year before": ("integer", "IF YEAR([Date]) = YEAR(DATEADD('year', -1, {MAX([Date])})) THEN [Sales] END"),
    "any big": ("integer", "IF MAX([Sales] > 60) THEN 1 ELSE 0 END"), "all big": ("integer", "IF MIN([Sales] > 60) THEN 1 ELSE 0 END"),
    "place": ("integer", "RANK_UNIQUE(SUM([Sales]))"), "bare": ("string", "Cust+[Region]"),
    "up": ("boolean", "SUM([cy]) > 30"),
    "no ten": ("integer", "NULLIF([Sales], 10)"), "ratio": ("real", "SUM([Sales]) / NULLIF(SUM([Sales]) - 60, 0)"),
    "not bob": ("string", "NULLIF([Cust], 'bob')"), "all kept": ("integer", "NULLIF([Sales], NULLIF([Sales], [Sales]))"),
    "old": ("integer", "IF DATEDIFF('day', [Date], TODAY()) > 0 AND TODAY() >= {MAX([Date])} THEN [Sales] END"), "future": ("integer", "IF [Date] > TODAY() THEN 1 ELSE 0 END"),
    "proper": ("string", "PROPER([Cust] + \"-mae o'NEIL 3RD  a?B é\")"),
}


def member(field, value, how="none"):
    return (f"<filter class='categorical' column='[d].[{how}:{field}:nk]'><groupfilter function='member' level='[{how}:{field}:nk]' "
            f"member='{value}'/></filter>")


def top(count, by):
    return (f"<filter class='categorical' column='[d].[none:Cust:nk]'><groupfilter count='{count}' end='top' function='end' units='records'>"
            f"<groupfilter direction='DESC' expression='{by}' function='order'><groupfilter function='level-members' level='[none:Cust:nk]'/>"
            "</groupfilter></groupfilter></filter>")


ATLEAST_90 = "<filter class='quantitative' column='[d].[sum:Sales:qk]' included-values='in-range'><min>90</min></filter>"
NOT_EMPTY = "<filter class='quantitative' column='[d].[sum:Sales:qk]' included-values='non-null'/>"
HOW = {"none": "None", "sum": "Sum", "avg": "Avg", "usr": "User", "my": "MY"}


def instance(name):
    how, col, kind = name.split(":")
    calc = "<table-calc ordering-type='Columns'/>" if col == "place" else ""
    return (f"<column-instance column='[{col}]' derivation='{HOW[how]}' name='[{name}]' "
            f"type='{'quantitative' if kind == 'qk' else 'ordinal' if kind == 'ok' else 'nominal'}'>{calc}</column-instance>")


def sheet(name, rows=(), text=(), cols=(), filters=""):
    used = {*rows, *text, *cols, "none:Boss:nk", "none:Cust:nk", "none:Region:nk", "sum:Sales:qk", "none:on:nk", "none:off:nk", "usr:up:nk"}
    return (f"<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources><datasource-dependencies datasource='d'>"
            f"{''.join(instance(x) for x in sorted(used))}</datasource-dependencies>{filters}</view><panes><pane><mark class='Automatic'/>"
            f"<encodings>{''.join(f'<text column=%s/>' % repr(f'[d].[{x}]') for x in text)}</encodings></pane></panes>"
            f"<rows>{' / '.join(f'[d].[{x}]' for x in rows)}</rows><cols>{' + '.join(f'[d].[{x}]' for x in cols)}</cols></table></worksheet>")


CUST, BOSS, SALES = "none:Cust:nk", "none:Boss:nk", "sum:Sales:qk"
SHEETS = {
    "shown": sheet("shown", [CUST], [SALES], filters=member("on", "true")),
    "hidden": sheet("hidden", [CUST], [SALES], filters=member("off", "true")),
    "heading": sheet("heading", text=["none:heading:nk"]),
    "spaced": sheet("spaced", [CUST, "none:space:nk"], [SALES]),
    "held by an axis": sheet("held by an axis", text=[SALES], cols=["usr:one:qk"]),
    "switch": sheet("switch", ["none:Label:nk"], [SALES]),
    "large": sheet("large", [CUST], [SALES], filters=ATLEAST_90),
    "large list": sheet("large list", [CUST], filters=ATLEAST_90),
    "not empty": sheet("not empty", [CUST], [SALES], filters=NOT_EMPTY),
    "up": sheet("up", [CUST], [SALES], filters=member("up", "true", "usr")),
    "top 2": sheet("top 2", [CUST], [SALES], filters=top(2, "SUM([cy])")),
    "top 2 in north": sheet("top 2 in north", [CUST], [SALES], filters=top(2, "SUM([cy])") + member("Region", "&quot;North&quot;")),
    "top 1 always": sheet("top 1 always", [CUST], [SALES], filters=top(1, "SUM([Sales])")),
    "details": sheet("details", [BOSS], ["avg:monthly:qk", "avg:busiest:qk", "avg:all cy:qk", "avg:cust cy:qk", "sum:days:qk", "sum:all cy:qk", "sum:cust cy:qk"]),
    "dates": sheet("dates", [CUST], ["sum:latest:qk", "sum:month before:qk", "sum:year before:qk"]),
    "big": sheet("big", [CUST], ["usr:any big:qk", "usr:all big:qk"]),
    "place": sheet("place", ["usr:place:ok", CUST], cols=[SALES]),
    "bare": sheet("bare", ["none:bare:nk"], [SALES]),
    # Refused:
    "constant": sheet("constant", [], ["sum:half:qk"]), "constant by boss": sheet("constant by boss", [BOSS], ["sum:half:qk"]),
    "lost field": sheet("lost field", [BOSS], ["sum:lost:qk"]),
    "no ten": sheet("no ten", [CUST], ["sum:no ten:qk"]), "ratio": sheet("ratio", [CUST], ["usr:ratio:qk"]),
    "not bob": sheet("not bob", ["none:not bob:nk"], [SALES]), "all kept": sheet("all kept", [CUST], ["sum:all kept:qk"]),
    "proper": sheet("proper", ["none:proper:nk"], [SALES]),
    "old": sheet("old", [CUST], ["sum:old:qk"]), "future": sheet("future", [CUST], ["sum:future:qk"]),
    "months": sheet("months", ["my:Date:ok"], [SALES]),
    "two months": sheet("two months", [CUST], [SALES], filters="<filter class='categorical' column='[d].[my:Date:ok]'><groupfilter function='union'>"
                        "<groupfilter function='member' level='[my:Date:ok]' member='202301'/><groupfilter function='member' level='[my:Date:ok]' member='202402'/>"
                        "</groupfilter></filter>").replace("<column-instance", instance("my:Date:ok") + "<column-instance", 1),
    "mixed detail": sheet("mixed detail", [BOSS], ["sum:share:qk"]),
    "large places": sheet("large places", [CUST], ["usr:place:qk"], filters=ATLEAST_90),
    "place by boss": sheet("place by boss", [BOSS], ["usr:place:qk"]),
}


def book(folder: Path, formulas=FORMULAS, sheets=SHEETS, tables=TABLES) -> Path:
    named = relations = records = columns = ""
    seen = set()
    for t, (text, cols) in tables.items():
        (folder / f"{t}.csv").write_text(text)
        named += f"<named-connection name='{t}'><connection class='textscan' directory='C:/data' filename='{t}.csv'/></named-connection>"
        parts = [c.split(":") for c in cols]
        body = "".join(f"<column name='{n}' datatype='{k}' ordinal='{i}'/>" for i, (n, k) in enumerate(parts))
        relations += (f"<object caption='{t}' id='{t}_1'><properties context=''><relation connection='{t}' name='{t}.csv' table='[{t}#csv]' type='table'>"
                      f"<columns header='yes' locale='en_US' separator=',' character-set='UTF-8'>{body}</columns></relation></properties></object>")
        for n, k in parts:
            local = n if n not in seen else f"{n} ({t})"
            seen.add(n)
            records += (f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{local}]</local-name><parent-name>[{t}.csv]</parent-name>"
                        f"<local-type>{k}</local-type><_.fcp.X.true...object-id>[{t}_1]</_.fcp.X.true...object-id></metadata-record>")
    for n, (kind, f) in formulas.items():
        f = f.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
        columns += f'<column name="[{n}]" caption="{n}" datatype="{kind}" role="measure"><calculation class="tableau" formula="{f}"/></column>'

    def linked(a, b, x, y):
        return (f"<relationship><expression op='='><expression op='{x}'/><expression op='{y}'/></expression>"
                f"<first-end-point object-id='{a}_1'/><second-end-point object-id='{b}_1'/></relationship>")
    links = linked("orders", "people", "[Region]", "[Region (people)]") + linked("switch", "orders", "1", "1")
    twb = folder / "w.twb"
    twb.write_text(f"""<workbook version='18.1'><datasources><datasource name='Parameters'>
<column name='[Y]' caption='Year' datatype='integer' param-domain-type='list' value='2024'><members><member value='2023'/><member value='2024'/></members></column>
<column name='[V]' caption='View' datatype='boolean' param-domain-type='list' value='true'><members><member value='true'/><member value='false'/></members></column>
</datasource><datasource name='d' caption='D'><connection class='federated'><named-connections>{named}</named-connections>
<metadata-records>{records}</metadata-records></connection>{columns}
<_.fcp.X.true...object-graph><objects>{relations}</objects><relationships>{links}</relationships></_.fcp.X.true...object-graph>
</datasource></datasources><worksheets>{''.join(sheets.values())}</worksheets></workbook>""", encoding="utf-8")
    return twb


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("whole")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name, case=""):
    """The expected rows of a sheet, for the saved parameter values or for another one."""
    file = next(x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if (x["sheet"], x["case"]) == (name, case))
    return sorted(tuple(r) for r in list(csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8")))[1:])


EVERYONE = [("ann", "120"), ("bob", "60"), ("cat", "90")]


def test_a_switch_shows_or_hides_a_whole_sheet(done):
    assert rows(done, "shown") == EVERYONE and rows(done, "shown", "View = false") == []
    assert rows(done, "hidden") == [] and rows(done, "hidden", "View = false") == EVERYONE


def test_text_that_follows_a_parameter(done):
    assert rows(done, "heading") == [("Sales",)] and rows(done, "heading", "View = false") == [("Profit",)]


def test_constants_do_not_change_the_rows(done):
    assert [(r[0], r[-1]) for r in rows(done, "spaced")] == EVERYONE
    assert rows(done, "held by an axis") == [("270",)]


def test_tables_that_match_every_row(done):
    assert rows(done, "switch") == [("left", "270"), ("right", "270")]


def test_filters_on_totals(done):
    assert rows(done, "large") == [("ann", "120"), ("cat", "90")]
    assert rows(done, "large list") == [("ann",), ("cat",)]
    assert rows(done, "not empty") == EVERYONE
    assert rows(done, "up") == [("bob", "60"), ("cat", "90")] and rows(done, "up", "Year = 2023") == [("ann", "120")]


def test_top_n_whose_order_follows_a_parameter(done):
    assert rows(done, "top 2") == [("bob", "60"), ("cat", "90")]
    assert rows(done, "top 2", "Year = 2023") == [("ann", "120"), ("bob", "60")]
    assert rows(done, "top 2 in north") == [("bob", "60")]  # cat stays in the top 2 without sales in the north
    assert rows(done, "top 1 always") == [("ann", "120")]


def test_level_of_detail_ignores_filters_from_related_tables(done):
    def numbers(case=""):
        return {r[0]: [round(float(x), 6) for x in r[1:]] for r in rows(done, "details", case)}
    # Orders per month: 2 in January 2023, 1 in January 2024 and 3 in February 2024.
    # Each result counts once, however many orders it covers: Joe has ann (20) and bob (50) in two months.
    assert numbers() == {"Joe": [2.5, 3, 160, 35, 0, 160, 70], "Sue": [2, 3, 160, 55, 12, 160, 110]}


def test_rows_compared_with_a_level_of_detail_result(done):
    # The last date is 12 February 2024, when cat bought 5 and 15. The month before is January 2024.
    assert rows(done, "dates") == [("ann", "\\N", "20", "100"), ("bob", "\\N", "\\N", "10"), ("cat", "20", "\\N", "\\N")]


def test_largest_and_smallest_of_true_and_false(done):
    assert rows(done, "big") == [("ann", "1", "0"), ("bob", "0", "0"), ("cat", "1", "0")]


def test_a_total_that_mixes_row_values_with_level_of_detail_counts_rows(done):
    # The orders of the North are one of ann (120 in all) and two of bob (60 in all).
    assert rows(done, "mixed detail") == [("Joe", "240"), ("Sue", "\\N")]


def test_a_constant_belongs_to_no_related_table(done):
    # Tableau counts it once, not once for each order. Beside a category that is not known.
    assert rows(done, "constant") == [("0.5",)]
    assert done[1]["constant by boss"]["status"] == "manual"


def test_a_field_missing_from_the_workbook_is_reported(done):
    assert done[1]["lost field"]["status"] == "manual"


def test_a_rank_written_beside_the_axis(done):
    assert sorted(r[1:] + r[:1] for r in rows(done, "place")) == [("ann", "120", "1"), ("bob", "60", "3"), ("cat", "90", "2")]
    assert done[1]["place"]["type"] == "clusteredBarChart"


def test_field_names_without_brackets(done):
    assert F.parse("Party+[Gender]") == F.parse("[Party]+[Gender]")
    assert rows(done, "bare")[0] == ("annNorth", "100")


@pytest.mark.parametrize("name, expected", [
    ("no ten", {"ann": 120, "bob": 50, "cat": 90}), ("ratio", {"ann": 2, "bob": None, "cat": 3}),
    ("not bob", {"ann": 120, None: 60, "cat": 90}), ("all kept", {"ann": 120, "bob": 60, "cat": 90}),
    ("old", {"ann": 120, "bob": 60, "cat": 90}), ("future", {"ann": 0, "bob": 0, "cat": 0}),  # the last order is of 2024
    ("proper", {"Ann-Mae O'Neil 3rd  A?B É": 120, "Bob-Mae O'Neil 3rd  A?B É": 60, "Cat-Mae O'Neil 3rd  A?B É": 90}),
    ("months", {"2023-01-01": 110, "2024-01-01": 20, "2024-02-01": 140}), ("two months", {"ann": 100, "bob": 60, "cat": 90}),
])
def test_small_rules(done, name, expected):
    def cell(v):
        return None if v == "\\N" else v
    assert {cell(r[0]) and r[0][:10 if name == "months" else 99]: cell(r[1]) and float(r[1]) for r in rows(done, name)} == expected


def test_a_rank_along_a_field_of_another_table(done):
    # Joe sold 160 and Sue 110.
    assert [(r[0], r[-1]) for r in rows(done, "place by boss")] == [("Joe", "1"), ("Sue", "2")]


@pytest.mark.parametrize("name", ["large places"])
def test_unclear_sheets_are_refused(done, name):
    assert done[1][name]["status"] == "manual"


def test_tables_that_sort_text_differently_can_be_related(tmp_path):
    from tableauhyperapi import Connection, CreateMode, HyperProcess, Telemetry
    from migrator.data import HyperFile
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hyper:
        path = tmp_path / "a.hyper"
        with Connection(hyper.endpoint, str(path), CreateMode.CREATE) as c:
            c.execute_command('CREATE TABLE a (k text COLLATE "en_US_CI")')
            c.execute_command('CREATE TABLE b (k text COLLATE "binary")')
        file = HyperFile(hyper, path, tmp_path / "work")
        assert not file.runs("SELECT 1 FROM a, b WHERE a.k = b.k LIMIT 0")
        assert file.runs('SELECT 1 FROM a, b WHERE (a.k COLLATE "binary") = (b.k COLLATE "binary") LIMIT 0')
        file.close()


def test_the_comparison_knows_which_queries_have_a_column_for_hidden_rows(done):
    for x in json.loads((done[0] / "checks" / "_index.json").read_text()):
        query = (done[0] / "checks" / f"{x['file']}.dax").read_text()
        assert x["row_shown"] == ('"(row shown)"' in query), x["sheet"]
