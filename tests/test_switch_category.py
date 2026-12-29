"""Categories that a parameter switches. Uses the rows of test_top_moving, with the parameter N at 1, 2 or 4."""

import csv
import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_top_moving import ITEM, SUM, YEAR, calc, only, sheet

FORMULAS = {"by": "s~IF [Parameters].[N] = 1 THEN [Item] ELSEIF [Parameters].[N] = 2 THEN STR([Year]) END",
            "size": "s~IF {FIXED [Item] : SUM([Sales])} > [Parameters].[N] * 45 THEN 'large' ELSE 'small' END",
            "later": "DATEADD('month', [Parameters].[N], [Date])", "items": "COUNTD([Item])",
            "commas": r"s~REGEXP_REPLACE([Item] + STR([Year] * 1000 + SIZED) + '.5', '\d{1,3}(?=(\d{3})+(?!\d))', '$0,')".replace("SIZED", "{MAX([Year])}"),
            "short": r"s~REGEXP_REPLACE(STR([Year] - 2000), '\d{1,3}(?=(\d{3})+(?!\d))', '$0,')"}
BY, SIZE, LATER = "none:by:nk", "none:size:nk", "tmn:later:ok"


def known(text):
    end = "</datasource-dependencies>"
    fields = (f"<column-instance column='[by]' derivation='None' name='[{BY}]' type='nominal'/>"
              f"<column-instance column='[size]' derivation='None' name='[{SIZE}]' type='nominal'/>"
              f"<column-instance column='[later]' derivation='Month-Trunc' name='[{LATER}]' type='ordinal'/>")
    fields += "".join(f"<column-instance column='[{n}]' derivation='None' name='[none:{n}:nk]' type='nominal'/>" for n in ("commas", "short"))
    return text.replace(end, fields + end)


def show(name, *args, **options):
    return known(sheet(name, *args, **options))


SHEETS = {
    "sales": show("sales", [BY]),
    "items": show("items", [BY], calc="", column="items"),
    "with year": show("with year", [BY], [YEAR]),
    "only a and b": show("only a and b", [BY], filters=only("a", "b")),
    "list": show("list", [BY]).replace(f"<text column='[d].[{SUM}]'/>", ""),
    "share": show("share", [BY], calc=calc("PctTotal", "Columns")),
    "rank": show("rank", [BY], calc=calc("Rank", "Columns", rank_options="Competition,Descending")),
    "size": show("size", [SIZE]),
    "commas": show("commas", ["none:commas:nk"], filters=only("a", "e")),
    "short": show("short", ["none:short:nk"]),
    "month": show("month", [LATER]),
}


def book(folder: Path) -> Path:
    path = base.book(folder, FORMULAS, SHEETS)
    path.write_text(path.read_text().replace("caption='later' datatype='real'", "caption='later' datatype='date'"))
    return path


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("switch")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    assert r["file_problems"] == 0
    out = Path(r["folder"])
    return out, {s["sheet"]: s for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}


def rows(done, name, n=1):
    case = "" if n == 1 else f"How many = {n}"
    file = next(x["file"] for x in json.loads((done[0] / "checks" / "_index.json").read_text()) if (x["sheet"], x["case"]) == (name, case))
    found = list(csv.reader(open(done[0] / "checks" / f"{file}.expected.csv", encoding="utf-8")))[1:]
    return {tuple(r[:-1]): None if r[-1] == "\\N" else round(float(r[-1]), 4) for r in found}


@pytest.mark.parametrize("name", SHEETS)
def test_converts(done, name):
    assert done[1][name]["status"] != "manual", done[1][name]


def test_the_category_follows_the_parameter(done):
    assert rows(done, "sales") == {("a",): 60, ("b",): 50, ("c",): 40, ("d",): 40, ("e",): 5}
    assert rows(done, "sales", 2) == {("2020",): 95, ("2021",): 35, ("2022",): 65}
    assert rows(done, "sales", 4) == {("\\N",): 195}  # no branch fits: one empty value
    assert rows(done, "items", 2) == {("2020", "95"): 5, ("2021", "35"): 4, ("2022", "65"): 5}
    assert rows(done, "only a and b", 2) == {("2020",): 40, ("2021",): 25, ("2022",): 45}


def test_a_category_from_a_fixed_formula(done):
    assert rows(done, "size") == {("large",): 110, ("small",): 85}  # totals above 45: a 60, b 50
    assert rows(done, "size", 2) == {("small",): 195}


def test_a_date_moved_by_a_parameter(done):
    assert rows(done, "month")[("2020-02-01T00:00:00.000000",)] == 95  # January, one month later
    assert rows(done, "month", 4)[("2020-05-01T00:00:00.000000",)] == 95


def test_thousands_separators(done):
    # 2020 * 1000 + 2022 = 2022022, and so on. The digit after the point and the letter before stay as they are.
    assert rows(done, "commas") == {("a2,022,022.5",): 10, ("a2,023,022.5",): 20, ("a2,024,022.5",): 30,
                                    ("e2,022,022.5",): 5, ("e2,024,022.5",): None}
    assert rows(done, "short") == {("20",): 95, ("21",): 35, ("22",): 65}
