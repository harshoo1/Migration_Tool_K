"""Weeks that start on Sunday or Monday. Expected values are read off a calendar.

1 January 2022 was a Saturday. It is alone in week 1 if weeks start on Sunday, and shares it with the 2nd if on Monday.
"""

import csv
import json
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from migrator.pipeline import run

ROWS = [("2022-01-01", 1), ("2022-01-02", 2), ("2022-01-08", 4), ("2022-01-09", 8), ("2022-12-31", 16)]
FORMULAS = {"typed week": ("integer", "DATEPART('week', [Date], 'monday')"),
            "typed start": ("datetime", "DATETRUNC('week', [Date], 'monday')"),
            "tuesday": ("integer", "DATEPART('week', [Date], 'tuesday')"),
            "apart": ("integer", "DATEDIFF('week', #2022-01-01#, [Date])")}
JANUARY = "<filter class='quantitative' column='[{0}].[none:Date:qk]' included-values='in-range'><max>#2022-01-31#</max></filter>"
MOVING = "<table-calc aggregation='Avg' from='-1' ordering-type='Rows' to='0' type='WindowTotal' window-options='IncludeCurrent'/>"


def sheet(name, ds, col, calc="", filters=""):
    shown = "tc" if calc else "sum:Sales:qk"
    more = "".join(f"<column-instance column='[{n}]' derivation='None' name='[none:{n}:ok]' type='ordinal'/>" for n in FORMULAS)
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='{ds}'/></datasources>
<datasource-dependencies datasource='{ds}'>
<column-instance column='[Date]' derivation='Week' name='[wk:Date:ok]' type='ordinal'/>
<column-instance column='[Date]' derivation='Week-Trunc' name='[twk:Date:ok]' type='ordinal'/>
<column-instance column='[Date]' derivation='None' name='[none:Date:qk]' type='quantitative'/>{more}
<column-instance column='[Sales]' derivation='Sum' name='[sum:Sales:qk]' type='quantitative'/>
<column-instance column='[Sales]' derivation='Sum' name='[tc]' type='quantitative'>{calc}</column-instance>
</datasource-dependencies>{filters.format(ds)}</view><panes><pane><mark class='Text'/><encodings><text column='[{ds}].[{shown}]'/></encodings></pane></panes>
<rows></rows><cols>[{ds}].[{col}]</cols></table></worksheet>"""


SHEETS = {
    "week, not said": sheet("week, not said", "d", "wk:Date:ok"),
    "start, not said": sheet("start, not said", "d", "twk:Date:ok"),
    "week from Monday": sheet("week from Monday", "m", "wk:Date:ok"),
    "start on Monday": sheet("start on Monday", "m", "twk:Date:ok"),
    "typed week": sheet("typed week", "d", "none:typed week:ok"),
    "typed start": sheet("typed start", "d", "none:typed start:ok"),
    "apart": sheet("apart", "d", "none:apart:ok"),
    "moving": sheet("moving", "d", "wk:Date:ok", MOVING, JANUARY),
    "moving by start": sheet("moving by start", "m", "twk:Date:ok", MOVING, JANUARY),
    # Refused, because the result would be a guess:
    "moving with a gap": sheet("moving with a gap", "d", "wk:Date:ok", MOVING),
    "tuesday": sheet("tuesday", "d", "none:tuesday:ok"),
    "apart from Monday": sheet("apart from Monday", "m", "none:apart:ok"),
}
REFUSED = list(SHEETS)[9:]


def source(name, extra=""):
    typed = "".join(f"<column name='[{n}]' caption='{n}' datatype='{t}' role='dimension'><calculation class='tableau' formula={quoteattr(f)}/></column>"
                    for n, (t, f) in FORMULAS.items())
    return f"""<datasource name='{name}' caption='{name.upper()}'><connection class='federated'><named-connections><named-connection name='c'>
<connection class='textscan' directory='.' filename='t.csv'/></named-connection></named-connections>
<relation connection='c' name='t.csv' table='[t#csv]' type='table'><columns header='yes' locale='en_US' separator=','>
<column name='Date' datatype='date' ordinal='0'/><column name='Sales' datatype='integer' ordinal='1'/></columns></relation>
<metadata-records><metadata-record class='column'><remote-name>Date</remote-name><local-name>[Date]</local-name><parent-name>[t.csv]</parent-name><local-type>date</local-type></metadata-record>
<metadata-record class='column'><remote-name>Sales</remote-name><local-name>[Sales]</local-name><parent-name>[t.csv]</parent-name><local-type>integer</local-type></metadata-record>
</metadata-records></connection>{typed}{extra}</datasource>"""


def book(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.csv").write_text("Date,Sales\n" + "".join(f"{d},{s}\n" for d, s in ROWS))
    (folder / "w.twb").write_text(f"<workbook version='18.1'><datasources>{source('d')}{source('m', chr(60) + 'date-options start-of-week=' + quoteattr('monday') + '/>')}</datasources>"
                                  f"<worksheets>{''.join(SHEETS.values())}</worksheets></workbook>")
    return folder / "w.twb"


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("weeks")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name):
    assert done[1][name]["status"] != "manual", done[1][name]
    file = next(x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name)
    _, *found = csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8"))
    return {r[0][:10]: float(r[1]) for r in found}


def test_week_numbers(done):
    assert rows(done, "week, not said") == {"1": 1, "2": 6, "3": 8, "53": 16}
    assert rows(done, "week from Monday") == rows(done, "typed week") == {"1": 3, "2": 12, "53": 16}


def test_first_day_of_the_week(done):
    assert rows(done, "start, not said") == {"2021-12-26": 1, "2022-01-02": 6, "2022-01-09": 8, "2022-12-25": 16}
    assert rows(done, "start on Monday") == rows(done, "typed start") == {"2021-12-27": 3, "2022-01-03": 12, "2022-12-26": 16}


def test_moving_along_weeks(done):
    assert rows(done, "moving") == {"1": 1, "2": 3.5, "3": 7}
    assert rows(done, "moving by start") == {"2021-12-27": 3, "2022-01-03": 7.5}


def test_an_assumed_first_day_is_said(done):
    assert done[1]["week, not said"]["status"] == done[1]["moving"]["status"] == "check"
    assert done[1]["week from Monday"]["status"] == "converted"


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_weeks_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
