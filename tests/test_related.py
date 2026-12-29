"""Data sources with several related tables, read from CSV and Excel files.

Expected values are worked out by hand from the few rows below.
"""

import csv
import json
import re
from pathlib import Path

import pytest

from migrator import files, links, workbook
from migrator.pipeline import run

ORDERS = "Order,Region,Sales\nA,North,10\nB,South,20\nC,,5\n"
LINES = "Order,Item,Qty\nA,pen,1\nA,ink,2\nB,pen,4\n"


def rel(name):
    cols = {"orders": [("Order", "string"), ("Region", "string"), ("Sales", "integer")],
            "lines": [("Order", "string"), ("Item", "string"), ("Qty", "integer")]}[name]
    body = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(cols))
    return (f"<relation connection='{name}' name='{name}.csv' table='[{name}#csv]' type='table'>"
            f"<columns header='yes' locale='en_US' separator=',' character-set='UTF-8'>{body}</columns></relation>")


def record(local, remote, table, kind):
    return (f"<metadata-record class='column'><remote-name>{remote}</remote-name><local-name>[{local}]</local-name>"
            f"<parent-name>[{table}.csv]</parent-name><local-type>{kind}</local-type>"
            f"<_.fcp.X.true...object-id>[{table}_1]</_.fcp.X.true...object-id></metadata-record>")


RECORDS = "".join(record(*r) for r in [
    ("Order", "Order", "orders", "string"), ("Region", "Region", "orders", "string"), ("Sales", "Sales", "orders", "integer"),
    ("Order (lines)", "Order", "lines", "string"), ("Item", "Item", "lines", "string"), ("Qty", "Qty", "lines", "integer")])


def instance(name):
    kind, col, _ = name.split(":")
    how = {"sum": "Sum", "none": "None", "usr": "User"}[kind]
    return f"<column-instance column='[{col}]' derivation='{how}' name='[{name}]' type='{'nominal' if how == 'None' else 'quantitative'}'/>"


def sheet(name, rows, text=(), filters=""):
    fields = "".join(instance(f) for f in [*rows, *text])
    shelf = " / ".join(f"[d].[{r}]" for r in rows)
    marks = "".join(f"<text column='[d].[{t}]'/>" for t in text)
    return (f"<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources>"
            f"<datasource-dependencies datasource='d'>{fields}<column-instance column='[Item]' derivation='None' name='[none:Item:nk]' type='nominal'/>"
            f"<column-instance column='[__tableau_internal_object_id__].[lines_1]' derivation='Count' name='[__tableau_internal_object_id__].[cnt:lines_1:qk]' type='quantitative'/>"
            f"</datasource-dependencies>{filters}</view><panes><pane><mark class='Automatic'/><encodings>{marks}</encodings></pane></panes>"
            f"<rows>{shelf}</rows><cols/></table></worksheet>")


def book(folder: Path, orders=ORDERS, lines=LINES) -> Path:
    (folder / "orders.csv").write_text(orders)
    (folder / "lines.csv").write_text(lines)
    named = "".join(f"<named-connection name='{n}'><connection class='textscan' directory='C:/data' filename='{n}.csv'/></named-connection>"
                    for n in ("orders", "lines"))
    objects = "".join(f"<object caption='{n}' id='{n}_1'><properties context=''>{rel(n)}</properties></object>" for n in ("orders", "lines"))
    pens = ("<filter class='categorical' column='[d].[none:Item:nk]'><groupfilter function='member' "
            "level='[none:Item:nk]' member='&quot;pen&quot;'/></filter>")
    sheets = (sheet("by region", ["none:Region:nk"], ["sum:Sales:qk", "sum:Qty:qk"])
              + sheet("ratio", ["none:Region:nk"], ["usr:ratio:qk"])
              + sheet("by item", ["none:Item:nk"], ["sum:Sales:qk"])
              + sheet("pens", ["none:Region:nk"], ["sum:Sales:qk"], pens)
              + sheet("lists", ["none:Region:nk", "none:Item:nk"])
              + sheet("count", ["none:Region:nk"], ["sum:Sales:qk"]).replace(
                  "<text column='[d].[sum:Sales:qk]'/>", "<text column='[d].[__tableau_internal_object_id__].[cnt:lines_1:qk]'/>"))
    twb = folder / "w.twb"
    twb.write_text(f"""<workbook version='18.1'><datasources><datasource name='d' caption='D'>
<connection class='federated'><named-connections>{named}</named-connections><metadata-records>{RECORDS}</metadata-records></connection>
<column name='[Sales]' datatype='integer' role='measure'/><column name='[Qty]' datatype='integer' role='measure'/>
<column name='[ratio]' caption='Ratio' datatype='real' role='measure'><calculation class='tableau' formula='SUM([Sales])/SUM([Qty])'/></column>
<column name='[mixed]' caption='Mixed' datatype='integer' role='measure'><calculation class='tableau' formula='[Sales]*[Qty]'/></column>
<_.fcp.X.true...object-graph><objects>{objects}</objects><relationships><relationship>
<expression op='='><expression op='[Order]'/><expression op='[Order (lines)]'/></expression>
<first-end-point object-id='orders_1'/><second-end-point object-id='lines_1'/></relationship></relationships></_.fcp.X.true...object-graph>
</datasource></datasources><worksheets>{sheets}</worksheets></workbook>""")
    return twb


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("related")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    return Path(r["folder"]), r


def numbers(folder, name):
    return list(csv.reader(open(folder / "checks" / f"{name}.expected.csv", encoding="utf-8")))[1:]


