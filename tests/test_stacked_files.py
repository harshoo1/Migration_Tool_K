"""Unions, merged fields, pivots, and a database query behind an extract. Expected values are worked out by hand."""

import csv
import json
from pathlib import Path

import openpyxl
import pytest
from tableauhyperapi import Connection, CreateMode, HyperProcess, Inserter, NULLABLE, SqlType, TableDefinition, TableName, Telemetry

from migrator import files
from migrator.pipeline import run

TEXT = "<columns character-set='UTF-8' header='yes' locale='en_US' separator=','>"
# May and June differ in the case of "region", in a column only June has, and in the name of the customer's column.
MAY = "Region,Sales,Code,Customer\nNorth,10,A1,Ann\nSouth,20,A2,Bob\nSouth,,A2,\n"
JUNE = "region,Sales,Code,Cust,Returns\nNorth,1.5,7,Ann,1\nWest,2.5,8,Cid,2\n"
WIDE = "Shop,Q1,Q2 \nx,1,10\ny,2,\n"  # the last heading ends with a space


def table(name, columns, conn="c", ref=None, head=TEXT):
    cols = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(columns))
    return f"<relation connection='{conn}' name='{name}' table='{ref or '[' + name.replace('.', '#') + ']'}' type='table'>{head}{cols}</columns></relation>"


def union(name, columns, *tables, head=TEXT):
    cols = "".join(f"<column name='{n}' datatype='{t}'/>" for n, t in columns)
    return f"<relation all='true' name='{name}' type='union'>{head}{cols}</columns>{''.join(tables)}</relation>"


def merged(new, first, second, inner):
    return f"""<relation type='project'><columns><column caption='{first}' hidden='true' name='[U].[{first}]'/><column caption='{second}' hidden='true' name='[U].[{second}]'/>
<column name='[Project].[{new}]' project-type='coalesce'/></columns><bindings>
<binding expression='IF NOT ISNULL([U].[{first}]) THEN [U].[{first}]&#10;ELSEIF NOT ISNULL([U].[{second}]) THEN [U].[{second}]&#10;ELSE NULL&#10;END' name='[Project].[{new}]'/>
</bindings>{inner}</relation>"""


def pivot(columns, labels, inner):
    tags = "".join(f"<value name='[{x}]'/>" for x in labels)
    fields = "".join(f"<field name='{x}'/>" for x in columns)
    return f"""<relation name='Pivot' type='pivot'><columns><column datatype='string' name='Pivot Field Names'/><column datatype='real' name='Pivot Field Values'/></columns>
<tag name='Pivot Field Names'>{tags}</tag><groups><group name='Pivot Field Values'>{fields}</group></groups>{inner}</relation>"""


MAY_T = table("may.csv", [("Region", "string"), ("Sales", "integer"), ("Code", "string"), ("Customer", "string")])
JUNE_T = table("june.csv", [("region", "string"), ("Sales", "real"), ("Code", "integer"), ("Cust", "string"), ("Returns", "integer")])
BOTH = [("Region", "string"), ("Sales", "real"), ("Code", "string"), ("Customer", "string"), ("Cust", "string"), ("Returns", "integer"), ("Table Name", "string"), ("Path", "string")]
STACK = merged("Customer & Cust".replace("&", "&amp;"), "Customer", "Cust", union("U", BOTH, MAY_T, JUNE_T))
EXCEL = "<columns header='yes' gridOrigin='A1:B3:no:A1:B3:0'>"
SHEET = [("Region", "string"), ("Sales", "integer")]
SHOPS = table("shops.csv", [("Shop", "string"), ("Q1", "integer"), ("Q2 ", "integer")])
FILE = "<connection class='textscan' directory='C:/data' filename='may.csv'/>"  # one connection for the folder, named after one file
SQL = "<relation connection='c' name='Custom SQL Query' type='text'>SELECT 1</relation>"

