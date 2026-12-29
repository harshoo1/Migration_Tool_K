"""Top N filters, ranks, moving calculations and differences. Expected values are worked out by hand."""

import csv
import json
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from migrator.pipeline import run

# Totals by item: a 60, b 50, c 40, d 40, e 5. The years have no gap; item e has no 2021.
ROWS = [(2020, "2020-01-05", "a", 10), (2021, "2020-02-05", "a", 20), (2022, "2020-03-05", "a", 30),
        (2020, "2020-01-06", "b", 30), (2021, "2020-02-06", "b", 5), (2022, "2020-03-06", "b", 15),
        (2020, "2020-01-07", "c", 10), (2021, "2020-02-07", "c", 10), (2022, "2020-05-07", "c", 20),
        (2020, "2020-01-08", "d", 40), (2021, "2020-02-08", "d", 0), (2022, "2020-03-08", "d", 0),
        (2020, "2020-01-09", "e", 5), (2022, "2020-03-09", "e", None)]
COLUMNS = [("Year", "integer"), ("Date", "date"), ("Item", "string"), ("Sales", "integer")]
YEAR, ITEM, MONTH, SUM = "none:Year:ok", "none:Item:nk", "tmn:Date:ok", "sum:Sales:qk"
FORMULAS = {"typed avg": "WINDOW_AVG(SUM([Sales]), -1, 0)", "typed rank": "RANK_DENSE(SUM([Sales]))",
            "typed run": "RUNNING_SUM(SUM([Sales]))", "per item": "AVG({FIXED [Item] : SUM([Sales])})", "odd": "SUM([Sales]) - WINDOW_MEDIAN(SUM([Sales]))"}


def top(count, field="SUM([Sales])", end="top", direction="DESC"):
    return (f"<filter class='categorical' column='[d].[{ITEM}]'><groupfilter count='{count}' end='{end}' function='end' units='records'>"
            f"<groupfilter direction='{direction}' expression='{field}' function='order'><groupfilter function='level-members' level='[{ITEM}]'/>"
            "</groupfilter></groupfilter></filter>")


def only(*items, extra=""):
    inner = "".join(f"<groupfilter function='member' level='[{ITEM}]' member='&quot;{i}&quot;'/>" for i in items)
    return f"<filter class='categorical' column='[d].[{ITEM}]' {extra}><groupfilter function='union'>{inner}</groupfilter></filter>"


YEAR_2022 = ("<filter class='categorical' column='[d].[none:Year:ok]' context='true'><groupfilter function='member' level='[none:Year:ok]' member='2022'/></filter>")
YEAR_2020 = ("<filter class='categorical' column='[d].[none:Year:ok]' {}><groupfilter function='member' level='[none:Year:ok]' member='2020'/></filter>")


