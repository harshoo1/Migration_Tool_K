"""A data file read directly, a parameter among the fields of a sheet, and a fault on one sheet."""

import csv
import datetime as dt
import json
import re
from pathlib import Path

import pytest
from tableauhyperapi import Connection, CreateMode, HyperProcess, Inserter, NULLABLE, SqlType, TableDefinition, TableName, Telemetry

import test_top_moving as base
from migrator import sheets
from migrator.pipeline import run
from test_lines import chart
from test_top_moving import ITEM, sheet

PARAMETER = "<color column='[Parameters].[N]'/>"
SHEETS = {"items": sheet("items", [ITEM]), "with a parameter": chart("with a parameter").replace("<encodings>", "<encodings>" + PARAMETER), "broken": sheet("broken", [ITEM])}


def book(folder: Path) -> Path:
    """The workbook of test_top_moving, with its rows in a Tableau data file instead of a CSV file."""
    path = base.book(folder, sheets=SHEETS)
    kinds = {"integer": SqlType.big_int(), "date": SqlType.date(), "string": SqlType.text()}
    shape = TableDefinition(TableName("Extract", "Sales rows"), [TableDefinition.Column(n, kinds[t], NULLABLE) for n, t in base.COLUMNS])
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU) as hyper, Connection(hyper.endpoint, str(folder / "rows.hyper"), CreateMode.CREATE_AND_REPLACE) as conn:
        conn.catalog.create_schema("Extract")
        conn.catalog.create_table(shape)
        with Inserter(conn, shape) as ins:
            ins.add_rows([(y, dt.date.fromisoformat(d), i, s) for y, d, i, s in base.ROWS])
            ins.execute()
    text = path.read_text()
    text = re.sub(r"<connection class='textscan'[^>]*/>", "<connection class='hyper' dbname='rows.hyper'/>", text)
    text = re.sub(r"<relation connection='c'.*?</relation>", "<relation connection='c' name='t.csv' table='[Extract].[Sales rows]' type='table'/>", text, flags=re.S)
    path.write_text(text)
    (folder / "t.csv").unlink()
    return path


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    real = sheets.SheetConverter.convert_sheet

    def faulty(self, ws, late=False):
        if ws.name == "broken":
            raise KeyError("something")
        return real(self, ws, late)
    folder = tmp_path_factory.mktemp("packed")
    source = book(folder)
    before = (folder / "rows.hyper").read_bytes()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sheets.SheetConverter, "convert_sheet", faulty)
        r = run(str(source), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0 and (folder / "rows.hyper").read_bytes() == before
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def test_a_packed_data_file_is_read(done):
    _, *rows = csv.reader(open(done[0] / "checks" / "items.expected.csv", encoding="utf-8"))
    assert {k: float(v) for k, v in rows} == {"a": 60, "b": 50, "c": 40, "d": 40, "e": 5}
    assert done[1]["items"]["status"] == "converted"


def test_a_parameter_splits_nothing(done):
    assert done[1]["with a parameter"]["status"] != "manual"


def test_a_fault_on_one_sheet_does_not_stop_the_others(done):
    assert done[1]["broken"]["status"] == "manual" and sheets.FAULT in done[1]["broken"]["notes"][0]


def test_a_missing_data_file_is_named(tmp_path):
    source = book(tmp_path)
    (tmp_path / "rows.hyper").unlink()
    out = Path(run(str(source), str(tmp_path / "out"), lambda **_: None, use_claude=False)[0]["folder"])
    assert "rows.hyper is missing" in (out / "migration_report.json").read_text(encoding="utf-8")