# name -> connection, relation, fields as (parent, name, type), extract
SOURCES = {
    "text": (FILE, STACK, [("U", "Region", "string"), ("U", "Sales", "real"), ("U", "Code", "string"), ("U", "Returns", "integer"),
                           ("U", "Table Name", "string"), ("U", "Path", "string"), ("Project", "Customer &amp; Cust", "string")], ""),
    "excel": ("<connection class='excel-direct' cleaning='no' filename='C:/data/book.xlsx'/>",
              union("E", [*SHEET, ("Sheet", "string"), ("Table Name", "string")], table("One", SHEET, ref="[One$]", head=EXCEL),
                    table("Two", SHEET, ref="[&apos;Week 2$&apos;]", head=EXCEL), head="<columns header='yes'>"),
              [("E", "Region", "string"), ("E", "Sales", "integer"), ("E", "Sheet", "string"), ("E", "Table Name", "string")], ""),
    "pivot": (FILE, pivot(["[shops.csv].[Q1]", "[shops.csv].[Q2 ]"], ["Q1", "Q2"], SHOPS),
              [("shops.csv", "Shop", "string"), ("Pivot", "Pivot Field Names", "string"), ("Pivot", "Pivot Field Values", "real")], ""),
    "database": ("<connection class='sqlserver' dbname='Shop' server='db.example'/>", SQL,
                 [("Custom SQL Query", "Region", "string"), ("Custom SQL Query", "Sales", "integer")], "sales.hyper"),
    "live query": ("<connection class='sqlserver' dbname='Shop' server='db.example'/>", SQL, [("Custom SQL Query", "Region", "string"), ("Custom SQL Query", "Sales", "integer")], ""),
    "pattern": (FILE, "<relation all='true' connection='c' name='m+' path='' type='batch-union'/>", [("m+", "Region", "string"), ("m+", "Sales", "integer")], ""),
}
# name -> source, category, value
SHEETS = {
    "by region": ("text", "Region", "Sales"), "by file": ("text", "Table Name", "Sales"), "by code": ("text", "Code", "Sales"),
    "by customer": ("text", "Customer &amp; Cust", "Sales"), "returns": ("text", "Region", "Returns"),
    "by sheet": ("excel", "Sheet", "Sales"), "excel regions": ("excel", "Region", "Sales"),
    "quarters": ("pivot", "Pivot Field Names", "Pivot Field Values"), "shops": ("pivot", "Shop", "Pivot Field Values"),
    "from a query": ("database", "Region", "Sales"),
    # Refused, because the values are not known:
    "by path": ("text", "Path", "Sales"), "by table": ("excel", "Table Name", "Sales"),
    "no extract": ("live query", "Region", "Sales"), "wildcard": ("pattern", "Region", "Sales"),
}
REFUSED = list(SHEETS)[10:]


def source(name, connection, relation, fields, extract):
    def records(parent=None):
        return "<metadata-records>" + "".join(
            f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name><parent-name>[{parent or p}]</parent-name>"
            f"<local-type>{t}</local-type></metadata-record>" for p, n, t in fields) + "</metadata-records>"
    stored = extract and f"<extract enabled='true'><connection class='hyper' dbname='{extract}'>{records('Extract')}</connection></extract>"
    return (f"<datasource name='{name}' caption='{name}'><connection class='federated'><named-connections><named-connection name='c'>{connection}"
            f"</named-connection></named-connections>{relation}{records()}</connection>{stored}</datasource>")


