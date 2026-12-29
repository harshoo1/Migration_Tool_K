"""Relative date filters. Expected values are worked out by hand, or for filters around today by plain Python."""

import csv
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from migrator.pipeline import run

TODAY = date.today()
YEAR = TODAY.year
# Date, a day near today, a time, kind, sales. The fixed day of the filters is Wednesday 20 May 2015.
ROWS = [("2014-12-31", TODAY, "2015-05-31 23:30:00", "a", 1), ("2015-01-01", TODAY - timedelta(1), "2015-06-01 00:00:00", "a", 2),
        ("2015-03-31", date(YEAR - 1, 1, 1), "2015-04-30 23:59:59", "a", 4), ("2015-04-01", date(YEAR - 1, 12, 31), "2015-05-01 00:00:00", "a", 8),
        ("2015-05-20", date(YEAR, 1, 1), "2015-06-20 00:00:00", "a", 16), ("2015-05-17", date(YEAR - 2, 12, 31), "2015-06-20 00:00:00", "a", 32),
        ("2015-05-16", TODAY - timedelta(7), "2015-06-20 00:00:00", "a", 64), ("2015-06-15", TODAY - timedelta(500), "2015-06-20 00:00:00", "later", 128),
        ("", "", "", "a", 256)]
TYPES = {"Date": "date", "Near": "date", "Time": "datetime", "Kind": "string", "Sales": "integer"}
FIXED = "period-anchor='#2015-05-20 00:00:00#'"
ONLY_A = "<filter class='categorical' column='[d].[none:Kind:nk]'><groupfilter function='member' level='[none:Kind:nk]' member='&quot;a&quot;'/></filter>"


def relative(part, first, last, more=FIXED, column="Date", future="true", null="false"):
    return (f"<filter class='relative-date' column='[d].[none:{column}:qk]' first-period='{first}' last-period='{last}' "
            f"include-future='{future}' include-null='{null}' period-type='{part}' {more}/>")


SHEETS = {
    "two quarters": relative("quarter", -1, 0) + ONLY_A, "to date": relative("quarter", -1, 0, future="false") + ONLY_A,
    "last quarter": relative("quarter", -1, -1), "this week": relative("week", 0, 0) + ONLY_A, "last 2 weeks": relative("week", -2, -1),
    "with nulls": relative("year", 0, 0, null="true") + ONLY_A, "five days": relative("day", -4, 0), "next month": relative("month", 1, 1),
    "last month by time": relative("month", -1, -1, "period-anchor='#2015-06-15#'", "Time"),
    "today": relative("day", 0, 0, "", "Near"), "yesterday": relative("day", -1, -1, "", "Near"), "last year": relative("year", -1, -1, "", "Near"),
    "two years": relative("year", -1, 0, "", "Near"), "last 30 days": relative("day", -29, 0, "", "Near"),
    # Refused: a row of June would show or not, and the sources do not agree. An unknown setting is refused too.
    "later dates": relative("quarter", -1, 0), "later dates, to date": relative("quarter", -1, 0, future="false"),
    "unknown": relative("month", -1, -1, FIXED + " new-setting='1'"), "hours": relative("hour", -1, -1),
}
REFUSED = ["later dates", "later dates, to date", "unknown", "hours"]


def sheet(name, filters):
    fields = "".join(f"<column-instance column='[{c}]' derivation='None' name='[none:{c}:{k}]' type='{t}'/>" for c, k, t in
                     [("Kind", "nk", "nominal"), ("Date", "qk", "quantitative"), ("Near", "qk", "quantitative"), ("Time", "qk", "quantitative")])
    return f"""<worksheet name='{name}'><table><view><datasources><datasource name='d'/></datasources><datasource-dependencies datasource='d'>{fields}
<column-instance column='[Sales]' derivation='Sum' name='[sum:Sales:qk]' type='quantitative'/></datasource-dependencies>{filters}</view>
<panes><pane><mark class='Text'/><encodings><text column='[d].[sum:Sales:qk]'/></encodings></pane></panes>
<rows>[d].[none:Kind:nk]</rows><cols></cols></table></worksheet>"""


def book(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.csv").write_text(",".join(TYPES) + "\n" + "".join(",".join(map(str, r)) + "\n" for r in ROWS), encoding="utf-8")
    cols = "".join(f"<column name='{n}' datatype='{t}' ordinal='{i}'/>" for i, (n, t) in enumerate(TYPES.items()))
    records = "".join(f"<metadata-record class='column'><remote-name>{n}</remote-name><local-name>[{n}]</local-name>"
                      f"<parent-name>[t.csv]</parent-name><local-type>{t}</local-type></metadata-record>" for n, t in TYPES.items())
    (folder / "w.twb").write_text(f"""<workbook version='18.1'><datasources><datasource name='d' caption='D'><connection class='federated'>
<named-connections><named-connection name='c'><connection class='textscan' directory='.' filename='t.csv'/></named-connection></named-connections>
<relation connection='c' name='t.csv' table='[t#csv]' type='table'><columns header='yes' locale='en_US' separator=','>{cols}</columns></relation>
<metadata-records>{records}</metadata-records></connection><date-options start-of-week='sunday'/></datasource></datasources>
<worksheets>{''.join(sheet(n, f) for n, f in SHEETS.items())}</worksheets></workbook>""", encoding="utf-8")
    return folder / "w.twb"


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("relative")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def total(done, name) -> float:
    assert done[1][name]["status"] != "manual", done[1][name]
    file = next(x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if x["sheet"] == name)
    return sum(float(r[-1]) for r in list(csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8")))[1:])


@pytest.mark.parametrize("name, expected", [
    ("two quarters", 126), ("to date", 126), ("last quarter", 6), ("this week", 48), ("last 2 weeks", 64),
    ("with nulls", 126 + 256), ("five days", 112), ("next month", 128), ("last month by time", 9),
])
def test_around_a_fixed_day(done, name, expected):
    assert total(done, name) == expected


@pytest.mark.parametrize("name, keeps", [
    ("today", lambda d: d == TODAY), ("yesterday", lambda d: (TODAY - d).days == 1), ("last year", lambda d: d.year == YEAR - 1),
    ("two years", lambda d: d.year in (YEAR - 1, YEAR)), ("last 30 days", lambda d: 0 <= (TODAY - d).days < 30),
])
def test_around_today(done, name, keeps):
    assert total(done, name) == sum(r[4] for r in ROWS if r[1] and keeps(r[1]))


@pytest.mark.parametrize("name", REFUSED)
def test_unclear_filters_are_refused(done, name):
    assert done[1][name]["status"] == "manual"