def sheet(name, rows, cols=(), calc=None, filters="", column="Sales"):
    """calc is the table calculation on SUM(Sales), or on the formula field named by column."""
    def shelf(items):
        return " * ".join(f"[d].[{x}]" for x in items)
    tc = "" if calc is None else (f"<column-instance column='[{column}]' derivation='{'Sum' if column == 'Sales' else 'User'}' "
                                  f"name='[tc]' type='quantitative'>{calc}</column-instance>")
    shown = f"<text column='[d].[{SUM}]'/>" + ("" if calc is None else "<text column='[d].[tc]'/>")
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources>
<datasource-dependencies datasource='d'>
<column-instance column='[Year]' derivation='None' name='[{YEAR}]' type='ordinal'/>
<column-instance column='[Item]' derivation='None' name='[{ITEM}]' type='nominal'/>
<column-instance column='[Date]' derivation='Month-Trunc' name='[{MONTH}]' type='ordinal'/>
<column-instance column='[Sales]' derivation='Sum' name='[{SUM}]' type='quantitative'/>{tc}
</datasource-dependencies>{filters}</view><panes><pane><mark class='Automatic'/><encodings>{shown}</encodings></pane></panes>
<rows>{shelf(rows)}</rows><cols>{shelf(cols)}</cols></table></worksheet>"""


def calc(kind, direction="Rows", inside="", **options):
    more = " ".join(f"{k.replace('_', '-').strip('-')}='{v}'" for k, v in options.items())
    return f"<table-calc ordering-type='{direction}' type='{kind}' {more}>{inside}</table-calc>"


def moving(a, b, fn="Avg", options="IncludeCurrent"):
    return calc("WindowTotal", aggregation=fn, _from=a, to=b, window_options=options)


BACK = "<address><value>-1</value></address>"
FOUR = only("a", "b", "c", "d")
TYPED = "<table-calc ordering-type='{}'/>"
SHEETS = {
    "top 2": sheet("top 2", [ITEM], filters=top(2)),
    "top 2 in 2020": sheet("top 2 in 2020", [ITEM], filters=top(2) + YEAR_2020.format("")),
    "top by parameter": sheet("top by parameter", [ITEM], filters=top("[Parameters].[N]")),
    "bottom 1": sheet("bottom 1", [ITEM], filters=top(1, end="bottom")), "bottom 1 in 2020": sheet("bottom 1 in 2020", [ITEM], filters=top(1, end="bottom") + YEAR_2020.format("")),
    "bottom by parameter": sheet("bottom by parameter", [ITEM], filters=top("[Parameters].[N]", end="bottom", field="SUM([Sales]) - [Parameters].[N]") + only("a", "e")),
    "top after context": sheet("top after context", [ITEM], filters=top(2) + YEAR_2020.format("context='true'")),
    "top after two": sheet("top after two", [ITEM], [YEAR], filters=top(1) + only("a", "b", "c", extra="context='true'") + YEAR_2020.format("").replace("'2020'", "'2021'").replace("<filter ", "<filter context='true' ")),
    "bottom after context": sheet("bottom after context", [ITEM], filters=YEAR_2020.format("context='true'") + top("[Parameters].[N]", end="bottom")),
    "rank": sheet("rank", [ITEM], calc=calc("Rank", "Columns", rank_options="Competition,Descending")),
    "rank in year": sheet("rank in year", [ITEM], [YEAR], calc("Rank", "Columns", rank_options="ModifiedCompetition,Ascending")),
    "typed rank": sheet("typed rank", [ITEM], calc=TYPED.format("Columns"), column="typed rank"),
    "average": sheet("average", [ITEM], [YEAR], moving(-1, 0), FOUR),
    "full average": sheet("full average", [ITEM], [YEAR], moving(-1, 0, options="IncludeCurrent,NullIfIncomplete"), FOUR),
    "centred sum": sheet("centred sum", [], [YEAR], moving(-1, 1, "Sum")),
    "typed avg": sheet("typed avg", [ITEM], [YEAR], TYPED.format("Rows"), FOUR, "typed avg"),
    "typed run": sheet("typed run", [ITEM], [YEAR], TYPED.format("Rows"), FOUR, "typed run"),
    "difference": sheet("difference", [ITEM], [YEAR], calc("Difference", inside=BACK, diff_options="Relative"), FOUR),
    "growth": sheet("growth", [], [YEAR], calc("PctDiff", inside=BACK, diff_options="Relative")),
    "months": sheet("months", [], [MONTH], moving(-1, 0), only("a", "b")),
    "per item": sheet("per item", [], [YEAR], "", column="per item"),
    "along text": sheet("along text", [ITEM], [YEAR], calc("Difference", "Columns", BACK, diff_options="Relative"), FOUR),
    # Refused, because the result would be a guess:
    "tie at the end": sheet("tie at the end", [ITEM], filters=top(3)),
    "bottom with an empty total": sheet("bottom with an empty total", [ITEM], filters=top(1, end="bottom") + YEAR_2022),
    "bottom upside down": sheet("bottom upside down", [ITEM], filters=top(1, end="bottom", direction="ASC")),
    "top in context": sheet("top in context", [ITEM], filters=top(1).replace("<filter ", "<filter context='true' ")),
    "missing cell": sheet("missing cell", [ITEM], [YEAR], moving(-1, 0)),
    "missing month": sheet("missing month", [], [MONTH], moving(-1, 0)),
    "unique with ties": sheet("unique with ties", [ITEM], calc=calc("Rank", "Columns", rank_options="Unique,Descending")),
    "percentile": sheet("percentile", [ITEM], calc=calc("PctRank", "Columns", rank_options="Competition,Descending")),
    "from first": sheet("from first", [ITEM], [YEAR], calc("Difference", inside=BACK, diff_options="Fixed"), FOUR),
    "odd": sheet("odd", [ITEM], calc=TYPED.format("Columns"), column="odd"),
}
REFUSED = list(SHEETS)[22:]


def book(folder: Path, formulas: dict = FORMULAS, sheets: dict = SHEETS) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.csv").write_text("Year,Date,Item,Sales\n" + "".join(f"{y},{d},{i},{'' if s is None else s}\n" for y, d, i, s in ROWS))
    cols = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(COLUMNS))
    records = "".join(f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name>"
                      f"<parent-name>[t.csv]</parent-name><local-type>{t}</local-type></metadata-record>" for n, t in COLUMNS)
    kinds = {"s~": "string", "b~": "boolean"}  # what a formula gives, written before it
    typed = "".join(f"<column name='[{n}]' caption='{n}' datatype={kinds.get(f[:2], 'real')!r} role='measure'>"
                    f"<calculation class='tableau' formula={quoteattr(f.split('~', 1)[-1])}/></column>" for n, f in formulas.items())
    (folder / "w.twb").write_text(f"""<workbook version='18.1'><datasources>
