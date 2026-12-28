"""Filters on the data source itself. Rows and expected values are small enough to check by hand."""

import csv
import json
from pathlib import Path

import pytest

from migrator.pipeline import run

ROWS = [("2020-12-31 23:59:59", "a", 1), ("2021-01-01 00:00:00", "a", 2), ("2022-06-15 12:00:00", "a", 4),
        ("2022-12-31 23:59:59", "b", 8), ("2023-01-01 00:00:00", "b", 16), ("", "b", 32), ("2021-06-01 00:00:00", "c", 64)]
COLUMNS = [("Date", "datetime"), ("Item", "string"), ("Sales", "integer")]


def member(level, *values):
    inner = "".join(f"<groupfilter function='member' level='[{level}]' member='{v}'/>" for v in values)
    return f"<filter class='categorical' column='[{level}]'><groupfilter function='union'>{inner}</groupfilter></filter>"


YEARS = ("<filter class='categorical' column='[yr:Date:ok]'>"
         "<groupfilter function='range' from='2021' to='2022' level='[yr:Date:ok]'/></filter>")


def sheet(name, rows):
    shelf = " / ".join(f"[d].[{r}]" for r in rows)
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources>
<datasource-dependencies datasource='d'>
<column-instance column='[Item]' derivation='None' name='[none:Item:nk]' type='nominal'/>
<column-instance column='[Date]' derivation='Year' name='[yr:Date:ok]' type='ordinal'/>
<column-instance column='[Sales]' derivation='Sum' name='[sum:Sales:qk]' type='quantitative'/>
</datasource-dependencies></view><panes><pane><mark class='Text'/><encodings><text column='[d].[sum:Sales:qk]'/></encodings></pane></panes>
<rows>{shelf}</rows><cols></cols></table></worksheet>"""


def book(folder: Path, filters: str = YEARS) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.csv").write_text("Date,Item,Sales\n" + "".join(f"{d},{i},{s}\n" for d, i, s in ROWS))
    cols = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(COLUMNS))
    records = "".join(f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name>"
                      f"<parent-name>[t.csv]</parent-name><local-type>{t}</local-type></metadata-record>" for n, t in COLUMNS)
    (folder / "w.twb").write_text(f"""<workbook version='18.1'><datasources>
<datasource name='d' caption='D'><connection class='federated'><named-connections><named-connection name='c'>
<connection class='textscan' directory='.' filename='t.csv'/></named-connection></named-connections>
<relation connection='c' name='t.csv' table='[t#csv]' type='table'><columns header='yes' locale='en_US' separator=','>{cols}</columns></relation>
<metadata-records>{records}</metadata-records></connection>{filters}</datasource></datasources>
<worksheets>{sheet('items', ['none:Item:nk'])}{sheet('years', ['yr:Date:ok', 'none:Item:nk'])}</worksheets></workbook>""")
    return folder / "w.twb"


def convert(folder: Path, filters: str):
    r = run(str(book(folder, filters)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def numbers(out: Path, name: str):
    return sorted(list(csv.reader(open(out / "checks" / f"{name}.expected.csv", encoding="utf-8")))[1:])


@pytest.mark.parametrize("filters, expected", [
    # Both ends of the range belong to it, and a row without a date does not.
    (YEARS, [["a", "6"], ["b", "8"], ["c", "64"]]),
    (member("yr:Date:ok", 2020, 2023), [["a", "1"], ["b", "16"]]),
    (member("mn:Date:ok", 6), [["a", "4"], ["c", "64"]]),
    (member("none:Item:nk", "&quot;b&quot;"), [["b", "56"]]),
    (member("Item", "&quot;b&quot;"), [["b", "56"]]),
    (YEARS + member("Item", "&quot;a&quot;"), [["a", "6"]]),
])
def test_only_the_rows_that_pass_are_kept(tmp_path, filters, expected):
    out, sheets = convert(tmp_path, filters)
    assert sheets["items"]["status"] == "converted", sheets["items"]
    assert numbers(out, "items") == expected


@pytest.mark.parametrize("extra", [member("wk:Date:ok", 3), member("sum:Sales:ok", 3), "<date-options fiscal-year-start='april'/>"])
def test_what_is_not_certain_is_refused(tmp_path, extra):
    _, sheets = convert(tmp_path, extra)
    assert {s["status"] for s in sheets.values()} == {"manual"}
