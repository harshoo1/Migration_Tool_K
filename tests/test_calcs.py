"""Quick table calculations and bins. Expected values are worked out by hand."""

import csv
import json
from pathlib import Path

import pytest

from migrator.pipeline import run

ROWS = "Year,Kind,Age,Sales\n2020,a,3,10\n2020,b,7,30\n2021,a,12,20\n2022,a,14,30\n2022,b,,10\n"
COLUMNS = [("Year", "integer"), ("Kind", "string"), ("Age", "integer"), ("Sales", "integer")]
YEAR, KIND = "none:Year:ok", "none:Kind:nk"


def sheet(name, cols, rows, calc, marks="", mark="Bar"):
    """calc is the inside of the table calculation on SUM(Sales)."""
    def shelf(items):
        return " * ".join(f"[d].[{x}]" for x in items)
    text = "" if "[tc]" in "".join(rows + cols) or "[tc]" in marks else "<text column='[d].[tc]'/>"
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources>
<datasource-dependencies datasource='d'>
<column-instance column='[Year]' derivation='None' name='[{YEAR}]' type='ordinal'/>
<column-instance column='[Kind]' derivation='None' name='[{KIND}]' type='nominal'/>
<column-instance column='[bin]' derivation='None' name='[none:bin:ok]' type='ordinal'/>
<column-instance column='[Sales]' derivation='Sum' name='[sum:Sales:qk]' type='quantitative'/>
<column-instance column='[Sales]' derivation='Sum' name='[tc]' type='quantitative'>{calc}</column-instance>
</datasource-dependencies></view><panes><pane><mark class='{mark}'/><encodings>{text}{marks}</encodings></pane></panes>
<rows>{shelf(rows)}</rows><cols>{shelf(cols)}</cols></table></worksheet>"""


def pct(direction, inside=""):
    return f"<table-calc ordering-type='{direction}' type='PctTotal'>{inside}</table-calc>"


RUNNING = "<table-calc aggregation='Sum' ordering-type='{}' type='CumTotal'/>"
SHEETS = {
    "share across": sheet("share across", [YEAR], [KIND], pct("Rows")),
    "share down": sheet("share down", [YEAR], [KIND], pct("Columns")),
    "share all": sheet("share all", [YEAR], [KIND], pct("Table")),
    "share field": sheet("share field", [YEAR], [KIND], pct("Field", f"<order field='[d].[{KIND}]'/>")),
    "running": sheet("running", [YEAR], [KIND], RUNNING.format("Rows")),
    "pie": sheet("pie", [], [], pct("Rows"), f"<color column='[d].[{KIND}]'/><wedge-size column='[d].[sum:Sales:qk]'/>", "Pie"),
    "bins": sheet("bins", ["none:bin:ok"], [], pct("Rows"), "<text column='[d].[sum:Sales:qk]'/>"),
    "running text": sheet("running text", [YEAR], [KIND], RUNNING.format("Columns")),
    # Refused, because the result would be a guess:
    "difference": sheet("difference", [YEAR], [KIND], "<table-calc ordering-type='Rows' type='Difference'/>"),
    "in pane": sheet("in pane", [YEAR], [KIND], pct("Pane")),
    "two steps": sheet("two steps", [YEAR], [KIND], pct("Rows") * 2),
    "split by colour": sheet("split by colour", [YEAR], ["tc"], pct("Rows"), f"<color column='[d].[{KIND}]'/>", "Line"),
}
REFUSED = ["difference", "in pane", "two steps", "split by colour"]


def book(folder: Path) -> Path:
    (folder / "t.csv").write_text(ROWS)
    cols = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(COLUMNS))
    records = "".join(f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name>"
                      f"<parent-name>[t.csv]</parent-name><local-type>{t}</local-type></metadata-record>" for n, t in COLUMNS)
    (folder / "w.twb").write_text(f"""<workbook version='18.1'><datasources>
<datasource name='Parameters'><column name='[Size]' caption='Size' datatype='integer' param-domain-type='any' value='5'/></datasource>
<datasource name='d' caption='D'><connection class='federated'><named-connections><named-connection name='c'>
<connection class='textscan' directory='.' filename='t.csv'/></named-connection></named-connections>
<relation connection='c' name='t.csv' table='[t#csv]' type='table'><columns header='yes' locale='en_US' separator=','>{cols}</columns></relation>
<metadata-records>{records}</metadata-records></connection>
<column name='[bin]' caption='Age (bin)' datatype='integer' role='dimension'>
<calculation class='bin' formula='[Age]' peg='0' size-parameter='[Parameters].[Size]'/></column>
</datasource></datasources><worksheets>{''.join(SHEETS.values())}</worksheets></workbook>""")
    return folder / "w.twb"


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("calcs")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def numbers(done, name):
    """Sheet rows as {fields: number}, whatever the column order."""
    head, *rows = csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8"))
    dims = [i for i, h in enumerate(head) if h in ("Year", "Kind", "Age (bin)")]
    calc = next(i for i, h in enumerate(head) if h.startswith(("Percent", "Running")))
    return {tuple(r[i] for i in sorted(dims, key=lambda i: head[i], reverse=True)): round(float(r[calc]), 6) for r in rows}


def test_percent_of_total_directions(done):
    assert numbers(done, "share across") == {
        ("2020", "a"): round(10 / 60, 6), ("2021", "a"): round(20 / 60, 6), ("2022", "a"): .5, ("2020", "b"): .75, ("2022", "b"): .25}
    down = {("2020", "a"): .25, ("2020", "b"): .75, ("2021", "a"): 1, ("2022", "a"): .75, ("2022", "b"): .25}
    assert numbers(done, "share down") == down == numbers(done, "share field")
    assert numbers(done, "share all")[("2020", "b")] == .3


def test_running_total_restarts_for_each_row(done):
    assert numbers(done, "running") == {("2020", "a"): 10, ("2021", "a"): 30, ("2022", "a"): 60, ("2020", "b"): 30, ("2022", "b"): 40}


def test_running_total_along_names(done):
    assert numbers(done, "running text") == {("2020", "a"): 10, ("2020", "b"): 40, ("2021", "a"): 20, ("2022", "a"): 30, ("2022", "b"): 40}


def test_pie_share(done):
    assert done[1]["pie"]["type"] == "pieChart"
    assert numbers(done, "pie") == {("a",): .6, ("b",): .4}


def test_bins_sized_by_a_parameter_use_the_saved_size(done):
    assert {k[0][:2].rstrip("."): v for k, v in numbers(done, "bins").items()} == {"0": .1, "5": .3, "10": .5, "\\N": .1}
    assert done[1]["bins"]["status"] == "check" and "fixed at the saved size of 5" in " ".join(done[1]["bins"]["notes"])


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_calculations_are_refused(done, name):
    assert done[1][name]["status"] == "manual"


def test_dax_clears_only_the_fields_it_runs_along(done):
    model = json.loads(next(done[0].glob("*.SemanticModel/model.bim")).read_text())["model"]
    dax = ["".join(m["expression"]) for t in model["tables"] for m in t.get("measures", [])]
    assert any(d.count("ALLSELECTED") == 1 and "ALLSELECTED('D'[Year])" in d and "DIVIDE" in d for d in dax)
    assert any("'D'[Year] <= _last" in d for d in dax)