def report(folder):
    return json.loads((folder / "migration_report.json").read_text())


def test_measures_are_never_counted_twice(done):
    # Order A has two lines, and its sales of 10 count once. Order C has no lines.
    assert sorted(numbers(done[0], "by region")) == [["North", "10", "3"], ["South", "20", "4"], ["\\N", "5", "\\N"]]
    assert sorted(numbers(done[0], "pens")) == [["North", "10"], ["South", "20"]]
    assert sorted(numbers(done[0], "count")) == [["North", "2"], ["South", "1"]]


def test_fields_from_two_tables_list_only_matches(done):
    assert sorted(numbers(done[0], "lists")) == [["North", "ink"], ["North", "pen"], ["South", "pen"]]


def test_sheet_that_would_lose_rows_is_refused(done):
    # Tableau shows order C under Null; Power BI cannot, because an item is on the many side.
    s = {x["sheet"]: x for x in report(done[0])["sheet_details"]}
    assert s["by item"]["status"] == "manual" and "no match" in " ".join(s["by item"]["notes"])
    assert s["by region"]["status"] == s["pens"]["status"] == s["lists"]["status"] == "converted"


def test_formulas_across_tables(done):
    f = {x["name"]: x for x in report(done[0])["formula_details"]}
    assert "'orders'[Sales]" in f["Ratio"]["dax"] and "'lines'[Qty]" in f["Ratio"]["dax"]
    assert f["Mixed"]["status"] == "manual"


def test_relationship_is_written_and_data_totals_match(done):
    folder, r = done
    model = json.loads(next(folder.glob("*.SemanticModel/model.bim")).read_text())["model"]
    k, = model["relationships"]
    assert (k["fromTable"], k["toTable"], k["crossFilteringBehavior"]) == ("lines", "orders", "bothDirections")
    assert (r["tables"], r["tables_match"], r["file_problems"]) == (2, 2, 0)


def test_columns_without_a_table_id_belong_to_their_parent(tmp_path):
    # Some workbooks name the table only in parent-name, once the data is an extract.
    twb = book(tmp_path)
    text = re.sub(r"<parent-name>\[(\w+)\.csv\]</parent-name>(.*?)<_\.fcp\.X\.true\.\.\.object-id>.*?</_\.fcp\.X\.true\.\.\.object-id>",
                  r"<parent-name>[\1_1]</parent-name>\2", twb.read_text())
    assert "...object-id>[" not in text
    twb.write_text(text)
    ds, = workbook.read(twb, tmp_path, "book").datasources.values()
    assert {n: ds.columns[n].table for n in ("Sales", "Order", "Order (lines)", "Qty")} == {
        "Sales": "orders_1", "Order": "orders_1", "Order (lines)": "lines_1", "Qty": "lines_1"}


def test_empty_keys_never_match(tmp_path):
    b = book(tmp_path, ORDERS + ",West,7\n", LINES + ",cap,9\n")
    folder = Path(run(str(b), str(tmp_path / "out"), lambda **_: None, False)[0]["folder"])
    got = sorted(numbers(folder, "by region"))
    assert ["West", "7", "\\N"] in got and ["\\N", "5", "9"] in got


def test_keys_that_differ_only_by_case_are_refused(tmp_path):
    b = book(tmp_path, ORDERS + "a,West,7\n")
    r = run(str(b), str(tmp_path / "out"), lambda **_: None, False)[0]
    assert r["sheets_manual"] == r["sheets"]


@pytest.mark.parametrize("change", ["missing", "renamed column", "not numbers"])
def test_changed_files_are_reported(tmp_path, change):
    b = book(tmp_path)
    if change == "missing":
        (tmp_path / "lines.csv").unlink()
    elif change == "renamed column":
        (tmp_path / "lines.csv").write_text(LINES.replace("Qty", "Amount"))
    else:
        (tmp_path / "lines.csv").write_text("Order,Item,Qty\nA,pen,x\n")
    r = run(str(b), str(tmp_path / "out"), lambda **_: None, False)[0]
    assert r["sheets_manual"] == r["sheets"] and "lines.csv" in (Path(r["folder"]) / "MIGRATION_REPORT.md").read_text()


def test_rows_without_a_match():
    k = links.Link("fact", "dim", "k", "k", False, True, 3, 2, "", "")
    assert links.keeps_rows([k], "fact", "dim")      # shown under blank
    assert not links.keeps_rows([k], "dim", "fact")  # lost
    k2 = links.Link("dim", "far", "k", "k", False, False, 0, 0, "", "")
    assert not links.keeps_rows([k, k2], "fact", "far")


def test_cells_are_read_strictly():
    c = files.convert
    assert c("1,234", "integer", []) == 1234 and c("1,23", "integer", []) is files.BAD
    assert c(12.0, "string", []) == "12" and c("", "string", []) is None
    assert str(c("4-Jul-2014", "date", [])) == "2014-07-04" and c("03/04/2020", "date", []) is files.BAD
    assert c("03/04/2020", "date", files.DATE_FORMS["en_US"]).month == 3


def test_excel_sheet_starting_away_from_the_corner(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "My Data"
    for r in ([], [None, "Name", "N"], [None, "x", 1]):
        wb.active.append(r)
    wb.save(tmp_path / "a.xlsx")
    title, rows = files.excel_rows(tmp_path / "a.xlsx", "['My Data$']", "B2:C3:no:A1:C3:0")
    assert title == "My Data" and list(rows) == [["Name", "N"], ["x", 1]]
