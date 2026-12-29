"""DATEPARSE. Expected values are worked out by hand. Tableau's data engine puts a month without a year in 1900."""

import csv
import json
from pathlib import Path

import pytest

from migrator.pipeline import run

# Text, sales
ROWS = [("January", "2020-01-31", 1), ("sep", "2020-13-05", 2), ("May ", "2020-02-30", 4), ("Smarch", "2020-12-01", 8), ("", "", 16)]
FORMULAS = {
    "month": ("string", "DATENAME('month', DATEPARSE('MMMM', [Name]))"),
    "month before": ("string", "DATENAME('month', DATEADD('month', -1, DATEPARSE('MMMM', [Name])))"),
    "year": ("integer", "YEAR(DATEPARSE('MMMM', [Name]))"),
    "day": ("datetime", "DATEPARSE('yyyy-MM-dd', [Day])"),
    "six days before": ("datetime", "DATEPARSE('yyyy-MM-dd', [Day]) - 6"),
    "half a day later": ("datetime", "DATEPARSE('yyyy-MM-dd', [Day]) + 0.5"),
    "days since": ("real", "DATEPARSE('yyyy-MM-dd', [Day]) - DATEPARSE('yyyy-MM-dd', '2020-01-01')"),
    "with time": ("datetime", "DATEPARSE('yyyy-MM-dd HH:mm', [Day])"),
    "day and month name": ("datetime", "DATEPARSE('dd MMMM yyyy', [Day])"),
}
REFUSED = ["with time", "day and month name"]


def sheet(name):
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources><datasource-dependencies datasource='d'>
<column-instance column='[{name}]' derivation='None' name='[none:{name}:ok]' type='ordinal'/>
<column-instance column='[Sales]' derivation='Sum' name='[sum:Sales:qk]' type='quantitative'/></datasource-dependencies></view>
<panes><pane><mark class='Text'/><encodings><text column='[d].[sum:Sales:qk]'/></encodings></pane></panes>
<rows>[d].[none:{name}:ok]</rows><cols></cols></table></worksheet>"""


def book(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.csv").write_text("Name,Day,Sales\n" + "".join(f"{n},{d},{s}\n" for n, d, s in ROWS))
    types = {"Name": "string", "Day": "string", "Sales": "integer"}
    typed = "".join(f"<column name='[{n}]' caption='{n}' datatype='{t}' role='dimension'><calculation class='tableau' formula=\"{f}\"/></column>"
                    for n, (t, f) in FORMULAS.items())
    cols = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(types.items()))
    records = "".join(f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name>"
                      f"<parent-name>[t.csv]</parent-name><local-type>{t}</local-type></metadata-record>" for n, t in types.items())
    (folder / "w.twb").write_text(f"""<workbook version='18.1'><datasources><datasource name='d' caption='D'><connection class='federated'>
<named-connections><named-connection name='c'><connection class='textscan' directory='.' filename='t.csv'/></named-connection></named-connections>
<relation connection='c' name='t.csv' table='[t#csv]' type='table'><columns header='yes' locale='en_US' separator=','>{cols}</columns></relation>
<metadata-records>{records}</metadata-records></connection>{typed}</datasource></datasources>
<worksheets>{''.join(map(sheet, FORMULAS))}</worksheets></workbook>""")
    return folder / "w.twb"


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("parse")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


@pytest.mark.parametrize("name, expected", [
    ("month", {"January": 1, "September": 2, "May": 4, "": 24}),
    ("month before", {"December": 1, "August": 2, "April": 4, "": 24}),
    ("year", {"1900": 7, "": 24}),
    ("day", {"2020-01-31": 1, "2020-12-01": 8, "": 22}),  # there is no month 13 and no 30 February
    ("six days before", {"2020-01-25": 1, "2020-11-25": 8, "": 22}),
    ("half a day later", {"2020-01-31": 1, "2020-12-01": 8, "": 22}),
    ("days since", {"30.0": 1, "335.0": 8, "": 22}),
])
def test_dates_from_text(done, name, expected):
    assert done[1][name]["status"] != "manual", done[1][name]
    file = next(x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name)
    _, *found = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    assert {"" if r[0] == "\\N" else r[0][:10]: float(r[1]) for r in found} == expected


@pytest.mark.parametrize("name", REFUSED)
def test_other_formats_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