<datasource name='Parameters'><column name='[N]' caption='How many' datatype='integer' param-domain-type='list' value='1'>
<members><member value='1'/><member value='2'/><member value='4'/></members></column></datasource>
<datasource name='d' caption='D'><connection class='federated'><named-connections><named-connection name='c'>
<connection class='textscan' directory='.' filename='t.csv'/></named-connection></named-connections>
<relation connection='c' name='t.csv' table='[t#csv]' type='table'><columns header='yes' locale='en_US' separator=','>{cols}</columns></relation>
<metadata-records>{records}</metadata-records></connection>{typed}</datasource></datasources>
<worksheets>{''.join(sheets.values())}</worksheets></workbook>""")
    return folder / "w.twb"


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("top")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def numbers(done, name, drop="Sales"):
    """{(item, year): number}, leaving out the plain total shown beside it."""
    head, *rows = csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8"))
    dims = [i for i, h in enumerate(head) if h == "Item"] + [i for i, h in enumerate(head) if h in ("Year", "Month of Date")]
    value = next(i for i, h in enumerate(head) if i not in dims and h != drop)
    return {tuple(r[i][:7] for i in dims): None if r[value] == "\\N" else round(float(r[value]), 6) for r in rows}


def test_top_n_ignores_the_other_filters(done):
    assert numbers(done, "top 2", "") == {("a",): 60, ("b",): 50}
    assert numbers(done, "top 2 in 2020", "") == {("a",): 10, ("b",): 30}  # d is larger in 2020


def test_difference_along_names(done):
    r = numbers(done, "along text")
    assert [r[i, "2020"] for i in "abcd"] == [None, 20, -20, 30] and [r[i, "2022"] for i in "abcd"] == [None, -15, 5, -20]


def test_bottom_n(done):
    assert numbers(done, "bottom 1", "") == {("e",): 5} == numbers(done, "bottom 1 in 2020", "")
    assert numbers(done, "bottom by parameter", "") == {("e",): 5}


def test_top_n_after_a_context_filter(done):
    # In 2020: a 10, b 30, c 10, d 40, e 5. In 2021, among a, b and c: 20, 5, 10.
    assert numbers(done, "top after context", "") == {("b",): 30, ("d",): 40}
    assert numbers(done, "top after two", "") == {("a", "2021"): 20}
    assert numbers(done, "bottom after context", "") == {("e",): 5}


def test_top_n_follows_its_parameter(done):
    assert numbers(done, "top by parameter", "") == {("a",): 60}
    cases = {x["case"]: x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == "top by parameter"}
    assert set(cases) == {"", "How many = 2", "How many = 4"}


def test_ranks(done):
    assert numbers(done, "rank") == {("a",): 1, ("b",): 2, ("c",): 3, ("d",): 3, ("e",): 5}
    assert numbers(done, "typed rank") == {("a",): 1, ("b",): 2, ("c",): 3, ("d",): 3, ("e",): 4}
    r = numbers(done, "rank in year")
    assert [r[(i, "2020")] for i in "abcde"] == [3, 4, 3, 5, 1] and r[("e", "2022")] is None


def test_moving_calculations(done):
    r = numbers(done, "average")
    assert [r[("b", y)] for y in ("2020", "2021", "2022")] == [30, 17.5, 10] and r == numbers(done, "typed avg")
    assert [numbers(done, "full average")[("b", y)] for y in ("2020", "2021", "2022")] == [None, 17.5, 10]
    assert numbers(done, "centred sum") == {("2020",): 130, ("2021",): 195, ("2022",): 100}
    assert numbers(done, "typed run")[("a", "2022")] == 60
    assert numbers(done, "months") == {("2020-01",): 40, ("2020-02",): 32.5, ("2020-03",): 35}


def test_level_of_detail_results_count_once(done):
    # The totals of all years by item, averaged over the items sold in each year. Item e has no 2021.
    assert numbers(done, "per item") == {("2020",): 39, ("2021",): 47.5, ("2022",): 39}


def test_differences(done):
    r = numbers(done, "difference")
    assert [r[("a", y)] for y in ("2020", "2021", "2022")] == [None, 10, 10] and r[("d", "2021")] == -40
    assert numbers(done, "growth") == {("2020",): None, ("2021",): round(-60 / 95, 6), ("2022",): round(30 / 35, 6)}


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_sheets_are_refused(done, name):
    assert done[1][name]["status"] == "manual"


def test_everything_else_converts(done):
    assert [n for n in SHEETS if n not in REFUSED and done[1][n]["status"] == "manual"] == []