def sheet(name, ds, category, value):
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='{ds}'/></datasources>
<datasource-dependencies datasource='{ds}'><column-instance column='[{category}]' derivation='None' name='[c]' type='nominal'/>
<column-instance column='[{value}]' derivation='Sum' name='[v]' type='quantitative'/></datasource-dependencies></view>
<panes><pane><mark class='Automatic'/><encodings><text column='[{ds}].[v]'/></encodings></pane></panes>
<rows>[{ds}].[c]</rows><cols></cols></table></worksheet>"""


def book(folder: Path, sources=SOURCES, sheets=SHEETS) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in (("may.csv", MAY), ("june.csv", JUNE), ("shops.csv", WIDE)):
        (folder / name).write_text(text)
    wb = openpyxl.Workbook()
    wb.active.title = "One"
    for ws, rows in ((wb.active, [("North", 1), ("South", 2)]), (wb.create_sheet("Week 2"), [("North", 4), ("North", 8)])):
        for r in (("Region", "Sales"), *rows):
            ws.append(r)
    wb.save(folder / "book.xlsx")
    shape = TableDefinition(TableName("Extract", "Extract"), [TableDefinition.Column("Region", SqlType.text(), NULLABLE), TableDefinition.Column("Sales", SqlType.big_int(), NULLABLE)])
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU) as hyper, Connection(hyper.endpoint, str(folder / "sales.hyper"), CreateMode.CREATE_AND_REPLACE) as conn:
        conn.catalog.create_schema("Extract")
        conn.catalog.create_table(shape)
        with Inserter(conn, shape) as ins:
            ins.add_rows([("North", 3), ("North", 4), ("South", 5)])
            ins.execute()
    (folder / "w.twb").write_text(f"<workbook version='18.1'><datasources>{''.join(source(n, *s) for n, s in sources.items())}</datasources>"
                                  f"<worksheets>{''.join(sheet(n, *s) for n, s in sheets.items())}</worksheets></workbook>")
    return folder / "w.twb"


def convert(path: Path):
    r = run(str(path), str(path.parent / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    report = json.loads((out / "migration_report.json").read_text())
    return out, {s["sheet"]: s for s in report["sheet_details"]}, json.dumps(report)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    return convert(book(tmp_path_factory.mktemp("stacked")))


@pytest.mark.parametrize("name, expected", [
    ("by region", {"North": 11.5, "South": 20, "West": 2.5}),  # "region" of June is the same column
    ("by file", {"may.csv": 30, "june.csv": 4}),  # both read through one connection
    ("by code", {"A1": 10, "A2": 20, "7": 1.5, "8": 2.5}),  # numbers in June, text in May
    ("by customer", {"Ann": 11.5, "Bob": 20, "Cid": 2.5, "\\N": None}),
    ("returns", {"North": 1, "South": None, "West": 2}),  # May has no such column
    ("by sheet", {"One": 3, "Week 2": 12}),
    ("excel regions", {"North": 13, "South": 2}),
    ("quarters", {"Q1": 3, "Q2": 10}),  # named by the label, without the space of the file
    ("shops", {"x": 11, "y": 2}),
    ("from a query", {"North": 7, "South": 5}),
])
def test_numbers(done, name, expected):
    assert done[1][name]["status"] == "converted", done[1][name]
    _, *rows = csv.reader(open(done[0] / "checks" / f"{name}.expected.csv", encoding="utf-8"))
    assert {k: None if v == "\\N" else float(v) for k, v in rows} == expected


@pytest.mark.parametrize("name", REFUSED)
def test_refused(done, name):
    assert done[1][name]["status"] == "manual"


def test_the_way_out_is_named(done):
    assert "it uses a custom SQL query and has no extract. In Tableau, create an extract" in done[2]
    assert "a wildcard union) and has no extract" in done[2]


def test_a_pivot_keeps_a_row_for_an_empty_value(done):
    totals = {t["table"]: t["rows"] for t in json.loads((done[0] / "checks" / "_data_totals.json").read_text())}
    assert totals["pivot"] == 4 and totals["text"] == 5


ONE = {"by region": SHEETS["by region"]}


def changed(tmp_path, old, new, may=None):
    c, relation, fields, e = SOURCES["text"]
    assert old in relation
    path = book(tmp_path, {"text": (c, relation.replace(old, new), fields, e)}, ONE)
    if may:
        (tmp_path / "june.csv").write_text(may)
    out = convert(path)
    assert out[1]["by region"]["status"] == "manual"
    return out[2]


def test_numbers_with_leading_zeros_are_not_guessed(tmp_path):
    assert "written in an unusual way" in changed(tmp_path, "all='true'", "all='true' ", JUNE.replace(",7,", ",007,"))


def test_a_union_that_drops_repeated_rows_is_refused(tmp_path):
    assert "in a way this tool does not know" in changed(tmp_path, "all='true'", "all='false'")


def test_a_column_nobody_mentions_is_refused(tmp_path):
    assert "where column 'Returns' goes" in changed(tmp_path, "<column name='Returns' datatype='integer'/>", "")


def test_another_merge_formula_is_refused(tmp_path):
    assert "merged by a formula" in changed(tmp_path, "THEN [U].[Customer]", "THEN [U].[Cust]")


def test_a_join_that_does_not_fit_stops_only_its_source(tmp_path):
    join = f"<relation join='inner' type='join'><clause type='join'><expression op='='><expression op='[may.csv].[Region]'/><expression op='[shops.csv].[Q1]'/></expression></clause>{MAY_T}{SHOPS}</relation>"
    bad = (FILE, join, [("may.csv", "Region", "string"), ("may.csv", "Sales", "integer")], "")
    out = convert(book(tmp_path, {"text": bad, "pivot": SOURCES["pivot"]}, {**ONE, "shops": SHEETS["shops"]}))
    assert "could not be combined" in out[2] and out[1]["shops"]["status"] == "converted"


def test_file_behind_a_table():
    assert files.file_name("[june#csv]", "may.csv") == "june.csv"
    assert files.file_name("[a#b#csv]", "a#b.csv") == "a#b.csv" and files.file_name("", "may.csv") == "may.csv"
